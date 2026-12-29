# RAG 两档检索实验环境

本目录是 SicFAN 知识库“两档检索”的实验实现：轻量档直接用中枢内置 BM25（`HUB_KNOWLEDGE_RAG_MODE=keyword`），完整档在独立服务中做向量召回/重排并由中枢调用（`hybrid` / `full`）。两档共用同一套中枢代码：`server/hub/knowledge.py` 仍是唯一检索入口，`server/hub/rag.py` 负责委托外部服务并在不可用时回退 BM25。

> 实验数据（模型权重、Qdrant、解析缓存、评测结果）全部放在仓库外，默认根目录为 `~/aop-rag-lab`，可用 `AOP_RAG_LAB_ROOT` 覆盖；仓库不包含模型与私有语料。

## 1. 结构

```text
lab/rag/
  fetch.py           多连接分片下载器（大文件用，支持 Range）
  config.py          实验配置（根目录、模型、集合、设备等，读取 AOP_RAG_* 环境变量）
  pipeline.py        解析/切块/BM25 基线/嵌入/重排/Qdrant 引擎
  service.py         FastAPI 服务：/health /index /index/{id} /search
  ingest.py          语料入库 CLI（解析 → 切块 → 嵌入 → Qdrant）
  bench.py           keyword / hybrid / full 对比评测 CLI（Hit@1/Hit@3/MRR/延迟）
  generate.py        DeepSeek 引用回答验证（需 DEEPSEEK_API_KEY 环境变量）
```

## 2. 实验目录布局（不入库）

```text
<AOP_RAG_LAB_ROOT>/
  models/            本地模型目录（由环境变量指定目录名或绝对路径）
  data/corpus/       待评测文档（PDF）
  data/parsed/       解析缓存 <stem>.<parser>.txt
  data/qdrant/       Qdrant 本地存储（单进程文件锁）
  results/           ingest / bench 输出 JSON
```

## 3. 安装与运行

需要 Python 3.12+ 与可用的 CUDA（CPU 也可运行，但编码较慢）。在仓库根目录执行：

```bash
export AOP_RAG_LAB_ROOT=~/aop-rag-lab
python -m venv "$AOP_RAG_LAB_ROOT/venv"
"$AOP_RAG_LAB_ROOT/venv/bin/python" -m pip install "sentence-transformers>=5.4" "transformers>=4.51" qdrant-client "pypdf>=5,<7" fastapi uvicorn httpx psutil
# 将模型放在 $AOP_RAG_LAB_ROOT/models/<name>，例如通过 ModelScope / Hugging Face 下载

# 解析 + 切块 + 嵌入 + 写入 Qdrant
"$AOP_RAG_LAB_ROOT/venv/bin/python" lab/rag/ingest.py --parser pypdf

# 运行评测（keyword + hybrid）
"$AOP_RAG_LAB_ROOT/venv/bin/python" lab/rag/bench.py --parser pypdf --tag default

# 启动 RAG 服务（先停掉 bench/ingest，Qdrant 本地模式是单进程锁）
AOP_RAG_PORT=8790 "$AOP_RAG_LAB_ROOT/venv/bin/python" lab/rag/service.py
```

Windows 下把路径换成 `%AOP_RAG_LAB_ROOT%\venv\Scripts\python.exe` 即可。

评测问题集默认读取 `lab/rag/questions.json`（也可 `--questions` 指定），格式为 JSON 数组，每项包含 `id`、`query`、`expected_document`、`keywords`、`category`；仓库不附带私有语料对应的问题集，请根据自己的文档自行编写。`ingest.py` 为每个 PDF 生成 `doc-<文件名去扩展名>` 作为 `document_id`，`bench.py` 按 `<AOP_RAG_LAB_ROOT>/data/parsed/*.<parser>.txt` 自动发现相同命名的分块。

默认配置（`config.py`）：

- 嵌入模型 `embeddinggemma-300m`、精度 `bf16`、向量维度 `768`（`AOP_RAG_EMBED_DIM=512` 可做 Matryoshka 截断）；
- 重排默认关闭（`AOP_RAG_RERANK_MODEL` 为空）；设置后 `full` 模式才会真正重排，否则按 `hybrid` 执行并在响应中返回 `mode=hybrid`；
- 集合名默认由模型自动派生（`aop_knowledge__<model>[_d<dim>][_<dtype>]`），可用 `AOP_RAG_COLLECTION` 指定；
- 其他环境变量：`AOP_RAG_DEVICE`（默认 `cuda`）、`AOP_RAG_HOST` / `AOP_RAG_PORT`（默认 `127.0.0.1:8790`）、`AOP_RAG_TOKEN`（可选 Bearer 校验）、`AOP_RAG_DTYPE`（`bf16` / `float32`）、`AOP_DOCLING_OCR`、`AOP_DOCLING_TABLES`（Docling 解析开关）。

## 4. 服务接口

默认仅监听 `127.0.0.1:8790`；配置 `AOP_RAG_TOKEN` 后所有接口要求 `Authorization: Bearer <token>`。

- `GET /health` → 设备、显存/内存、点数、模型加载状态与可用模式；
- `POST /index` `{owner_id, document_id, title, chunks:[{chunk_index, content}]}`（重复提交先删后写）；
- `DELETE /index/{document_id}?owner_id=...`；
- `POST /search` `{owner_id, query, document_id?, top_k?, mode:"hybrid"|"full"}` → 只返回 `document_id/chunk_index/score/dense_score/rank_dense`，正文由中枢从 SQLite 读取并复核归属。

中枢接入配置：

```dotenv
HUB_KNOWLEDGE_RAG_MODE=hybrid          # keyword | hybrid | full
HUB_KNOWLEDGE_RAG_URL=http://127.0.0.1:8790
HUB_KNOWLEDGE_RAG_TOKEN=               # 可选，与服务端 AOP_RAG_TOKEN 一致
HUB_KNOWLEDGE_RAG_TIMEOUT_SECONDS=20
```

行为：`keyword` 时完全忽略外部服务；`hybrid/full` 时上传/删除尽力镜像到服务（失败只记 warning），检索结果为空或服务异常自动回退 BM25，响应体中的 `mode` 字段说明实际使用的检索方式；非 `keyword` 模式下上传会在请求内同步嵌入，大文档或低配主机建议开启 `HUB_KNOWLEDGE_ASYNC_INGEST=true`。

## 5. 实验结论摘要

在自建的 4 份 PDF / 62 块 / 13 题小规模评测集（中英文、跨语言与数值题）上的历史对比：

| 方案 | Hit@1 | Hit@3 | MRR | 平均延迟（GPU） |
|---|---|---|---|---|
| keyword（BM25 基线） | 0.6154 | 0.6154 | 0.6346 | ~1 ms |
| hybrid（Qwen3-Embedding-0.6B） | 0.8462 | 0.9231 | 0.9038 | ~45 ms |
| full（Qwen3-Embedding + Qwen3-Reranker） | 0.9231 | 1.0000 | 0.9615 | ~365 ms |
| hybrid（EmbeddingGemma-300M bf16，无重排） | 0.9231 | 1.0000 | 0.9615 | ~44 ms |
| hybrid（EmbeddingGemma-300M bf16，768 维，默认） | 0.9231 | 1.0000 | 0.9487 | ~49 ms |

- 轻量默认方案：EmbeddingGemma-300M bf16（768 维）+ Qdrant 本地模式 + hybrid、不重排；服务态显存约 600 MB，显著低于双模型方案约 2.4 GB。
- 更小的多语言/中文模型（multilingual-e5-small、paraphrase-multilingual-MiniLM、potion 静态嵌入、bge-small-zh-v1.5）在该评测集上 Hit@1 均明显低于 EmbeddingGemma-300M；bge-small-zh-v1.5 跨语言失效明显。
- 上下文前缀 BM25、按 dense 分数门控重排等改动对质量提升有限或只节省部分延迟，未设为默认。
- Docling 版式/表格解析通过 `--parser docling` 可选启用（建议独立环境安装，避免替换现有 torch）；表格保真更好，但在固定滑窗切块下 Hit@1 低于 pypdf 文本层，默认仍用 `pypdf`。
- 评测集规模很小、问题自建，以上数字仅用于两档方案对比，不构成效果承诺；生产 2C2G 建议保持 `keyword`，完整档部署在独立检索主机（见 `docs/rag-production-strategy.md`）。

## 6. 边界与许可

- `lab/rag` 是实验/可选检索服务：无 TLS、全局锁串行推理、Qdrant 本地文件模式，不可直接暴露公网；生产中如启用需放在内网并配置 Token。
- `pypdf` 只解析文本层，无 OCR/版式；扫描件 PDF 需自行预处理。
- 模型许可：Qwen3-Embedding / Qwen3-Reranker 为 Apache-2.0；bge-small-zh-v1.5、potion-multilingual 为 MIT；EmbeddingGemma 适用 Google Gemma Terms of Use（非 OSI 开源许可，再分发前请自行核对）；Docling 为 MIT。
