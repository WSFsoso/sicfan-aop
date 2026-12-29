# 知识库 / RAG 生产策略

## 当前状态（2026-12-27）

- 检索三档由 `HUB_KNOWLEDGE_RAG_MODE` 控制：`keyword`（默认，内置 BM25，无外部依赖）、
  `hybrid`（外部服务向量召回）、`full`（向量召回 + 重排，取决于服务端是否配置重排器）。
  生产 2C2G 保持 `keyword`。
- 上传默认同步切块（`status=ready`）。可选 `HUB_KNOWLEDGE_ASYNC_INGEST=true` 后，上传只
  校验并暂存文本（`status=pending`），由后台 worker（`hub/knowledge_worker.py`，间隔
  `HUB_KNOWLEDGE_WORKER_SECONDS`，默认 2s）切块、写入分块、镜像到 RAG；失败记为
  `failed` 并在 `error` 记录原因；控制台对 `pending` 文档自动刷新。
- `POST /api/v1/knowledge/answer` 提供带引用回答：先用当前检索模式取 top_k（1–5）个分块，
  再让模型仅依据这些分块作答（Key 优先级：个人 Key > 管理员默认 Key > 环境变量），
  最后逐条校验答案中的 `[标题 #分块号]`，返回 `citations`、`invalid_citations`、
  `citations_valid` 与 `references`。控制台“引用回答”面板调用该接口；未配置模型 Key 返回
  503，检索无命中返回 422。

## 为什么生产不上完整版 RAG

完整检索栈（EmbeddingGemma-300M bf16 + Qdrant，或 Qwen3-Embedding-0.6B +
Qwen3-Reranker-0.6B）需要独立进程与显存/内存，2C2G 主机同时托管 Hub 与若干 DSH 进程
（单 DSH 进程 RSS 约 400MB），没有余量；把模型进程挤进 2C2G 会拖慢甚至 OOM 工作区。
实验环境（RTX 5070 Ti 12GB，4 份 PDF / 62 块 / 13 题）测得 Hit@1：BM25 0.6154 →
hybrid 0.8462 → full 0.9231，说明收益真实存在，但应放在独立主机。

## 上完整版（D4）的部署方案

前置条件：独立检索主机（建议 2C4G+ 且带 GPU 12GB，或至少 4C8G CPU 推理），不与 Hub 争内存。

1. 在检索主机按 `lab/rag/README.md` 部署服务（`lab/rag/service.py`），监听内网地址并配置
   Bearer token；确认 `/health` 与索引目录持久化。只允许 Hub 访问该端口。
2. Hub `/etc/aop.env` 增加：

   ```bash
   HUB_KNOWLEDGE_RAG_MODE=hybrid          # 或 full（服务端配了重排器时）
   HUB_KNOWLEDGE_RAG_URL=http://<rag-host>:<port>
   HUB_KNOWLEDGE_RAG_TOKEN=<token>        # 0600，不要入库
   HUB_KNOWLEDGE_RAG_TIMEOUT_SECONDS=20
   HUB_KNOWLEDGE_ASYNC_INGEST=true        # 大文档上传不阻塞请求
   ```

3. `systemctl restart aop`，上传一份测试文档确认列表最终 `ready`，再用控制台检索确认
   “检索模式”显示 `hybrid`/`full`；停掉 RAG 服务复测应回退 `keyword` 且检索仍可用。
4. 回滚：把 `HUB_KNOWLEDGE_RAG_MODE` 改回 `keyword` 并重启即可，不丢数据；RAG 服务只是
   索引副本，Hub SQLite 才是正文事实源。

## 运维注意

- 检索/回答不改变 owner 隔离：RAG 只返回 `(document_id, chunk_index, score)`，正文从
  Hub 自有表按 owner 复核后读取。
- 异步摄取与 RAG 镜像都发生在 DB 事务提交之后/之外，失败不回滚已上传文档；重试由
  worker 对 `pending` 文档重放（同一文档先清空分块再写入，天然幂等）。
- 目前没有摄取进度百分比与取消接口；`pending/failed` 状态是唯一队列视图。
