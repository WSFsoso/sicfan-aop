# SicFAN：实现方案与技术架构

> 产品名称：SicFAN。技术代号：AOP（用于 CLI、服务名、环境变量与路径等标识）。
>
> 完整需求、当前实现边界、资源、部署和验收基线见：[产品需求清单与技术整合规格书](requirements-and-technical-specification.md)。若早期架构描述与当前代码不一致，以代码和该规格书的实现状态为准。

## 1. 结论

采用 **单节点自托管协调中枢 + 终端执行代理 + 外部模型 API**。

- 中枢负责身份、权限、会话、消息、设备、任务状态、事件和审计数据。
- 终端代理负责执行实际工作，包括 DSH、文件工具和其他本地能力。
- DeepSeek API 由中枢的服务端适配器调用，API 密钥不下发到终端。
- 中枢不提供 Shell、文件写入或本地 Agent 执行接口，从架构上防止其变成执行节点。
- 如果确实需要服务器侧扩展，增加一个**逻辑独立的 DSH 工作节点容器**，作为共享设备通过任务 API 接活；它不是中枢进程的一部分，失败或失陷也不会直接获得中枢数据库权限。
- Web 控制台与 DSH Web 分离：中枢 `/web/` 负责账号、服务器、设备和入口管理；每位用户的文件和插件操作在其独立的 DSH Web 中完成。
- 4–6 人、单台 N150/N305 的场景先使用 SQLite WAL；无需为了“未来可能扩展”提前引入 PostgreSQL、Redis、Kafka 或 Kubernetes。

## 2. 方案比较

| 方案 | 优点 | 缺点 | 结论 |
|---|---|---|---|
| A. 自研轻量中枢，DSH 在终端 | 权限边界清楚、资源占用低、符合云端只协调原则 | 需要实现终端适配器和客户端 | **采用** |
| B. DSH 整体部署在服务器 | 初期看似集成快 | DSH 会在云端形成执行面，扩大权限与攻击面；仍难解决多终端本地执行 | 不采用 |
| C. 中枢 + PostgreSQL + Redis + 消息队列 | 易水平扩展、适合多节点 | 运维和备份复杂，对 4–6 人属于过度设计 | 规模确有需要时再迁移 |
| D. 纯云服务器替代家庭迷你主机 | 公网接入和可用性较省心 | 十年持续付费，数据位于第三方主机 | 可作为接入中继，不作为当前默认方案 |

### 已核对的上游状态

- 仓库：`deepseek-ai/deepseek-harness`
- 本地检出的提交：`39163dd3`（2026-11-13）
- 根包版本：`0.2.2-rc.3`，许可证 MIT
- 状态：developer preview，README 明确可能发生破坏性兼容变更；`SAFETY.md` 明确其尚未通过安全审计，不应作为不可信工作负载的唯一安全边界。

因此，中枢不依赖 DSH 内部 Session 存储格式，终端适配器固定上游版本并通过公开的 Python SDK/JSON-RPC 进程边界集成。

## 3. 组件与数据流

```text
浏览器 / 手机 / 电脑客户端
          │ HTTPS + 用户访问令牌
          ▼
┌────────────────────────────────────────┐
│ Ubuntu Server / Docker                 │
│                                        │
│ ┌ FastAPI 协调中枢 ─────────────────┐  │
│ │ 用户/令牌、会话/消息、设备/任务    │  │
│ │ 事件流、DeepSeek API 适配器        │  │
│ │ SQLite WAL + 在线备份              │  │
│ └───────────────────────────────────┘  │
│                    │ 内网任务 API       │
│                    ▼                    │
│ ┌ 可选 dsh-worker 容器 ─────────────┐  │
│ │ DSH headless profile + 原生插件   │  │
│ │ 独立 DSH_HOME / workspace / 凭据  │  │
│ └───────────────────────────────────┘  │
└────────────────────────────────────────┘
          │ WebSocket / 轮询              │ HTTPS
          ▼                              ▼
终端执行代理                        DeepSeek API
（DSH / 本地工具）                  （仅模型推理）
          │
          └─ ACK、执行结果、最终回答
```

WebSocket 只是“有新任务”的实时提示，不是唯一事实来源。SQLite 中的任务记录才是事实来源；断线重连后，终端必须调用轮询接口补齐 `queued` 和 `running` 任务。服务器 worker 同样通过共享设备任务接活，不能直接访问中枢数据库。

## 4. 服务器端最小闭环

当前实现位于 `server/`，提供：

| 模块 | 接口 | 作用 |
|---|---|---|
| 健康检查 | `GET /healthz`、`GET /readyz` | 进程存活与数据库就绪检查 |
| 认证 | `POST /api/v1/auth/login` | 登录并签发访问/刷新令牌 |
| 认证 | `POST /api/v1/auth/register` | 使用一次性邮箱邀请完成注册并自动登录 |
| 认证 | `POST /api/v1/auth/refresh` | 旋转刷新令牌，旧令牌立即失效 |
| 认证 | `POST /api/v1/auth/logout` | 撤销当前刷新令牌 |
| 找回 | `POST /api/v1/auth/password/forgot` | 邮件可用时发送一次性重置链接，否则提示联系管理员 |
| 找回 | `POST /api/v1/auth/password/reset` | 单次重置密码并使全部旧会话失效 |
| 用户 | `GET/POST /api/v1/users` | 成员列表；管理员创建 4–6 名成员 |
| 管理 | `POST/GET /api/v1/admin/invites` | 管理员生成、查看邮箱绑定的注册邀请 |
| 管理 | `PATCH /api/v1/admin/users/{id}/email` | 管理员绑定或更正用户邮箱 |
| 管理 | `POST /api/v1/admin/users/{id}/password-reset` | 管理员生成 30 分钟一次性恢复链接 |
| 会话（遗留） | `POST/GET/PATCH /api/v1/conversations` | 兼容旧接口，不作为 Web 主界面；DSH 是会话数据源 |
| 消息（遗留） | `POST/GET /api/v1/conversations/{id}/messages` | 兼容旧 API，不复制 DSH 会话 |
| 模型（遗留） | `POST /api/v1/conversations/{id}/reply` | 保留直接 DeepSeek 调用能力，不用于 DSH 工作区 |
| 整理（遗留） | `POST /api/v1/conversations/{id}/summarize` | 保留旧摘要能力 |
| 设备 | `POST /api/v1/devices/pairing-code` | 已登录活动用户生成 10 分钟一次性终端绑定码 |
| 设备 | `POST /api/v1/devices/pair` | 终端插件用绑定码配对并领取一次性设备 Key |
| 设备 | `POST/GET /api/v1/devices` | 注册私有/共享设备、声明能力、签发一次性设备密钥 |
| 设备 | `POST /api/v1/devices/{id}/revoke` | 撤销丢失或不再使用的设备 |
| 任务 | `POST/GET /api/v1/tasks` | 创建任务、查询状态；支持幂等键 |
| 任务 | `POST /api/v1/tasks/{id}/cancel` | 取消尚未开始的任务 |
| 终端 | `POST /api/v1/devices/token` | 设备 Key 换取 15 分钟 Device JWT（scope 取自设备声明的 `dsh.run` / `shell.exec` 能力） |
| 终端 | `GET /api/v1/devices/{id}/tasks` | 断线补偿与离线轮询 |
| 终端 | `POST /api/v1/device/tasks/{id}/ack` | 标记任务开始执行 |
| 终端 | `POST /api/v1/device/tasks/{task_id}/result` | 回传结果、错误、最终回答；回答可写回关联会话 |
| 终端 | `POST /api/v1/device/tasks/{task_id}/artifacts` | `shell.exec` 终端上传产出文件到任务关联项目的 `artifacts/<任务ID>/` |
| 实时 | `WS /api/v1/ws/devices/{device_id}` | 任务通知和心跳 |
| 同步 | `GET /api/v1/events?after={id}` | 各端按递增序号补偿同步 |
| Web 控制台 | `GET /web/` | 登录、概览、用户/设备/任务与独立 DSH Web 入口 |
| 管理统计 | `GET /api/v1/admin/stats` | 管理员查看用户、节点、任务和存储状态 |
| 用户管理 | `GET /api/v1/admin/users` | 管理员查看用户及工作区入口 |
| 工作区入口 | `PATCH /api/v1/admin/users/{id}/dsh-web` | 管理员为每个用户绑定独立 DSH Web 地址 |
| 我的工作区 | `GET /api/v1/workspace` | 用户只读取自己的 DSH Web 入口 |

交互式 OpenAPI 文档由 FastAPI 在 `/docs` 提供。根路径 `GET /` 重定向到 `/web/`。

## 5. 核心约束

### 5.1 数据隔离

- 私有会话：仅所有者可读。
- 共享会话：所有启用成员可读并追加消息；仅所有者或管理员可修改元数据。
- 私有设备：只有所有者可以登记和派发任务。
- 共享服务器节点：只有管理员能登记；所有启用成员可以使用，但每项任务仍归属于实际提交者。
- 设备只能领取分配给自己的任务，不能更新其他设备或其他用户的任务。
- 设备声明 `capabilities`，中枢拒绝派发设备未声明的任务类型。

### 5.2 任务状态机

```text
queued ──ACK──> running ──result──> succeeded
   │                └────result────> failed
   └──────────────result───────────> succeeded/failed
   └──────────────cancel────────────> canceled
```

终态不可被后续结果覆盖。创建任务支持 `Idempotency-Key`，避免网络重试造成同一工作被执行两次；但终端仍应将实际执行设计成幂等，因为“任务记录不重复”不等于所有外部副作用都天然幂等。

### 5.3 会话与记忆

- 原始消息是完整事实记录。
- `summary` 是面向后续模型调用的压缩上下文，不替代原始消息。
- 当前共享粒度为“全组共享”，不是任意小分组；如后续需要项目空间，再增加 Workspace 与 ACL 表。

### 5.4 注册与账号找回

- **不开放匿名注册**。4–6 人私域采用邀请制：管理员创建绑定邮箱的一次性邀请，用户在 Web 端设置用户名和密码。
- 首次安装创建唯一管理员时**强制提供邮箱 SMTP 授权**：服务端先实际连接、协商 TLS 并使用账号/授权码完成登录验证，失败则不创建管理员；授权码加密保存且不回显。之后可在控制台“通知中心”验证并更新 SMTP 配置。
- 邀请默认 72 小时有效、只能使用一次，令牌只保存 SHA-256 哈希；数据库泄露不会直接得到可用邀请。
- SMTP 就绪后邀请、密码找回与账号生命周期邮件自动发送，并在站内通知中心记录每次通知的主题、收件人、邮件状态（sent/failed/skipped/info）与失败原因，管理员可查看全部、成员仅可查看与自己相关的记录。
- 管理员可提供公网域名：服务端从服务器回源请求 `https://域名/api/v1/bootstrap/status`，必须返回 200 且 JSON 符合本系统特征才保存；验证通过后所有邀请/恢复链接与邮件中的链接均以该公网域名为基础。未提供公网域名时，控制台按组网方式列出当前访问地址、本机回环与局域网地址候选，并支持自定义基址生成链接后由管理员自行转发。
- 忘记密码接口总是返回统一受理结果，避免枚举账号。SMTP 可用时发送 30 分钟一次性重置链接；不可用时管理员在控制台生成同等级别链接。
- 重置成功后 `token_version` 加一并撤销全部刷新令牌。旧的访问 JWT 即使未过期也会立即失效。
- 密码要求至少 12 个字符；登录和找回接口应由反向代理限速，防止暴力尝试。

## 6. 技术选型

| 项目 | 选择 | 原因 |
|---|---|---|
| 语言 | Python 3.12+ | DSH 有 Python 生态，服务端开发效率高 |
| Web | FastAPI + Uvicorn | REST、WebSocket、OpenAPI 一体，资源需求低 |
| 数据库 | SQLite + SQLAlchemy + Alembic | 单节点足够、备份简单，同时保留迁移路径 |
| 密码 | Argon2（pwdlib） | 专用密码哈希，不保存明文 |
| 令牌 | JWT 访问令牌 + 数据库刷新令牌 | 短期访问、可撤销刷新、轮换 |
| 模型 | httpx 调用 DeepSeek API | 不做本地推理，密钥仅服务端可见 |
| 部署 | Docker Compose，单 Uvicorn worker | 与 SQLite/内存连接表一致，避免多 worker 状态分裂 |
| 系统 | Ubuntu Server LTS | 免费、资料多、适合低功耗长期运行 |

## 7. DSH 的接入方式

已核对实际仓库：DSH 是 Cordis 驱动的“一切皆插件”Agent Harness，提供 `web`、`headless`、`sdk`、`sdk-minimal`、`acp` profile；其 Session 是仅追加事件日志，执行、工具、沙箱、会话持久化都可作为 seam 替换。当前仍处于 developer preview，README 明确会有关键兼容性变更。因此接缝应选稳定的进程外协议，而不是依赖内部数据库格式或给核心打补丁。

DSH 不应被直接导入中枢进程。交互式终端适配器应作为独立程序，优先使用其 **Python SDK**：SDK 通过换行分帧的 JSON-RPC 驱动 `dsh --profile sdk` 子进程，并提供 `DeepSeekHarness`、`run()`、`resume_session()` 与通知流。服务器端的一次性扩展任务则使用 `headless` profile 的 `--json` NDJSON 输出，进程结束即释放资源。两种方式都不解析 DSH 内部 Session JSONL 作为中枢协议；该格式属于快速演进的内部契约。

1. 在终端安装固定版本的 `deepseek-harness-sdk`，使用独立虚拟环境、显式 `DSH_HOME` 和隔离 workspace。
2. 用用户令牌注册设备，安全保存只显示一次的设备密钥。
3. 建立 WebSocket 并定期心跳；重连后拉取本设备未完成任务。
4. 校验 `kind` 与本地允许列表，拒绝未声明能力。
5. 发送 ACK 后，以 `DeepSeekHarness(profile="sdk-minimal", ...)` 执行任务；需要完整工具与交互审批时改用 `sdk` profile。
6. 回传 `final_response`、`finish_reason`、本地 `dsh_session_id` 和必要错误，不默认上传完整工具轨迹。
7. 重启后先检查 `running` 任务，再决定恢复本地 Session 或将来回传为失败，避免盲目重复有副作用的操作。

设备能力限定为白名单：`dsh.run`（DSH headless 任务）与 `shell.exec`（终端本地非交互脚本任务）。`shell.exec` 遵循「中枢只做记录与规划」：中枢校验 payload、排队并记录任务与结果，绑定的终端设备领取任务后在本地工作目录以非交互 shell 执行，回传 stdout / stderr、退出码与声明的产出文件（上传到关联项目的 `artifacts/<task_id>/`），中枢进程内不执行任务脚本。`shell.exec` payload 仅允许 `command`、`cwd`（相对终端工作目录）、`timeout_seconds`（1–3600）、`output_files`（最多 20 个相对路径）。`sdk-minimal` 默认带持久 shell，且文档说明其固定为 `danger-full-access`，因此必须在专用操作系统用户、受限目录或容器中运行；不要把它直接暴露给不可信用户。DSH 的本地 Session 日志保存完整执行轨迹，中枢保存跨终端的用户可见消息和任务元数据：**终端是执行事实源，中枢是路由与协作事实源**，通过 `task_id` 与 `dsh_session_id` 关联，不复制两份互相竞争的会话真相。

## 8. 原生插件与服务器扩展兼容性

### 8.1 三类“扩展”不要混为一谈

| 扩展位置 | 能否直接使用 DSH 原生插件 | 说明 |
|---|---|---|
| 终端上的 DSH profile | **可以，原样使用** | 插件按 `web`、`headless`、`sdk` 等 profile 安装，受 DSH 版本与 `engines.dsh` 约束 |
| 中枢 `/reply` 接口 | **不可以** | 它直接调用 DeepSeek API，没有 Cordis 插件树、工具注册表或沙箱 |
| 服务器上的独立 DSH worker | **可以** | worker 是真实 DSH 运行时，原生插件装进它自己的 profile；它不是中枢进程的一部分 |

因此，“把插件放到服务器”并不等于“把插件装进 FastAPI 中枢”。正确做法是让插件继续依赖 DSH 运行时。

### 8.2 哪些插件适合服务器 worker

| 插件类型 | 终端 DSH | 服务器 DSH worker | 建议 |
|---|---|---|---|
| 工具、服务、搜索、文档处理类 | 可以 | 可以 | 适合放在服务器，需固定版本并限制数据访问 |
| MCP/API 连接器 | 可以 | 可以 | 适合，但凭据应使用专用低权限账号 |
| 定时、Webhook、批处理类 | 可以 | 可以 | 服务器 worker 的主要价值场景 |
| 仅 UI 的卡片/页面插件 | 可以 | 需要 `web` profile | `headless`/`sdk` 没有浏览器界面，不建议为此公开 Web UI |
| 浏览器、桌面自动化、个人文件工具 | 可以 | 通常不适合 | 数据和操作都在终端，应留在终端 |
| 任意来源、未审计插件 | 风险高 | 风险更高 | 不进入服务器 worker 允许列表 |

插件兼容性仍由上游决定：当前 DSH 是 developer preview，插件也按 profile、DSH 版本和 peer 依赖安装。服务器 worker 必须固定 DSH 版本，不能把“安装成功”误认为“安全可信”。

### 8.3 推荐的服务器扩展节点

```text
用户 A/B/C ──普通 HTTPS──> 中枢（无执行权限）
                              │ 共享设备任务
                              ▼
                    dsh-worker 容器（可选）
                    ├─ 独立 DSH_HOME / profile
                    ├─ 已审核原生插件
                    ├─ 独立 workspace
                    ├─ 专用模型 API Key
                    └─ 非 root、无 Docker socket、无中枢数据库
```

- 管理员注册一个 `shared: true` 的设备，例如 `Server DSH`，能力声明为 `dsh.run`。
- 4–6 名成员都可以向该共享设备派发任务；私有设备仍只有所有者可用。
- worker 领取任务、ACK、调用 DSH，成功后回传 `final_response`；若任务关联会话，中枢将其写成 `assistant` 消息。
- 推荐一次只跑 1 个任务，最多 2 个并发；服务器扩展不是用来承担高并发推理的。
- 插件用 `dsh plugin --profile <profile> add <来源>` 安装到 worker 持久化的 `DSH_HOME`，每个 profile 单独安装。
- worker 使用专用 `DEEPSEEK_API_KEY`，不要复用管理员凭据；插件能读到进程环境，因此环境变量也必须最小化。
- 先在隔离 workspace 中运行可信、无破坏性的插件；不建议把 `sdk-minimal` 的默认 `danger-full-access` 当作安全边界。

### 8.4 Web 控制台与独立 DSH Web

中枢的 `/web/` 是账号与入口控制台，DSH Web 是唯一的对话和工作区界面：

- 管理员在中枢 Web 控制台维护账号、共享节点、任务、服务器状态，并为每个用户绑定独立 DSH Web 地址。
- 普通用户登录后默认进入“DSH 工作区”启动页；对话、文件、会话历史和插件操作全部在 DSH 原生 UI 中完成。
- AOP 不再提供第二套聊天输入框，也不复制 DSH 的消息、文件和插件数据。中枢只保留账号、入口、节点和自动化任务。
- DSH Web 负责原生聊天、工作区文件、插件浏览与插件来源管理。
- 中枢不代理 DSH Web 的 HTTP/WebSocket，也不代理插件商店请求。这样插件商店保持 DSH 原生协议，来源行为与直接运行 DSH 一致。
- 每个用户必须有自己的 DSH 进程、`DSH_HOME`、workspace 和浏览器令牌；不能把同一 DSH Web 地址分配给多个用户。

安全边界：

- DSH Web 是单用户令牌认证。中枢保存入口地址，但 DSH 自身仍执行 token 交换和 Cookie 签名。
- 推荐生产环境为每个用户使用独立主机名（例如 `alice.example.com`）。本机演示可以共用 `localhost` 的不同端口，因为 DSH 的会话 Cookie 名包含实例 authority；生产隔离仍应使用子域，避免同主机 Cookie 被其他实例的进程读取。
- DSH Web 的启动地址含凭据，只应通过中枢账号可见，不应写入日志、截图或公共文档。
- DSH Web 的插件安装脚本可执行代码并读取模型 Key；用户插件生态的开放程度必须与“可信成员”前提匹配。

### 8.5 单点登录与模型凭据

AOP 账号是唯一的产品登录入口。DSH Web 没有独立用户账户，只使用进程启动令牌；模型登录也不是 DSH 账户，而是模型供应商凭据。

当前本地实现：

- AOP 登录后打开带启动令牌的 DSH 地址，浏览器换取 DSH 会话 Cookie，不出现 DSH 登录页。
- 管理员在“默认模型”中配置默认 API Key 与 Base URL；Key 使用 `HUB_CREDENTIAL_ENCRYPTION_KEY` 派生的 Fernet 密钥加密后保存，页面和 API 不回显。
- 未配置个人 Key 的用户使用管理员默认方案；默认 Key 在 DSH 启动时注入 `DEEPSEEK_API_KEY`，默认接口注入 `DEEPSEEK_BASE_URL`。
- 修改默认 Key 或接口需要重启对应 DSH 实例才生效；重启不会影响个人 Key。
- 用户在 AOP“模型设置”中保存个人 `DEEPSEEK_API_KEY`，后端写入其独立 `DSH_HOME/.credentials.yaml`，权限为仅当前系统用户可读。
- AOP 不在业务数据库保存个人 Key，也不在日志或 API 响应中回显 Key。
- 个人 DSH 凭据文件热加载，保存后下一次模型请求生效，不需要重启 DSH。
- 优先级：个人 Key > 管理员默认 Key > 环境变量 `DEEPSEEK_API_KEY` > 未配置。
- `HUB_DSH_HOME_ROOT` 必须指向 AOP 可写的共享 DSH_HOME 根目录。跨主机部署时，应由工作区代理代写，不能假设 AOP 能直接访问远端文件。
- 生产环境仍建议在 DSH 入口前增加一次性票据和反向代理 Cookie 注入，避免把 DSH 启动令牌放进浏览器历史。

### 8.6 当前落地状态

中枢已支持共享设备、共享设备任务和结果写回会话，数据库迁移当前为 `e4f5a6b7c8d9`；在 `7a1b2c3d4e5f` 共享 worker、`9c2d3e4f5a6b` 每用户 DSH 入口、`a1b2c3d4e5f6` 邀请找回、`b2c3d4e5f6a7` 默认模型、`c3d4e5f6a7b8` 唯一管理员、`d4e5f6a7b8c9` 生命周期、`e5f6a7b8c9d0` 终端绑定码、`f6a7b8c9d0e1` 设备凭据版本、`a7b8c9d0e1f2` 角色、`b8c9d0e1f2a3` 角色策略、`c9d0e1f2a3b4` 角色头像之上，新增了项目、角色-项目多对多绑定和角色 Session；其后 `c2d3e4f5a6b7` 导出任务、`d3e4f5a6b7c8` 模型用量记账、`e4f5a6b7c8d9` 知识库文档/分块（纯文本切块 + BM25 关键词检索，最小闭环）。独立 `worker/` 已提供基于 `headless` profile 的 DSH 执行骨架和 Compose profile，但**不预装任何第三方插件**，避免把未审核供应链带进基础镜像。插件是否真正兼容仍须按名称、版本和 profile 逐个验证；在未通过任务调用 DSH worker 时，中枢普通 `/reply` 仍然没有插件能力。Web 控制台和真实 DSH Web 已完成本机联调；AOP 负责账号、入口和模型凭据，DSH 负责对话与工作区数据。

## 9. 安全与运维基线

- 服务容器只绑定 `127.0.0.1:8000`，通过 HTTPS 反向代理或私有组网发布。
- 先配置 SSH 再启用 UFW；不对公网开放数据库和容器端口。
- 使用非 root 容器、只读根文件系统、移除 Linux capabilities。
- 密钥只放 `.env` 或秘密管理器，`.env` 不提交版本库。
- 个人模型 Key 只写入对应 `DSH_HOME/.credentials.yaml`，AOP 数据库不保存；`HUB_DSH_HOME_ROOT` 所在卷必须限制为服务账号可读写。
- 管理员默认模型 Key 加密后保存在 AOP 数据库；`HUB_CREDENTIAL_ENCRYPTION_KEY` 必须稳定保存，丢失后只能重录默认 Key。
- 模型 Key 的写入接口只允许当前登录用户操作，管理员也不能通过接口读取其他用户的个人 Key 明文。
- 日志不记录密码、访问令牌、刷新令牌、设备密钥、邀请/找回令牌和 DeepSeek 密钥。
- 邀请、密码恢复链接和每用户 DSH Web 启动地址都含凭据，只返回给必要主体；不应写入普通日志、截屏或公共知识库。
- 找回密码后必须同时撤销刷新令牌并递增访问令牌版本；只改密码而不撤销会话不算完整找回。
- SQLite 在线备份只是第一步；还需把备份复制到另一台设备，并定期做恢复演练。
- 当前连接表是单进程内存结构，因此必须保持单 worker；扩容前先迁移到显式消息总线。

## 10. 十年预算测算

以下只计算基础运行成本，**不含 DeepSeek API 费用**。价格会随市场变化，应以下单时实际报价为准。汇率按 1 美元约 7.2 元、居民电价按 0.6 元/kWh 估算；功耗取业界常见的小主机 24 小时平均 10–15W。

| 项目 | N150 方案 | N305 方案 | 说明 |
|---|---:|---:|---|
| 32GB 迷你主机 | 约 1,600 元 | 约 2,500 元 | 含基础 SSD；配置与渠道差异较大 |
| 小型 UPS | 约 700 元 | 约 700 元 | 防瞬时断电与安全关机 |
| 异地备份盘 | 约 500 元 | 约 500 元 | 不能与主机共用同一块盘 |
| 十年电费 | 约 530 元 | 约 790 元 | 0.6 元/kWh，10W / 15W 均值 |
| 维修与更换预留 | 约 800 元 | 约 800 元 | 电源、SSD、风扇等 |
| **合计** | **约 4,130 元** | **约 5,290 元** | 未计网络与 API |
| **相对 6,000 元余量** | **约 1,870 元** | **约 710 元** | N305 余量较紧 |

结论：N150 32GB 在十年预算内更稳；N305 性能余量更大，但若实际采购价明显高于测算，就会侵蚀维修和备份预算。中枢本身不推理，CPU 通常不是瓶颈；若长期启用 DSH 扩展 worker、并发任务或全文索引，N305 的余量更有意义。**优先保证 32GB 内存、可靠 SSD、UPS 和异地备份，再决定 N150 或 N305。**

公开市场参考（2026 年价格波动较大，仅作量级参考）：[Mini PC Lab 2026 对比](https://minipclab.com/blog/best-mini-pc-for-home-server)、[2026 家庭服务器选型](https://dev.to/selfhostingsh/best-mini-pcs-for-home-servers-in-2026-2b0i)。

## 11. 分阶段实施

1. **本阶段**：服务器最小闭环、迁移、测试、备份、Ubuntu 部署。
2. **共享节点基础**：已支持管理员登记共享服务器设备、成员派发任务及结果写回。
3. **DSH 原生工作区**：AOP 已完成统一登录、邀请注册、找回密码和入口控制；真实 DSH Web 作为唯一对话与工作区界面，AOP 不再维护第二套聊天。[本地真实 DSH](local-simulation.md)可一键启动并验证入口隔离。
4. **部署层下一阶段**：把本机已验证的独立 DSH Web 迁移到独立主机名，接入反向代理与 TLS，并验证原生插件来源。
5. **执行扩展**：选定首批可信插件，完善隔离的 DSH worker；按需选择 `headless` 或 `sdk` profile。
6. **终端接入**：Linux/Windows 终端适配器，让个人设备上的 DSH 插件也可通过同一任务模型使用。
7. **随后**：移动端适配、全文搜索、附件、更细粒度工作区和通知规则。
8. **确有负载证据时**：再评估 PostgreSQL、独立消息队列与多实例。
