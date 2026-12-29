# SicFAN 角色卡 Runtime 与知识库技术设计

> 状态：角色卡与独立 Role Session 已实现并实测（2026-12-08）；知识库最小闭环已实现（2026-12-22：每用户纯文本/DOCX 段落/PDF 文本层上传、固定窗口切块、BM25 关键词检索、配额与隔离、控制台面板）；检索两档已落地（2026-12-22 晚；2026-12-23 起本机实验环境 `lab/rag` 默认切换为 pypdf → EmbeddingGemma-300M（bf16，768 维）→ Qdrant 的 hybrid 模式、无重排，Hit@1 0.9231 / 延迟 43.8ms / 显存 600MB 级；原 pypdf → Qwen3-Embedding-0.6B → Qdrant → Qwen3-Reranker-0.6B → DeepSeek 引用双模型方案保留为可切换对照；中枢 `HUB_KNOWLEDGE_RAG_MODE=hybrid|full` 委托并在失败时回退 BM25）。Docling 版式/表格解析已在独立 venv 实现并实测（默认仍 pypdf，见下文），完整 RAG **未在生产部署**（2C2G 不具备条件），下文为原完整设计  
> 适用项目：SicFAN  
> 最后更新：2026-12-22（初稿 2026-11-27）  
> 关联文档：[产品需求清单与技术整合规格书](requirements-and-technical-specification.md)、[账号与数据生命周期](identity-data-lifecycle.md)

## 1. 结论与范围

角色卡不是普通表单，而是一个受控 Agent Runtime。每个用户可以创建多个角色定义，但同一时刻最多一个角色处于运行状态。角色可以读取当前用户的 DSH workspace 和明确授权的终端目录，因此角色拥有的权限接近当前用户本人；系统必须在激活前明确警示，并持续显示权限范围。

本设计采用：

- **Character Card V2 兼容格式 + AOP 命名空间扩展**，支持导入/导出 JSON，后续可兼容 PNG `chara` 元数据。
- **DSH agent preset/persona 作为角色执行内核**，但跨 Web/终端的统一会话必须由新的 Role Gateway 管理；当前代码没有该网关。
- **单活运行时**：每用户最多一个 `active_role`，切换角色需停止旧运行时并撤销旧角色令牌。
- **本地 RAG**：Docling 解析、Qwen3-Embedding-0.6B 向量化、Qwen3-Reranker-0.6B 重排、Qdrant 存储。
- **严格租户隔离**：每用户独立 Qdrant collection、角色 payload 过滤、独立对象前缀、DSH_HOME 和 workspace。
- **外部模型默认 + 本地模型可选**：使用外部 API 时明确提示检索片段会离开服务器；切换到本地模型时要求相应 GPU/内存。

角色系统当前完全没有实现，不能把现有 DSH persona 配置页当作角色卡功能。

## 2. 功能需求

| 需求 ID | 优先级 | 需求 | 验收要点 |
|---|---|---|---|
| ROLE-001 | P0 | 用户可创建和编辑多个角色 | 角色数不受限，但受资源和配额约束 |
| ROLE-002 | P0 | 导入/导出 Character Card V2 兼容 JSON | 未知 extensions 不丢失 |
| ROLE-003 | P1 | 支持 Character Card PNG 导入/导出 | 仅作为兼容层，PNG 不作为主存储 |
| ROLE-004 | P0 | 每用户最多一个运行中角色 | 数据库唯一约束 + 运行时锁 |
| ROLE-005 | P0 | 切换角色必须停止旧运行时 | 旧角色不能继续接收消息或调用工具 |
| ROLE-006 | P0 | 激活前展示文件/终端/模型访问警告 | 首次和权限扩大时需显式确认 |
| ROLE-007 | P0 | Web 和终端共享同一角色会话 | 同一 session_id、同一消息序列 |
| ROLE-008 | P0 | 角色可读取用户 workspace 和授权终端目录 | 不默认访问整块磁盘 |
| ROLE-009 | P0 | 每角色上传资料上限 500 MB | 用户总量上限 2 GB |
| ROLE-010 | P0 | 资料异步解析、向量化并显示状态 | 失败可重试，取消可清理 |
| ROLE-011 | P0 | 检索必须强制 user_id/role_id 过滤 | 缺失过滤时 fail closed |
| ROLE-012 | P0 | 其他用户不能访问角色、资料或向量 | 跨用户 API 返回 404/403 |
| ROLE-013 | P0 | 管理员不能读取角色内容 | 只可见账号状态和用量，不可见提示词/文件/消息 |
| ROLE-014 | P1 | 角色可切换外部/本地模型 | 切换需重新检查权限和资源 |
| ROLE-015 | P1 | 删除角色需清理知识库和会话 | 保留导出窗口，后台幂等清理 |
| ROLE-016 | P1 | 角色卡更新后重新评估权限 | 权限扩大需重新确认 |
| ROLE-017 | P1 | 角色对话给出知识库引用 | 可定位文件、页码/块 |
| ROLE-018 | P2 | 角色模板市场和分享 | 默认私有，分享需脱敏导出 |
| ROLE-019 | P0 | 终端使用一次性绑定码，角色只持 role-scoped 令牌 | 绑定码单次；角色无用户 JWT/设备 Key |
| ROLE-020 | P0 | 角色不能创建其他角色或递归启动 Runtime | API 权限、工具策略和测试三重限制 |

## 3. Character Card V2 兼容模型

角色卡以 V2 为稳定兼容层。V2 的 `spec` 为 `chara_card_v2`，`data` 包含：

- 基础：`name`、`description`、`personality`、`scenario`、`first_mes`、`mes_example`
- 提示：`system_prompt`、`post_history_instructions`
- 展示：`creator_notes`、`tags`、`creator`、`character_version`、`alternate_greetings`
- 扩展：`character_book`、`extensions`

AOP 在 `extensions.aop` 下保存原生字段，不把运行时权限塞入提示词：

```json
{
  "spec": "chara_card_v2",
  "spec_version": "2.0",
  "data": {
    "name": "研究助手",
    "description": "面向论文阅读与综述的角色",
    "personality": "严谨、引用优先",
    "scenario": "用户的研究工作区",
    "first_mes": "请告诉我你要研究的主题。",
    "mes_example": "",
    "system_prompt": "",
    "post_history_instructions": "",
    "creator_notes": "",
    "tags": ["research"],
    "creator": "alice",
    "character_version": "1.0",
    "extensions": {
      "aop": {
        "schema_version": 1,
        "model_mode": "platform",
        "file_scope": ["workspace"],
        "terminal_ids": [],
        "knowledge_enabled": true,
        "warning_ack_version": 0
      }
    }
  }
}
```

规则：

- V2 未识别的 `extensions` 必须原样保留。
- `character_book` 是卡片内嵌 lorebook；不能替代 500 MB 外部知识库。
- `system_prompt` 等字段可影响 Agent 行为，导入外来卡片时按不可信内容处理。
- PNG 导入读取 `chara` tEXt 元数据中的 Base64 JSON；导出时同时提供 JSON 和 PNG。
- 不宣称支持未统一的 V3；若后续出现稳定标准，再增加转换层。

## 4. 单活角色运行时

### 4.1 数据状态

`roles` 保存角色定义，`role_versions` 保存不可变版本；`user_active_role` 保存每用户唯一活动角色和 runtime 状态。角色切换是显式状态机：

```text
INACTIVE → PREPARING → ACTIVE → STOPPING → INACTIVE
                     ↘ FAILED
```

- `PREPARING` 时启动新的 DSH role runtime，但还不接收用户输入。
- 就绪后事务性切换 `active_role_id`，生成短时 role token，旧 runtime 进入 `STOPPING`。
- 旧 runtime 必须在限定时间内停止；未停止则切换失败并回滚，不能出现两个可对话角色。
- 进程异常退出后进入 `FAILED`，用户可重试或回退，不能静默自动启动另一个角色。
- 每用户只允许一个活动 runtime；多终端客户端可以同时连接同一个 runtime。

### 4.2 角色令牌

角色令牌至少包含 `user_id`、`role_id`、`runtime_id`、权限范围、过期时间；TTL 建议 15 分钟并随活跃连接刷新。令牌只能在对应角色运行时使用，切换后旧令牌立即失效。令牌不得进入 URL、日志或终端历史。

### 4.3 权限继承

角色的文件/终端权限不能超过当前用户：

- 默认文件范围：对应用户的 DSH workspace。
- 用户额外授权：指定终端设备、目录、读写模式和有效期。
- 角色不能访问其他用户 workspace、其他角色私有知识库、AOP 系统秘密。
- 角色工具调用仍受 DSH 权限模式和审批策略限制。
- 删除终端授权或设备撤销后，相关角色能力立即失效，即使 runtime 仍在运行。

## 5. 跨 Web/终端角色聊天

### 5.1 Role Gateway

新增独立 Role Gateway，而不是让 AOP 重新实现普通聊天。它负责：

1. 验证用户 JWT/终端设备授权；
2. 验证当前角色是否为该用户的活动角色；
3. 将消息送入该角色唯一的 DSH 会话；
4. 通过 SSE 向 Web 和终端广播文本、工具状态、引用和错误；
5. 保存角色会话元数据与消息序列，供多端同步；
6. 串行化同一会话的写入，避免两个终端同时修改上下文。

首选使用 DSH SDK/ACP profile 作为交互运行时；在实现前必须做技术验证：SDK 能否稳定 resume session、流式事件、工具审批和中断。若不满足，可退化为每次 turn 调用 headless DSH，但必须接受工具交互和流式能力受限，不能假装是完全交互式 Agent。

### 5.2 Web 端

新增“角色”区域：

- 角色库：卡片、状态、最后使用时间、知识库容量；
- 激活/停止/切换；
- 激活前权限确认；
- 角色专属聊天：流式文本、工具调用摘要、知识库引用、停止生成、切换模型；
- 对话与当前活动角色绑定，切换角色时新开页面或明确切换会话。

### 5.3 终端端

新增 `aop` CLI 或等价终端客户端：

```text
aop login --device-code
aop role list
aop role activate research-assistant
aop role chat
aop role export
```

终端使用设备码登录获取用户令牌，不能复用设备 Key 代表用户。每次首次激活角色前需在终端显示权限警告并要求确认；`--yes` 只能在明确配置文件中预授权，不能静默跳过高风险权限。终端和 Web 连接同一 runtime 时，应看到同一消息序列；终端断开不应停止角色，除非用户执行 stop。

### 5.4 并发规则

- 同一角色可有多个只读/订阅连接，但只有一个写入锁。
- Web 和终端同时发送消息时，按服务端序号串行处理，第二端收到队列状态。
- 切换角色会终止所有旧连接并返回明确的 `role.switched` 事件。
- 角色 runtime 空闲超时可自动停止，重新激活时恢复会话或提示上下文恢复结果。

### 5.5 角色使用终端

角色可以“像一个用户一样”使用用户已授权的终端，但必须通过角色作用域任务令牌，而不是直接持有用户身份：

```text
用户登录 AOP
  → 生成一次性终端绑定码（10 分钟、单次）
  → DSH 终端插件提交 服务器URL + 绑定码
  → AOP 创建私有设备并返回一次性设备 Key
  → 插件将设备 Key 存入系统钥匙串
  → 用户激活角色
  → Role Gateway 生成 role-scoped 任务令牌
  → 只有授权设备可以领取该角色任务
```

强制边界：

- 绑定码只能由已登录且账号为 active 的用户生成；管理员注销通知、冻结、导出页面不提供生成入口。
- 角色运行时不能持有用户 JWT、管理员 JWT、设备长期 Key 或绑定码。
- 角色不能调用 `POST /devices/pairing-code`、`POST /devices/pair`、`POST /roles` 等需要用户权限的接口。
- 角色只能领取绑定 `user_id + role_id + device_id` 的任务，不能向其他用户或其他角色广播。
- 角色不能创建、复制或嵌套另一个角色 Runtime；角色 CRUD、激活切换和权限确认只由用户完成。
- 角色运行时默认禁用 `subagent`、agent preset 创建、AOP 角色管理工具和任何 `aop` 管理 API 代理，避免通过工具递归创建角色。
- 设备撤销、用户冻结、角色切换或权限撤销后，未执行的终端任务必须失效。
- 角色文件访问仍只限于授权 workspace 和终端目录，不因“像用户”而获得用户全部系统权限。

当前状态（2026-12-21）：服务端角色 CRUD、单活角色、role-scoped 终端令牌、角色任务与设备轮询已实现；**独立 Role Session（`aop-role` preset）已实现并实测**：DSH 客户端自动打开、Workspace 挂载、真实请求工具仅 5 个 AOP 工具 + `working_directory`（无 shell/fs），角色模型派发真实终端任务并回读结果已通过。旧“会话叠加”路径已废弃并默认拒绝。尚未实现：500 MB 知识库/RAG、跨端消息桥，以及 `terminal=true` 时文件范围绕过的隔离补齐；AOP 侧角色 usage/审计页面未验收。

服务端强制边界：

- 角色令牌类型为 `role_terminal`，只接受 `/api/v1/role/tasks`。
- 角色令牌无法通过用户 JWT 依赖，因此不能创建/修改角色、登记设备或生成绑定码。
- 角色任务绑定 `role_id + device_id + user_id`，不能转发到其他设备。
- 角色被停用、设备被撤销或轮换 Key 后，角色令牌立即失效。

插件源码：`plugins/aop-terminal/`。  
已实现命令：`/aop-pair`、`/aop-status`、`/aop-config dsh-entry <path>`、`/aop-rotate`、`/aop-connect`、`/aop-disconnect`。  
插件配对后设备 Key 存入 Windows DPAPI、Linux Secret Service 或 macOS Keychain helper；不可用时回退 `$DSH_HOME/aop-terminal.secret`（0600）。连接器日志写入 `$DSH_HOME/aop-terminal.log`。

## 6. 文件与终端权限警示

激活角色前必须展示可读、可验证的权限摘要，而不是一句泛泛的“AI 可能访问文件”：

```text
该角色可以：
- 读取/修改你的 DSH workspace
- 读取你授权的终端目录：/home/alice/projects
- 在已授权终端调用工具
- 将检索片段发送给外部 DeepSeek API
- 使用已安装的插件

它不能：
- 访问其他用户的数据
- 访问未授权目录
- 绕过你的模型 Key 和终端权限
```

首次激活、角色卡版本升级、文件范围扩大、终端新增或模型模式切换时，必须重新确认。确认记录包含用户、角色版本、权限哈希和时间，不包含提示词正文。聊天页持续显示权限摘要入口，终端每次启动时显示一行摘要。

## 7. 500 MB 知识库

> 当前实现（2026-12-22）：`/api/v1/knowledge` 最小闭环，按**用户**而非角色隔离（500 MB/用户、10 MB/文档）；DOCX 仅段落文本（无表格/图片）、PDF 仅文本层（pypdf，无 OCR/版式）；BM25 为字符 bigram + 词，非向量检索；不包含下文 7.2 的 Docling、Qwen3 Embedding/Reranker、Qdrant 与模型回答引用。以下为完整设计目标，实施时以新增章节为准。

### 7.1 配额与文件限制

- 每角色原始资料上限 500 MB。
- 每用户所有角色原始资料总量上限 2 GB。
- 单文件建议不超过 200 MB；扫描 PDF 超过页数阈值进入 OCR 慢队列。
- 支持 PDF、DOCX、PPTX、XLSX、HTML、Markdown、TXT、CSV、PNG/JPEG（OCR）。
- 默认拒绝可执行文件、压缩包、宏文档、含 JavaScript 的 PDF，除非管理员显式扩大允许列表。
- 上传前校验扩展名、MIME、magic bytes、大小、hash 去重和配额；处理中再次校验。

### 7.2 异步流水线

```text
upload → virus/MIME scan → Docling parse → structure-aware chunk
→ embedding → Qdrant upsert → optional rerank index → READY
```

状态：`UPLOADED`、`SCANNING`、`PARSING`、`CHUNKING`、`EMBEDDING`、`READY`、`FAILED`、`DELETED`。每步记录进度、字节数、失败原因，不记录正文。

大文件不能在上传 HTTP 请求中同步解析；必须进入任务队列，支持取消、重试、清理孤立临时文件和幂等重入。

### 7.3 切块与检索

- 使用 Docling HybridChunker，保留标题层级、页码和表格结构。
- 每块约 500–1000 tokens，10%–20% 重叠；表格和图注单独标记。
- 文档级 metadata 至少含 `user_id`、`role_id`、`document_id`、`source_name`、`page`、`checksum`、`classification`。
- 检索先按 user/role 强制过滤，再使用 dense + sparse/BM25 混合召回，Qwen3-Reranker 重排，最终只把有限片段送入模型。
- 回答必须带引用；无足够证据时明确“不知道”，不能凭空补全。
- 角色卡内 lorebook 与外部知识库分开；前者是角色设定，后者是可引用资料。

## 8. 开源技术选型与许可

> “当前最先进”具有时效性。以下为 2026-11-27 可核验、适合本项目的组合；上线前仍需锁定具体版本并复核许可证。

| 层 | 推荐 | 许可证/说明 |
|---|---|---|
| DSH | `@deepseek-ai/dsh@0.2.2-rc.3` | MIT；developer preview |
| 角色卡 | Character Card V2 兼容 JSON + AOP extensions | 社区格式；自建转换层，不复制受限代码 |
| 文档解析 | Docling | MIT；2026 已转入 LF AI & Data |
| Embedding | Qwen3-Embedding-0.6B | Apache 2.0；多语言、长上下文 |
| Reranker | Qwen3-Reranker-0.6B | Apache 2.0 |
| 向量库 | Qdrant | Apache 2.0；payload/JWT/多租户 |
| 任务队列 | ARQ + Valkey | MIT / BSD；替代许可变化后的 Redis |
| 对象/原始资料 | 每用户独立目录或独立对象前缀 | 依赖磁盘加密和 ACL |
| OCR | Docling 配置的本地 OCR 引擎 | 按实际引擎复核许可证 |
| 本地聊天模型（可选） | Qwen3 系列开源权重 | 需 GPU/大内存；不能默认承诺低配可用 |

不选 BGE-M3 作为默认的原因不是能力不足，而是公开资料对其权重许可证存在冲突，正式商用前需要法务核验。Qwen3-Embedding 明确 Apache 2.0，适合当前“免费开源且可商用”的要求。

## 9. 隔离设计

### 9.1 身份隔离

所有角色、文档、会话、任务和向量查询都必须同时绑定 `user_id` 和 `role_id`。服务端不能信任客户端传来的 user_id；必须从 JWT 或设备认证上下文推导。管理员角色也不例外，不能读取用户内容。

### 9.2 向量隔离

采用“每用户一个 Qdrant collection + 每角色 payload 过滤”的双层策略。collection 名使用不可逆用户标识，不暴露用户名。所有检索请求在服务端强制加 filter；缺失 scope 时抛错而不是全库搜索。Qdrant 网络只允许 Role Gateway 访问，不能暴露公网。

### 9.3 文件隔离

原始资料、解析文本、临时文件和导出包分别存放于用户/角色目录；跨用户访问返回 404。对象下载使用短期签名 URL 或经过认证的流式代理，不提供裸静态路径。删除角色时清理 raw、chunks、vectors、cache 和临时导出。

### 9.4 模型隔离

- 共享 embedding 进程不缓存跨用户输入；请求结束清理缓冲区。
- 外部模型只接收当前检索片段，不发送整个知识库。
- 本地模型进程按用户或至少按请求隔离，禁止把其他用户消息拼入上下文。
- 角色提示词、知识片段和工具结果不能写入共享日志。
- 角色运行时只挂载当前用户的 DSH_HOME/workspace，不复用共享 worker 的目录。

### 9.5 终端隔离

角色可访问的终端必须属于当前用户，且授权包含设备 ID、目录、有效期和读写模式。共享终端不能代表用户执行角色任务，除非该终端明确登记为用户私有并经过设备授权。角色不能使用另一个用户的设备 Key。

## 10. 数据模型与 API 草案

新增表：

| 表 | 用途 |
|---|---|
| `roles` | 角色定义、版本、owner、状态、卡片 JSON |
| `role_versions` | 不可变卡片版本与权限哈希 |
| `user_active_role` | 每用户唯一活动角色和 runtime 状态 |
| `role_runtime_leases` | runtime_id、实例、token、心跳、过期 |
| `role_documents` | 上传文件、大小、状态、checksum、配额 |
| `role_ingest_jobs` | 解析/向量化任务和重试 |
| `role_chunks` | 可选元数据；向量正文在 Qdrant |
| `role_messages` | 跨端同步消息与引用 |
| `role_permission_consents` | 用户对角色版本的权限确认 |
| `role_terminal_grants` | 角色可访问终端/目录/读写模式 |

API 草案：

```text
GET/POST /api/v1/roles
GET/PATCH/DELETE /api/v1/roles/{id}
POST /api/v1/roles/import
GET /api/v1/roles/{id}/export
GET  /api/v1/roles/{id}/activation-preview
POST /api/v1/roles/{id}/activate          # confirm=true + policy_hash
POST /api/v1/roles/{id}/deactivate
POST /api/v1/roles/{id}/chat/messages
GET  /api/v1/roles/{id}/chat/events        # SSE
POST /api/v1/roles/{id}/documents
GET  /api/v1/roles/{id}/documents/{doc_id}
DELETE /api/v1/roles/{id}/documents/{doc_id}
POST /api/v1/roles/{id}/documents/{doc_id}/retry
GET  /api/v1/roles/{id}/usage
```

### 当前实际实现（2.9）

已实现：

```text
GET/POST /api/v1/roles
POST /api/v1/roles/import
GET /api/v1/roles/{id}/export
GET/PATCH/DELETE /api/v1/roles/{id}
GET  /api/v1/roles/{id}/activation-preview
POST /api/v1/roles/{id}/activate          # confirm=true + policy_hash
POST /api/v1/roles/{id}/deactivate
POST /api/v1/roles/{id}/terminal-token
POST /api/v1/role/tasks
GET  /api/v1/role/tasks
GET  /api/v1/role/tasks/{task_id}
GET  /api/v1/role/devices
GET  /api/v1/role/role-runtime
POST /api/v1/role/token
```

DSH 插件命令：

```text
/aop-role-start
/aop-role-status
/aop-role-stop
```

简化差异：

- 当前只有 `roles.card` JSON，没有不可变 `role_versions`。
- 当前用 `roles.active` + SQLite 部分唯一索引保证单活，没有独立 `user_active_role` 表。
- 角色任务绑定 `role_id + device_id + user_id`，设备轮询后执行。
- 支持 Character Card V2/V1 JSON、PNG `chara` 导入、PNG 导出与角色头像（RGB/RGBA，最大 4 MiB）。
- 当前实现已改为独立 Role Agent：注册空 `aop-role` preset、创建独立 Session，只通过 setup 注册 AOP 任务工具，不挂载 shell/fs。
- 独立 Role Session 已实测：客户端自动打开、Workspace 挂载、输入框可用。
- 真实请求工具列表为：`aop_dispatch_task`、`aop_list_devices`、`aop_list_projects`、`aop_list_tasks`、`aop_task_status`、`working_directory`；没有 shell/fs。
- 真实 `aop_list_projects` 调用成功返回项目信息。
- 角色任务网关闭环：真实 `aop_dispatch_task` → mock 设备领取 → result → `aop_task_status` 回读 `succeeded / LOOP_OK` 已通过。
- 真实 DSH 终端执行：role-scoped task 经 connector → `dsh --profile headless` → workspace 创建 `REAL_DSH_PROOF.txt` → 内容 `REAL_DSH_OK` → 任务 `succeeded` 已通过。
- 端到端：角色模型派发真实任务 `c2062af4...` → 真实 DSH 完成并创建 `E2E_PROOF.txt`；增强后任务结果包含 `output`，角色回读 `E2E_OK`（任务 `e1736f50...`）。
- 项目与角色为多对多：`projects` + `role_project_bindings`；角色启动选择默认项目 Workspace，登记到 `role_sessions`。
- 旧“当前会话叠加”路径已废弃，不再作为角色 Runtime。
- 若 `terminal=true` 且 `files` 不是 `write`，shell 仍可能绕过文件工具限制；激活预览会提示该风险。
- 角色策略 schema 固定 `allow_role_creation/device_management/pairing=false`；默认 `files=none`、`terminal=false`。
- 激活先返回策略摘要和警告，并要求确认 `policy_hash`；终端令牌/任务接口再次检查 `terminal` 策略。
- 角色聊天在 DSH Web 的独立 Role Session 内可用（已实测）；AOP 侧角色 usage/审计页面已实现；知识库已实现（见下）。

### 知识库两档检索落地（2026-12-22 晚）

统一入口仍是 `server/hub/knowledge.py`，新增 `server/hub/rag.py` 负责可选的远程检索服务：

- 配置：`HUB_KNOWLEDGE_RAG_MODE=keyword|hybrid|full`（默认 keyword，生产现状）、`HUB_KNOWLEDGE_RAG_URL`、`HUB_KNOWLEDGE_RAG_TOKEN`、`HUB_KNOWLEDGE_RAG_TIMEOUT_SECONDS`。
- `keyword`：内置 BM25，零外部依赖；`hybrid`：服务端向量召回（2026-12-23 起本机 `lab/rag` 默认 EmbeddingGemma-300M bf16 + Qdrant，不重排）不重排；`full`：召回后再重排（需服务端配置重排模型，如 Qwen3-Reranker 0.6B；默认未配置时按 hybrid 执行并在响应回 `mode=hybrid`）。
- 上传/删除时把分块镜像到服务（尽力而为，失败只记 warning）；检索只取服务返回的 `document_id/chunk_index/score`，再由中枢按 `owner_id` 从 SQLite 取正文并生成片段，跨用户候选被丢弃；服务异常或结果为空自动回退 BM25，响应 `mode` 字段标明实际模式（前端检索结果顶部显示）。
- 完整版实验环境根目录由 `AOP_RAG_LAB_ROOT` 指定（不入库），代码 `lab/rag/`，机制与基准说明见 `lab/rag/README.md`：4 文档/62 块/13 题，Qwen3 双模型基线 Hit@1 0.6154(BM25) → 0.8462(hybrid) → 0.9231(full)、延迟 1.2ms / 44.6ms / 365ms、显存 2479 MB；2026-12-23 轻量化实验后默认改为 EmbeddingGemma-300M bf16 hybrid（无重排），Hit@1 0.9231 / Hit@3 1.0 / MRR 0.9487、平均 48.9ms、服务态显存 600.2 MB，详见 `lab/rag/README.md`。hub+服务端到端（上传→查询→删除）与 DeepSeek 引用生成（2 题）均已验证（基于旧基线，新默认已用 `/health` + `/search` 冒烟复核）。
- Docling 版式/表格解析（2026-12-24 更新）：已在独立 venv（不动主 RAG CUDA torch）实现 `--parser docling`（`AOP_DOCLING_OCR` 默认关、`AOP_DOCLING_TABLES` 默认开，输出 Markdown）。实测表格结构/表头保真显著优于 pypdf，但固定 1200/120 滑窗下管道表格与格式符导致 hybrid Hit@1 从 0.9231 降到 0.7692（Hit@3 仍 1.0），解析耗时约 160 倍，故**默认仍为 `pypdf`**，Docling 作为可选离线解析能力保留；详见 `lab/rag/README.md`。
- 未做：Docling 结构感知切块与 OCR 默认接入、完整版生产部署、每用户独立 Qdrant collection（当前按 `owner_id` 载荷过滤）、后台异步入库与失败重试队列。原设计中“每用户独立 collection”等按租户隔离的强化项仍待后续。

### 跨端消息卡片（2026-12-24 落地）

- 定位：跨端同步的系统事件卡片（非聊天 UI，DSH Web 仍是唯一对话/工作区界面）。目前事件源：任务完成/失败/取消（`tasks.py`、超时清理 `task_timeout.py`）与后台导出就绪/失败（`exports.py`）。
- 模型 `message_cards`：按 `owner_id` 隔离，`(owner_id, source_key)` 唯一约束 + SAVEPOINT 幂等去重；`kind`/`severity`/`status`（`unread`/`read`/`acked`）与 `payload.links`（仅允许 `#` 前缀内部跳转）。卡片**不含 prompt/result 正文或密钥**，只含状态与 `task_kind`。
- 中枢 API（`/api/v1`）：用户侧 `GET /cards`、`GET /cards/unread-count`、`POST /cards/{id}/read`、`POST /cards/read-all`；设备侧（`X-Device-Key` / Device JWT，需 `dsh.run` scope）`GET /device/cards`（默认过滤已 ack，`include_acked=true` 可查全量）、`POST /device/cards/{id}/ack`（幂等，记 `card.device.ack` 审计）。非本人卡片返回 404，管理员越权读他人卡片同样 404 并写 `admin.content.access_denied` 审计。
- 展示端：AOP 控制台右上角铃铛徽标（10 秒轮询未读数）+ 抽屉（全部已读/单条跳转内部页面）；DSH 终端插件斜杠命令 `/aop-cards [all]` 与 `/aop-card-ack <序号|ID前缀|all>`。

上传应使用流式 multipart 或分片协议，不把 500 MB 整体读入 Python 内存；下载/导出支持 Range 和断点续传。

## 11. 资源预估

- 500 MB 原始文件可能产生数 GB 文本、chunk 和向量；配额应按原始文件计，同时监控派生数据。
- 默认向量模型 EmbeddingGemma-300M 在 CPU 上编码 50 块需约 47 秒、RSS 约 3.4 GB，低配 N150/N305（2C2G 更不行）不应直接部署；完整版需独立 GPU 检索主机或外部 Embedding 服务，低配默认仍走 BM25。
- 每用户一个 Qdrant collection 在 4–6 人规模可以接受，但角色多、文档多时需监控内存与 HNSW 构建时间。
- 解析大 PDF/OCR 是 CPU/RAM 峰值来源，建议独立 worker，限制并发 1–2 和内存上限。
- 选择本地聊天模型时需额外 GPU/内存预算；外部 API 模式只节省本地算力，不节省数据出境风险。

## 12. 验收重点

- 多角色创建成功，但数据库和运行时都只能有一个 active。
- 切换角色后旧 runtime 不能继续回复或调用工具。
- 角色不能读取其他用户 workspace、文档或向量。
- Qdrant 查询缺 user/role filter 时返回错误，不能返回全库结果。
- 500 MB 限制在分片上传、重试和并发上传时仍正确。
- 上传中断、解析失败和删除后不留下孤立文件或向量。
- Web/终端看到同一角色会话，消息顺序不重复。
- 权限扩大后必须再次确认，拒绝授权后工具调用被拒绝。
- 外部模型模式下明确展示数据出境提示，本地模型模式检查资源。
- 角色导出不包含其他用户、系统 Key 或未授权终端凭据。

## 13. 实施阶段

1. 角色定义、Character Card V2 导入导出、单活状态机。
2. 权限提示、用户确认、角色 runtime 与切换。
3. Role Gateway 的 Web SSE 和 DSH SDK/ACP 技术验证。
4. 文件上传、Docling 解析、Qwen3 embedding、Qdrant 索引和引用。
5. 终端 CLI、设备码登录、跨端会话同步。
6. 配额、清理、隔离测试、加密和恢复演练。
7. 外部/本地模型切换和资源治理。

阶段 3 的 SDK/ACP 技术验证是硬门槛；如果 DSH 无法稳定提供交互式会话，必须调整产品承诺，不能把 headless 单轮请求伪装成跨端实时角色。

## 14. 参考

- Character Card V2 社区规范：<https://github.com/malfoyslastname/character-card-spec-v2>
- Docling：<https://docling.ai/>
- Qdrant 多租户：<https://qdrant.org.cn/documentation/production-operations/multitenant-search>
- Qwen3-Embedding：<https://huggingface.co/Qwen/Qwen3-Embedding-0.6B>
- DSH persona 配置：本地 `deepseek-harness/docs/config-catalog.zh.md`
