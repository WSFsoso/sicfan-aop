# SicFAN 产品需求清单与技术整合规格书

> 文档版本：1.0  
> 编制日期：2026-11-27  
> 适用项目：SicFAN 仓库  
> 产品名称：SicFAN  
> 技术代号：AOP（CLI、服务名、环境变量与路径等标识保持不变）  
> 当前 DSH 基线：`@deepseek-ai/dsh@0.2.2-rc.3`  
> 文档性质：产品需求、技术设计、集成实施、部署运维和验收的合并基线

> 当前实现基线与已知边界见 `README.md` 与 `docs/architecture.md`。

## 文档导航

- [0. 文档阅读说明与状态定义](#0-文档阅读说明与状态定义)
- [1. 项目背景、问题定义与建设目标](#1-项目背景问题定义与建设目标)
- [2. 角色、使用场景与业务边界](#2-角色使用场景与业务边界)
- [3. 当前实现基线与能力边界](#3-当前实现基线与能力边界)
- [4. 完整产品需求清单](#4-完整产品需求清单)
- [5. 非功能需求与建议验收指标](#5-非功能需求与建议验收指标)
- [6. 总体架构与整合方式选择](#6-总体架构与整合方式选择)
- [7. AOP 与真实 DSH Web 的详细整合](#7-aop-与真实-dsh-web-的详细整合)
- [8. 模型默认方案、个人方案与凭据整合](#8-模型默认方案个人方案与凭据整合)
- [9. 任务系统、设备接入与终端连接](#9-任务系统设备接入与终端连接)
- [10. 插件整合与供应链要求](#10-插件整合与供应链要求)
- [11. 遗留会话接口与 DSH 会话的关系](#11-遗留会话接口与-dsh-会话的关系)
- [12. Web 前端与交互技术细节](#12-web-前端与交互技术细节)
- [13. API 清单与协议约定](#13-api-清单与协议约定)
- [14. 数据模型、迁移与保留策略](#14-数据模型迁移与保留策略)
- [15. 配置项与环境依赖](#15-配置项与环境依赖)
- [16. 使用方式：从本地启动到日常操作](#16-使用方式从本地启动到日常操作)
- [17. 生产部署拓扑与整合实施细节](#17-生产部署拓扑与整合实施细节)
- [18. 资源需求、容量估算与成本边界](#18-资源需求容量估算与成本边界)
- [19. 安全设计与威胁应对](#19-安全设计与威胁应对)
- [20. 备份、恢复、升级与故障处理](#20-备份恢复升级与故障处理)
- [21. 日志、监控、审计与告警](#21-日志监控审计与告警)
- [22. 测试策略与验收方案](#22-测试策略与验收方案)
- [23. 分阶段实施路线与交付物](#23-分阶段实施路线与交付物)
- [24. 风险登记册与应对措施](#24-风险登记册与应对措施)
- [25. 待决策事项与建议默认值](#25-待决策事项与建议默认值)
- [26. 需求到实现与验收的追踪矩阵](#26-需求到实现与验收的追踪矩阵)
- [27. 上线前检查清单](#27-上线前检查清单)
- [28. 关键文件与后续维护地图](#28-关键文件与后续维护地图)
- [29. 推荐的数据库与接口演进原则](#29-推荐的数据库与接口演进原则)
- [30. 最终实施基线](#30-最终实施基线)
- [31. 账号初始化与数据生命周期](#31-账号初始化与数据生命周期)
- [32. 角色卡 Runtime 与知识库](#32-角色卡-runtime-与知识库)
- 附录 A–C：验收记录模板、禁止作为验收证据的表述、文档变更记录
- 附录 D–F：典型业务场景、组件故障降级、团队分工与交付责任

---

## 0. 文档阅读说明与状态定义

本文档不是单纯的概念方案，也不是对现有功能的宣传清单。它同时承担四项职责：第一，完整描述系统要解决什么问题、服务哪些角色、必须具备哪些能力；第二，说明 AOP 与 DeepSeek Harness（DSH）如何整合，以及为什么采用这种整合方式；第三，给出本地开发、多人使用、服务器部署、终端接入、插件管理、备份恢复和安全加固的技术细节；第四，明确当前实现与后续规划的差距，防止把模拟功能、测试替身或设计目标误认为已经上线的能力。

本文使用以下状态标记：

| 标记 | 含义 |
|---|---|
| **已实现** | 当前仓库中存在对应代码和接口，不能据此推断已经生产部署 |
| **已验证** | 已通过自动化测试或本机真实进程联调；验证范围以文中说明为准 |
| **部分完成** | 主干链路存在，但生命周期、生产加固、异常恢复或跨主机能力仍不完整 |
| **规划** | 推荐的目标设计，当前代码尚未实现 |
| **待决策** | 需要产品、预算或安全负责人选择后才能定稿 |

阅读时应遵循“代码事实优先于早期概念文档”的原则。项目早期曾考虑通过 Python SDK/JSON-RPC 驱动 DSH；当前仓库中的实际服务器 worker 使用的是 **Node.js 进程 + DSH headless CLI + NDJSON 输出解析**。ACP、SDK 和终端共享会话属于后续可选路线，不应与当前已实现路径混淆。

### 0.1 一句话目标

建设一个面向 4–6 人可信小团队、可长期自托管的 AI 工作入口：用户只登录 AOP，由 AOP 管理账号、模型方案、个人 DSH 工作区入口、执行节点和自动化任务；实际对话、文件、会话历史与插件继续由真实 DSH 负责，避免重复开发一套 Agent 和聊天系统。

### 0.2 核心结论

1. **AOP 是控制面，DSH 是交互面和工作区数据面。** AOP 不应变成 Shell 执行器，也不应复制 DSH 的会话和插件数据。
2. **整合采用进程边界，不采用源码侵入。** 不修改 `deepseek-harness/` 上游源码，不依赖其内部 Session 存储格式，不 fork 一套需要长期追上游的 UI。
3. **账号体系统一，但不伪造 DSH 多用户能力。** 每个用户仍运行独立 DSH Web 进程、独立 `DSH_HOME` 和 workspace；AOP 负责入口分发和访问编排。
4. **模型方案采用“个人覆盖默认”。** 用户可配置个人 Key；未配置时使用管理员默认 Key 与接口；环境变量作为后备。
5. **终端和服务器执行统一抽象为设备任务。** 执行节点通过设备 Key 出站轮询、ACK、回传结果，不要求家庭终端开放入站端口。
6. **小团队先用 SQLite WAL 和单 Uvicorn worker。** 只有出现真实并发、队列或多实例需求后，才评估 PostgreSQL、独立消息总线和多副本。

---

## 1. 项目背景、问题定义与建设目标

### 1.1 背景

小团队使用 AI Agent 时通常会同时遇到四类问题。第一，每个人单独安装和配置工具，模型 Key、插件版本、工作目录和会话记录分散，管理员无法统一维护。第二，简单把所有执行能力放到一台服务器，会扩大 Shell、文件系统和第三方插件的权限边界，个人电脑上的本地文件和桌面自动化又无法真正集中。第三，如果自研完整聊天与 Agent UI，会重复实现 DSH 已具备的会话、工具、插件、工作区和模型配置能力，并持续承担上游兼容成本。第四，家庭或小型服务器长期运行还需要考虑断电、磁盘、备份、密钥轮换、远程接入和升级回滚，而不是只完成一次 Demo。

AOP 的建设目的不是替代 DSH，而是在 DSH 之外提供稳定的私有协作控制面：谁可以登录、使用哪个工作区、采用哪套模型方案、哪些设备可以执行任务、任务是否完成、如何备份和恢复，都由 AOP 负责；具体如何对话、调用工具、保存 DSH 会话、浏览工作区和安装插件，则由 DSH 自己负责。

### 1.2 产品目标

| 编号 | 目标 | 衡量方式 |
|---|---|---|
| G-01 | 用户只感知一套 AOP 账号 | 正常路径不要求注册 DSH 账号；打开工作区不显示 DSH 登录页 |
| G-02 | 复用真实 DSH 原生能力 | 对话、文件、会话历史和插件均在 DSH 原生 UI 中完成 |
| G-03 | 用户数据隔离 | 每用户独立 DSH 进程、`DSH_HOME`、workspace 和启动凭据 |
| G-04 | 模型配置可集中也可个人化 | 管理员提供默认 Key/接口，用户可覆盖并随时回退 |
| G-05 | 终端与服务器任务统一 | 同一设备、任务、ACK、结果模型支持本地与共享 worker |
| G-06 | 适合低功耗长期自托管 | 无 GPU 依赖，单节点可运行，资源可限额，备份恢复可操作 |
| G-07 | 安全边界可解释 | 明确哪些组件能读数据库、模型 Key、用户文件和执行 Shell |
| G-08 | 上游升级可控 | DSH 固定版本，先验证再升级，不追踪不受控的 latest |

### 1.3 非目标与明确不做事项

以下内容不属于当前最小闭环，也不应通过隐式方式混入：

- 不在 AOP 中重新实现完整聊天、代码编辑器、插件市场或 Agent 工具系统。
- 不把多个用户塞进同一个 DSH Web 单用户进程，再通过前端隐藏菜单假装隔离。
- 不让 FastAPI 中枢直接执行任意 Shell、读取任意宿主机文件或加载 DSH 第三方插件。
- 不直接解析、修改或复制 DSH 内部 Session JSONL/数据库，把它当作稳定公共 API。
- 不为了未来可能的规模提前引入 Kubernetes、Kafka、Redis Cluster 或多区域高可用。
- 不在基础镜像中预装来源不明的第三方插件。
- 不承诺家庭单主机等同于云厂商高可用，也不把模型 API 可用性纳入 AOP 自身可用性承诺。
- 当前不提供按用户 Token 计费、完整配额、流式任务进度、移动端原生应用或终端 ACP 共享会话。

---

## 2. 角色、使用场景与业务边界

### 2.1 角色定义

| 角色 | 主要职责 | 明确限制 |
|---|---|---|
| 系统管理员 | 初始化管理员、配置默认模型、邀请成员、绑定工作区、登记共享节点、查看服务器状态 | 不应通过 API 读取用户个人 Key 明文；操作系统层仍是高权限主体 |
| 普通成员 | 登录、使用自己的 DSH 工作区、配置个人 Key、登记私有设备、创建和查看自己的任务 | 不能读取他人私有工作区、任务或设备 Key |
| 共享工作节点 | 以设备身份领取分配给自己的任务，调用独立 DSH runtime | 不能使用用户 JWT，不直接访问 AOP 数据库 |
| 个人终端节点 | 在用户电脑上执行本地任务，访问获授权的本地 workspace | 不作为交互式 DSH Web 的替代品，不默认上传完整工具轨迹 |
| 审计/运维人员 | 备份、恢复、升级、日志与容量管理 | 当前没有独立 RBAC 角色，需要由管理员或系统账号承担 |

### 2.2 核心用户故事

1. 新成员收到一次性邀请，设置自己的用户名和至少 12 位密码，随后自动登录。
2. 成员登录后进入“DSH 工作区”，点击入口，在原生 DSH 页面中开始会话、处理文件或使用插件。
3. 管理员配置统一模型接口和默认 Key；没有个人 Key 的成员可以直接使用。
4. 希望使用个人额度的成员在“模型设置”中保存自己的 Key，DSH 热加载；删除后回退默认方案。
5. 管理员登记服务器共享 DSH 节点，成员可以向其派发 `dsh.run` 任务。
6. 用户在个人电脑登记终端节点，通过出站轮询接收任务，不需要路由器端口映射。
7. 运维人员每天备份 AOP 数据库，并同时备份 DSH_HOME、workspace 和加密主密钥，定期恢复演练。
8. DSH 升级前先在测试用户实例验证插件与模型配置，再逐用户升级，保留回滚数据。

### 2.3 信任边界

当前权限模型适合“可信成员小团队”，不是开放互联网多租户 SaaS。可信成员不代表插件可信，也不代表所有输入都安全。模型提示词、网页内容、文档内容和插件返回均可能包含提示注入或恶意指令；文件权限、网络访问、插件来源和执行目录仍需最小化。

---

## 3. 当前实现基线与能力边界

### 3.1 已实现的主要模块

| 模块 | 当前实现 | 状态说明 |
|---|---|---|
| FastAPI 中枢 | 用户、认证、邀请、找回、设备、任务、事件、管理和工作区 API | 已实现 |
| Web 控制台 | 原生 HTML/CSS/JavaScript，无前端构建依赖 | 已实现 |
| 账号认证 | Argon2 密码哈希、HS256 JWT、数据库刷新令牌轮换、`token_version` | 已实现并测试 |
| 邀请注册 | 邮箱绑定、一次性邀请、默认 72 小时、可选 SMTP | 已实现并测试 |
| 密码找回 | 30 分钟一次性链接、重置后撤销刷新令牌并使旧 JWT 失效 | 已实现并测试 |
| 真实 DSH Web 本地启动 | 便携 Node 24、两个用户独立 DSH Web、捕获启动 URL | 已实现并本机联调 |
| 工作区入口 | 管理员绑定 URL，用户只读取自己的 URL | 已实现并测试 |
| 默认模型方案 | 管理员保存 Key/Base URL，Key 加密入 SQLite | 已实现并测试 |
| 个人模型 Key | 写入用户 `DSH_HOME/.credentials.yaml`，DSH 热加载 | 已实现并联调 |
| 设备任务 | 注册、撤销、能力检查、幂等创建、轮询、ACK、结果、取消 | 已实现并测试 |
| 服务器 worker | Node.js 轮询 AOP，启动 DSH headless，解析 NDJSON | 已实现；测试覆盖核心函数 |
| WebSocket | 设备任务通知和 ping/pong，断线后以轮询补偿 | 已实现 |
| SQLite 运维 | WAL、外键、busy timeout、Alembic、在线备份 CLI | 已实现 |
| Docker 基线 | 非 root、只读根、drop capabilities、健康检查、worker 资源限额 | 已实现配置，未等同于已生产验证 |
| mock 工作区 | 本地文本文件编辑、模拟插件状态、离线回显 | 仅控制面/交互演示，不是真实 DSH |

### 3.2 已验证范围

当前自动化测试覆盖健康检查、认证边界、刷新令牌轮换、会话权限、设备任务生命周期、幂等、共享 worker、Web 权限、邀请注册、密码恢复、个人模型凭据、管理员默认方案和平台后备。worker 的 Node 测试覆盖 DSH 参数、环境变量白名单、NDJSON 结果和错误解析。

本机真实联调曾覆盖：Node `24.22.3` 启动 DSH `0.2.2-rc.3`；Alice/Bob 独立 DSH Web；AOP 跳转到原生 DSH；同一浏览器下两个 DSH 实例使用不同 Cookie 名；个人测试 Key 写入后 DSH 热加载并显示模型；管理员默认测试 Key 在 DSH 重启后生效。测试 Key 仅用于配置链路验证，不能据此声称真实付费模型请求、插件安装和生产反代均已通过。

### 3.3 尚未完成或需要生产化的事项

- DSH Web 的生产级进程监督、按需启动、自动重启、令牌轮换和统一健康检查。
- 一次性 AOP 工作区票据与反向代理 Cookie 注入，避免启动 token 长期存于数据库、浏览器历史和日志。
- 跨主机写入个人 DSH 凭据的工作区代理；当前依赖 `HUB_DSH_HOME_ROOT` 可写共享目录。
- 默认模型配置变更后的自动 DSH 滚动重启；当前需要外部重启。
- 用户级 Base URL/模型名覆盖、Token 计量、预算和配额。
- 终端 ACP/SDK 交互对话、与 Web 会话共享、断点续传和流式任务进度。
- 结构化 JSON 日志、统一请求 ID、集中审计、指标与告警。
- 登录、找回、任务创建和模型接口的应用层限流；目前主要依赖反向代理补充。
- 原生插件逐项兼容性验证、供应链审核和真实模型端到端验收。

---

## 4. 完整产品需求清单

优先级定义：P0 为最小可用与安全上线必需，P1 为正式多人使用应尽快具备，P2 为规模或体验扩展。状态不代表优先级。

### 4.1 账号、认证与成员管理

| 需求 ID | 优先级 | 需求 | 状态/验收要点 |
|---|---|---|---|
| AUTH-001 | P0 | 系统不开放匿名注册 | 已实现；注册必须持有效邀请 |
| AUTH-002 | P0 | 首位管理员通过 CLI 创建 | 已实现；密码交互输入，不落 shell 历史 |
| AUTH-003 | P0 | 用户以用户名和密码登录 | 已实现；失败统一 401，不暴露具体原因 |
| AUTH-004 | P0 | 密码使用专用慢哈希 | 已实现；pwdlib Argon2，不保存明文 |
| AUTH-005 | P0 | 短期访问令牌与可撤销刷新令牌分离 | 已实现；默认访问 30 分钟、刷新 30 天 |
| AUTH-006 | P0 | 刷新令牌旋转，旧令牌不能重用 | 已实现并测试 |
| AUTH-007 | P0 | 登出撤销当前刷新令牌 | 已实现 |
| AUTH-008 | P0 | 密码重置后所有旧会话失效 | 已实现；递增 `token_version` 并撤销刷新令牌 |
| AUTH-009 | P0 | 邀请绑定邮箱、有效期和角色 | 已实现；默认 72 小时，可配置 1–720 小时 |
| AUTH-010 | P0 | 邀请和重置令牌只保存哈希 | 已实现；明文只在创建响应/邮件中出现 |
| AUTH-011 | P1 | 忘记密码不泄露账号是否存在 | 已实现；统一 accepted |
| AUTH-012 | P1 | 管理员可绑定/修正邮箱 | 已实现 |
| AUTH-013 | P1 | 无 SMTP 时管理员生成恢复链接 | 已实现；30 分钟一次性 |
| AUTH-014 | P1 | 管理员可停用成员并撤销会话 | 数据字段已有，管理接口待补齐 |
| AUTH-015 | P1 | 登录、注册、找回和刷新接口限流 | 规划；至少按 IP 与账号双维度 |
| AUTH-016 | P1 | 管理员操作形成审计记录 | 规划；操作者、对象、时间、结果，不记秘密 |
| AUTH-017 | P2 | 支持企业 OIDC/统一身份源 | 待决策；当前不是必需 |
| AUTH-018 | P1 | 浏览器令牌安全存储策略明确 | 当前为 sessionStorage；生产可评估 HttpOnly Secure Cookie |

### 4.2 DSH 工作区与会话数据

| 需求 ID | 优先级 | 需求 | 状态/验收要点 |
|---|---|---|---|
| WS-001 | P0 | 每用户独立 DSH Web 实例 | 本地已实现；生产需逐用户部署 |
| WS-002 | P0 | 每用户独立 DSH_HOME | 已实现；不得共享会话、凭据和插件目录 |
| WS-003 | P0 | 每用户独立 workspace | 已实现；实际文件操作在 DSH 内完成 |
| WS-004 | P0 | AOP 只返回当前用户自己的工作区入口 | 已实现并测试 |
| WS-005 | P0 | 管理员可绑定/清空用户 DSH Web URL | 已实现并校验 http/https |
| WS-006 | P0 | AOP 不复制 DSH 会话正文、文件和插件 | 已实现架构边界 |
| WS-007 | P0 | 使用真实 DSH 原生 UI | 已实现并联调；mock 不得冒充真实能力 |
| WS-008 | P1 | 生产 DSH 进程异常自动重启 | 规划；由 supervisor/systemd/Docker 负责 |
| WS-009 | P1 | DSH 实例健康、版本和资源状态可见 | 规划；当前主要是进程存活 |
| WS-010 | P1 | 启动令牌可轮换，重启后旧入口失效 | 依赖 DSH 重启与入口更新，流程待产品化 |
| WS-011 | P1 | 工作区支持按需启动和空闲停止 | 规划；降低多人常驻内存 |
| WS-012 | P1 | 删除/停用用户时定义数据处置策略 | 待决策；保留、归档或删除必须可审计 |
| WS-013 | P2 | 用户自定义模型 Base URL 和模型名 | 规划；当前个人方案主要是 Key 覆盖 |
| WS-014 | P2 | 项目级更细粒度共享空间 | 规划；当前 DSH 工作区是个人隔离 |

### 4.3 模型方案与凭据

| 需求 ID | 优先级 | 需求 | 状态/验收要点 |
|---|---|---|---|
| MODEL-001 | P0 | 管理员配置默认 API Key | 已实现；仅管理员可写 |
| MODEL-002 | P0 | 管理员配置默认 Base URL | 已实现；仅允许绝对 http/https URL |
| MODEL-003 | P0 | 默认 Key 加密存储 | 已实现；HKDF-SHA256 派生 Fernet 密钥 |
| MODEL-004 | P0 | 加密主密钥可独立配置 | 已实现；`HUB_CREDENTIAL_ENCRYPTION_KEY` |
| MODEL-005 | P0 | 用户设置个人 Key | 已实现；写入独立 DSH 凭据文件 |
| MODEL-006 | P0 | 个人 Key 不进入 AOP 业务数据库 | 已实现；但仍以 DSH 文件形式持久化 |
| MODEL-007 | P0 | 个人 Key 热加载 | 已联调；DSH 文件监听，无需重启 |
| MODEL-008 | P0 | 清除个人 Key 自动回退默认方案 | 已实现并测试 |
| MODEL-009 | P0 | 页面和 API 不回显 Key 明文 | 已实现；只返回 configured/source 等状态 |
| MODEL-010 | P1 | 默认方案变更后安全重启 DSH | 当前外部重启，自动化为规划 |
| MODEL-011 | P1 | 凭据文件原子写入且保留插件 records | 已实现；临时文件、fsync、replace、0600 |
| MODEL-012 | P1 | 凭据文件损坏时不静默覆盖 | 已实现；解析失败返回冲突 |
| MODEL-013 | P1 | 跨主机凭据更新通过受控代理 | 规划；不得假设远端目录本地可写 |
| MODEL-014 | P1 | 默认模型接口变更需兼容性探测 | 规划；保存前可做元数据/小请求检查 |
| MODEL-015 | P1 | 按用户/节点配置模型额度和预算 | 规划；需模型网关或供应商能力 |
| MODEL-016 | P2 | 多供应商、多模型路由 | 待决策；不能仅靠改 UI 完成 |
| MODEL-017 | P1 | 凭据轮换、撤销和泄露应急流程 | 规划；包含 Key、日志、备份和运行进程 |

### 4.4 设备、任务与自动化

| 需求 ID | 优先级 | 需求 | 状态/验收要点 |
|---|---|---|---|
| TASK-001 | P0 | 用户登记私有设备 | 已实现 |
| TASK-002 | P0 | 仅管理员登记共享设备 | 已实现并测试 |
| TASK-003 | P0 | 设备 Key 仅创建时返回一次 | 已实现；数据库保存 SHA-256 哈希 |
| TASK-004 | P0 | 设备可撤销 | 已实现；撤销后认证失败 |
| TASK-005 | P0 | 设备声明能力，任务类型必须匹配 | 已实现并测试 |
| TASK-006 | P0 | 私有设备仅所有者可派发 | 已实现 |
| TASK-007 | P0 | 共享设备可由成员派发，任务仍归属提交者 | 已实现并测试 |
| TASK-008 | P0 | 任务支持创建、列表、详情和取消 | 已实现；仅 queued 可取消 |
| TASK-009 | P0 | 任务创建支持 Idempotency-Key | 已实现；同人同键同内容返回原任务 |
| TASK-010 | P0 | 设备只能查看/更新自己的任务 | 已实现并测试 |
| TASK-011 | P0 | ACK 后进入 running | 已实现；重复 ACK 幂等 |
| TASK-012 | P0 | 终态不可被后续结果覆盖 | 已实现并测试 |
| TASK-013 | P0 | 成功结果可写回关联遗留会话 | 已实现并测试 |
| TASK-014 | P0 | 设备断线后可通过轮询补偿 | 已实现；最多返回 100 条 queued/running |
| TASK-015 | P1 | worker 回传结果进行有限重试 | 已实现；5 次指数退避 |
| TASK-016 | P1 | worker 重启处理孤儿 running 任务 | 已实现；标失败，不盲目重放 |
| TASK-017 | P1 | 任务执行超时和输出上限 | 已实现；默认 900 秒、stdout 16 MiB |
| TASK-018 | P1 | 任务进度和日志流式查看 | 规划；当前仅终态和最终文本 |
| TASK-019 | P1 | 运行中任务取消并传播到子进程 | 规划；当前只能取消 queued |
| TASK-020 | P1 | 任务租约、心跳和超时回收 | 规划；降低 worker 宕机造成的长久 running |
| TASK-021 | P1 | 任务 payload 按 kind 做严格 schema | 部分完成；worker 校验 prompt，AOP 目前通用 dict |
| TASK-022 | P2 | 定时、Webhook、依赖 DAG 和重试策略 | 规划；应幂等并有死信/人工复核 |
| TASK-023 | P1 | 高风险任务需要审批或二次确认 | 规划；当前 worker approval-policy=never |

### 4.5 DSH 执行与插件

| 需求 ID | 优先级 | 需求 | 状态/验收要点 |
|---|---|---|---|
| DSH-001 | P0 | 固定 DSH 与 Node 版本 | 已实现；DSH 0.2.2-rc.3，Node 24 基线 |
| DSH-002 | P0 | 通过进程外协议调用 DSH | 已实现；Web 进程和 headless 子进程 |
| DSH-003 | P0 | 不修改上游源码 | 已实现约束 |
| DSH-004 | P0 | worker 使用 workspace-write | 已实现默认配置 |
| DSH-005 | P0 | DSH 子进程环境变量白名单 | 已实现；不传 HUB_DEVICE_KEY 等 |
| DSH-006 | P0 | 不预装第三方插件 | 已实现基础镜像策略 |
| DSH-007 | P1 | 插件按 profile、版本和来源审核 | 流程已有文档，实际清单待建立 |
| DSH-008 | P1 | 插件安装与执行网络隔离可配置 | 部分依赖部署；需显式 egress 策略 |
| DSH-009 | P1 | 插件失败不得获得 AOP 数据库权限 | 架构保证；不得挂载 hub_data |
| DSH-010 | P1 | 插件升级前在测试实例验证 | 运维要求，需形成记录 |
| DSH-011 | P1 | 不将插件安装成功等同安全可信 | 必须写入上线检查 |
| DSH-012 | P2 | 组织内部插件索引和签名/锁定清单 | 规划 |

### 4.6 Web UI 与可用性

| 需求 ID | 优先级 | 需求 | 状态/验收要点 |
|---|---|---|---|
| UI-001 | P0 | 登录、邀请注册、找回和重置页面 | 已实现 |
| UI-002 | P0 | 成员默认进入 DSH 工作区 | 已实现 |
| UI-003 | P0 | 管理员可进入用户、默认模型和服务器页面 | 已实现 |
| UI-004 | P0 | 用户可查看模型来源并切换个人/默认 | 已实现 |
| UI-005 | P0 | 设备和任务基本管理界面 | 已实现 |
| UI-006 | P1 | 加载、空数据、错误和权限失败有可读提示 | 已实现基础能力，需持续补全 |
| UI-007 | P1 | 访问令牌过期自动刷新一次 | 已实现；并发刷新共用 Promise |
| UI-008 | P1 | 页面不通过 innerHTML 注入用户内容 | 当前主要使用 textContent/DOM 构造 |
| UI-009 | P1 | 响应式与键盘可用性 | 基础 CSS 已有，需正式无障碍验收 |
| UI-010 | P2 | 工作区内嵌单页体验 | 待决策；当前新标签更稳，iframe 会引入 CSP/Cookie 问题 |

### 4.7 运维、安全与合规需求

| 需求 ID | 优先级 | 需求 | 状态/验收要点 |
|---|---|---|---|
| OPS-001 | P0 | 数据库结构通过 Alembic 升级 | 已实现 |
| OPS-002 | P0 | 提供存活和就绪检查 | 已实现；`/healthz`、`/readyz` |
| OPS-003 | P0 | SQLite 在线备份 | 已实现 CLI |
| OPS-004 | P0 | 备份包含 DSH_HOME、workspace 和加密密钥 | 当前需外部实施，必须纳入上线 |
| OPS-005 | P0 | 服务仅监听回环或私网，由 HTTPS 反代发布 | 部署基线 |
| OPS-006 | P0 | 容器非 root、只读根、drop capabilities | Compose 已配置 |
| OPS-007 | P1 | 日志不记录秘密 | 应用基本遵守；DSH 启动日志可能含 token，需专门处理 |
| OPS-008 | P1 | 统一结构化日志和请求 ID | 规划 |
| OPS-009 | P1 | 磁盘、内存、任务积压和进程退出告警 | 规划 |
| OPS-010 | P1 | 升级前备份并记录应用/迁移/DSH 版本 | 运维要求 |
| OPS-011 | P1 | 定期恢复演练 | 运维要求；至少季度一次 |
| OPS-012 | P1 | 反向代理请求体、连接数和速率限制 | 必须配置 |
| OPS-013 | P1 | 数据保留与删除策略 | 待决策；当前没有自动清理 |
| OPS-014 | P2 | PostgreSQL/消息总线迁移 | 只有负载证据触发 |

---

## 5. 非功能需求与建议验收指标

以下指标是小团队单节点的设计目标，不是已经完成的性能测试报告。上线前应通过实测修订。

### 5.1 性能与容量

- AOP 普通元数据 API 在局域网内，P95 服务端处理时间建议低于 300 ms；不含外部 SMTP 和模型请求。
- 任务创建只写数据库并发送轻量通知，不得同步等待 DSH 执行。
- 单 worker 顺序执行任务，默认并发 1；服务器共享 worker 初期最多 1，验证后最多 2。
- AOP 保持单 Uvicorn worker；设备 WebSocket 连接表在进程内存中，多 worker 会造成通知分裂。
- DSH Web 的内存是主要容量变量，容量规划应按“活跃实例数”而非注册用户数。
- 模型响应时间、Token 吞吐和外部 API 成功率不计入 AOP 本地 API 性能指标。

### 5.2 可用性与恢复

- 单节点产品目标为“可恢复的自托管服务”，不承诺零停机。
- 建议初始 RPO 为 24 小时，重要团队可缩短到 1 小时；建议 RTO 为 4 小时以内。
- AOP 数据库、DSH 数据、加密密钥和部署配置必须作为同一恢复单元考虑。
- 断电后允许未完成任务标记失败，但不允许静默重复有副作用的任务。
- WebSocket 断开不能丢任务事实；轮询补偿是必需路径。

### 5.3 安全与隐私

- 所有远程用户流量使用 HTTPS；设备 Key、JWT、模型 Key、邀请和重置链接均按秘密处理。
- 用户内容、工具输出、模型上下文和 DSH 日志可能含敏感信息，日志级别与保留期必须受控。
- 默认不收集完整工具轨迹到 AOP；只保存任务元数据、结果和必要错误。
- 插件以代码权限运行，不能因“来自市场”而免除审核。
- 生产环境应限制 DSH 容器挂载、Linux capabilities、进程数、内存、CPU、临时目录和出站网络。

### 5.4 可维护性与兼容性

- DSH、Node、Python 依赖和数据库迁移版本必须可追踪。
- 上游 developer preview 升级视为潜在破坏性升级，需要测试环境验证。
- 公共集成面优先使用 AOP REST、设备协议、DSH CLI/Web 进程协议和凭据文件公开格式，不依赖 DSH 内部对象结构。
- API 错误应是结构化、可读且不包含堆栈或秘密的响应。

---

## 6. 总体架构与整合方式选择

### 6.1 推荐逻辑架构

```text
┌─────────────────────────────────────────────────────────────┐
│                         用户浏览器                           │
│        AOP 登录 / 模型设置 / 任务管理 / DSH 原生工作区       │
└───────────────────┬─────────────────────────┬───────────────┘
                    │ HTTPS                   │ HTTPS + DSH Cookie
                    ▼                         ▼
┌───────────────────────────┐     ┌───────────────────────────┐
│ AOP FastAPI 控制面         │     │ 每用户 DSH Web 实例        │
│ 账号、RBAC、邀请、找回     │     │ Alice / Bob / ...          │
│ 工作区入口、默认模型配置   │     │ 独立 DSH_HOME              │
│ 设备、任务、事件、统计     │     │ 独立 workspace             │
│ SQLite WAL + Alembic       │     │ 独立插件、会话与凭据       │
└─────────────┬─────────────┘     └───────────────────────────┘
              │ 设备任务 API：轮询/ACK/结果 + WebSocket 提示
              ▼
┌───────────────────────────┐     ┌───────────────────────────┐
│ 服务器共享 DSH worker      │     │ 个人终端 worker            │
│ headless + 审核插件        │     │ 本地 workspace/工具         │
│ 独立容器、Key、DSH_HOME    │     │ 仅出站连接，无入站端口       │
└─────────────┬─────────────┘     └───────────────────────────┘
              └──────────────┬──────────────┘
                             ▼
                    DeepSeek 或兼容模型接口
```

### 6.2 为什么选择“原生 DSH 进程整合”

**优点：** 能直接使用 DSH 已有对话、工作区、插件、模型设置和会话持久化；AOP 代码量与上游 UI 变更解耦；DSH 崩溃不直接拖垮 AOP；每用户进程天然形成资源与权限边界；未来可独立升级、重启和迁移。

**代价：** 需要管理多个 Node 进程和端口/域名；DSH 启动令牌需要安全交付；个人凭据写入依赖共享目录或代理；默认模型环境变量变更需要重启；统一监控比单进程复杂。

**综合判断：** 对当前小团队，进程管理成本低于自研 Agent UI 的成本，且安全边界更清楚，因此采用。

### 6.3 不采用的整合方式

1. **把 DSH 源码复制进 AOP 并修改认证。** 会形成长期 fork，上游 developer preview 的每次 UI、插件和认证变化都需要重新合并。
2. **读取 DSH Session 数据库同步到 AOP。** 会产生两个会话事实源，且内部格式可随版本变化。
3. **让 AOP 直接加载 DSH 插件。** Python 中枢没有 Cordis 插件树和 DSH 沙箱，且会把第三方代码权限带入数据库进程。
4. **所有用户共享一个 DSH Web。** DSH Web 当前按单用户启动令牌设计，共享会混合会话、Cookie、插件和文件权限。
5. **以 iframe 作为第一阶段必选项。** iframe 还涉及 CSP、SameSite Cookie、剪贴板、下载和 WebSocket；新标签打开已经能满足原生使用，嵌入可后评估。
6. **所有终端通过反向 SSH 或公网端口接入。** 出站设备轮询更适合 NAT、家庭宽带和临时在线终端。

### 6.4 数据事实源划分

| 数据 | 唯一事实源 | AOP 是否复制 |
|---|---|---|
| AOP 用户、角色、邀请、刷新令牌 | AOP SQLite | 自身保存 |
| 用户到 DSH 的入口映射 | AOP SQLite | 保存 URL，含当前启动 token |
| 默认模型 Key/Base URL | AOP SQLite/环境 | Key 密文保存 |
| 个人模型 Key | 用户 DSH_HOME 凭据文件 | AOP 只在写入请求中 transient 处理 |
| DSH 对话、事件、工具轨迹 | 用户 DSH_HOME | 不复制 |
| 工作区文件 | 用户 workspace | 不复制 |
| 插件、插件配置与授权 | 对应 DSH_HOME | 不复制到 AOP 插件库 |
| 设备、任务、结果、错误 | AOP SQLite | 自身保存 |
| 遗留 conversations/messages | AOP SQLite | 与 DSH 会话无关，必须明确标识 |
| DSH session_id 与任务关联 | AOP task.result | 仅保存引用，不解析内部 Session |

---

## 7. AOP 与真实 DSH Web 的详细整合

### 7.1 本地演示启动顺序

`simulation/run_demo.py` 的实际顺序为：

1. 检查 Python 依赖和 8765、3181、3182 端口。
2. 加载可选 `simulation/.env`，设置隔离数据库、JWT、凭据加密、DSH_HOME 根目录等变量。
3. 执行 Alembic `upgrade head`。
4. 创建/更新 admin、alice、bob 演示账号及演示设备、任务。
5. 创建独立 workspace、DSH_HOME、mock-state 和日志目录。
6. 默认启动真实 DSH Web；指定 `--mock` 时才启动轻量 mock。
7. 启动前从数据库解析管理员默认模型配置，并写入 DSH 进程环境。
8. 每个 DSH 实例以独立 HOME、DSH_HOME、workspace 和端口启动。
9. 后台线程读取 DSH stdout/stderr 合并流，写入日志，并用 `dsh web: <url>` 正则捕获带 token 的入口。
10. 将入口写入对应用户的 `dsh_web_url`。
11. 启动单个 Uvicorn 进程，等待 `/readyz`。
12. 正常 Ctrl+C 时终止 Hub 和 DSH 实例。

这属于演示编排器，不是完整生产 supervisor。生产环境还需要崩溃重启、启动顺序、令牌脱敏、实例健康、日志轮转和资源限额。

### 7.2 DSH Web 启动参数

本地实际形态：

```bash
node <dsh/lib/bin.js> web \
  --no-open \
  --host 127.0.0.1 \
  --port 3181 \
  --public-url http://localhost:3181/ \
  --trusted-host localhost
```

生产容器入口根据 `DSH_PUBLIC_URL` 和 `DSH_PUBLIC_HOST` 生成类似：

```bash
dsh web --no-open \
  --host <container-ip> --port 3080 \
  --public-url https://alice.example.com/ \
  --trusted-host alice.example.com
```

`--public-url` 是浏览器可见地址的公告，`--trusted-host` 才控制 Host/Origin 栅栏；两者不能互相替代。反向代理必须保留浏览器 Host，支持 WebSocket Upgrade，并在外部 TLS 与 DSH HTTP 之间正确传递请求。

### 7.3 每用户资源映射

```text
用户 username=alice
  ├─ AOP users.dsh_web_url
  ├─ DSH_HOME=/dsh-homes/alice
  │    ├─ .credentials.yaml
  │    ├─ DSH 会话与配置
  │    └─ 插件与授权 records
  ├─ workspace=/workspaces/alice
  ├─ public host=alice.example.com
  └─ private listener=127.0.0.1:3181 或独立容器网络
```

用户名在 AOP 中受 `[a-zA-Z0-9_.-]{3,64}` 限制，凭据服务仍会 resolve 后检查父目录，防止路径逃逸。生产不应把用户名直接拼到 shell 命令，应通过参数数组或编排器配置。

### 7.4 DSH 启动令牌与当前 SSO 边界

当前正常路径是：用户登录 AOP，读取自己的 `dsh_web_url`，浏览器新标签打开带 token 的 URL；DSH 验证 token，设置 `HttpOnly; SameSite=Strict` 的实例 Cookie，并重定向到无 token 的根路径。用户不需要 DSH 账号。

但当前仍有四个生产缺口：

1. token 作为 `dsh_web_url` 的一部分明文存于 AOP SQLite；数据库备份因此属于敏感备份。
2. 本地 DSH 启动日志会打印完整 URL，日志文件也可能含 token。
3. token 会短时间进入浏览器导航流程，可能留在历史、崩溃报告或代理日志中。
4. DSH 重启会生成新 token，必须同步更新 AOP 用户入口，否则旧链接失效。

本地演示统一使用 `localhost` 的 8765、3181、3182 端口，保证从 AOP 新标签打开时与 DSH 同站，满足 SameSite=Strict Cookie。DSH Cookie 名包含实例 authority，因此同机不同端口可使用不同 Cookie 名；但 Cookie 按主机而非端口发送，生产仍应使用独立子域，减少一个实例看到其他实例 Cookie 的机会。

### 7.5 生产级一次性票据方案（规划）

推荐新增 AOP `POST /api/v1/workspace/launch`：验证当前用户后生成 30–60 秒、一次性、绑定用户和工作区的 ticket；浏览器被引导到该用户专属 DSH 子域的 `/aop-launch?ticket=...`；受控 launch 服务向 AOP 校验 ticket，再在服务器侧消费 DSH 启动 token，捕获 DSH `Set-Cookie`，通过该 DSH 子域响应把 Cookie 写给浏览器，最后 303 到 `/`。

该方案的目标不是绕开 DSH 认证，而是把 DSH 启动 token 作为服务间秘密，浏览器只接触短期 ticket 和最终 DSH 会话 Cookie。实现时必须防重放、固定用户和主机、限制 ticket 使用次数、记录脱敏审计，并确保 launch 服务只能访问指定 DSH 实例。未完成前，不应宣称“生产级无感 SSO 已完成”。

---

## 8. 模型默认方案、个人方案与凭据整合

### 8.1 业务优先级

当前 AOP 的有效来源为：

```text
个人 DSH 凭据文件中的 DEEPSEEK_API_KEY
  > 管理员数据库默认 Key
  > 进程环境 DEEPSEEK_API_KEY
  > 未配置
```

Base URL 的管理员数据库值优先于 `DEEPSEEK_BASE_URL`，再回落到服务默认 `https://api.deepseek.com`。个人方案当前覆盖 Key，不自动覆盖 Base URL；因此个人 Key 必须能用于当前生效接口。如果用户需要完全不同的供应商或网关，应增加个人模型配置，而不能只替换 Key 后假设路由也会变化。

### 8.2 管理员默认方案的数据与加密

`model_defaults` 是单行配置表，逻辑主键为 `default`。字段包括 `api_key_encrypted`、`base_url`、`updated_by` 和 `updated_at`。保存 Key 时，服务从独立 `HUB_CREDENTIAL_ENCRYPTION_KEY` 取秘密；未配置时才回落 JWT secret。通过 HKDF-SHA256、固定 salt 和 info 派生 32 字节密钥，再进行 URL-safe Base64，构造 Fernet。数据库只保存 Fernet 密文。

这意味着：

- 数据库泄露并不直接暴露默认 Key，但数据库与主密钥一起泄露会暴露。
- 主密钥必须稳定备份；丢失后无法靠重置管理员密码恢复 Key，只能重新录入。
- 主密钥轮换需要先解密旧值再用新密钥加密，不能直接替换环境变量。
- Key 在 DSH 启动时会解密进入进程环境；插件和工具进程能否读取取决于 DSH 环境策略，加密落盘不等于运行时不可见。
- API 只返回 `key_configured`、`source`、`base_url` 和更新时间，不返回明文或完整密文。

### 8.3 默认方案生效机制

本地演示在启动 DSH 前读取 `effective()`，把默认 Key 和接口写入 `DEEPSEEK_API_KEY`、`DEEPSEEK_BASE_URL`，再创建每个用户的 DSH 子进程。个人 DSH 凭据文件的优先级更高，所以同一默认环境可服务所有用户，同时允许个人覆盖。

环境变量在 DSH 启动时形成快照，因此管理员在 AOP 页面修改默认 Key/Base URL 后，已运行实例不会自动更新。当前需要重启对应 DSH 实例。生产 supervisor 应将“配置版本”与“实例运行版本”关联，支持分批重启、失败回滚和用户通知；个人 Key 更新不需要参与这次重启。

### 8.4 个人 Key 文件整合

AOP 接收用户 Key 后定位 `<HUB_DSH_HOME_ROOT>/<username>/.credentials.yaml`，读取 YAML，保留 `version`、`refs` 和 `records`，只增加、替换或删除 `refs.DEEPSEEK_API_KEY`。写入过程为：创建 DSH_HOME、尝试设置 0700；在同目录创建临时文件；写入 UTF-8 YAML；flush 和 fsync；临时文件设置 0600；通过 `os.replace` 原子替换；最终文件再尝试 0600。

DSH 会监听该文件并热加载，已用测试 Key 验证配置界面不再要求“添加 API Key/登录 DeepSeek”。AOP 不返回 Key，也不把个人 Key 存入 `users` 或其他业务表。

注意事项：

- 文件是 DSH 管理的敏感数据，不等于“系统没有保存 Key”。
- YAML safe_load/safe_dump 会保留数据字段，但不保证保留注释和原始排版。
- 当前没有跨进程 writer lock；AOP 与 DSH 同时写同一文件存在极小概率竞争，后续可采用锁文件或官方凭据 API。
- Windows 的 chmod 语义与 POSIX 不同，应结合目录 ACL。
- DSH 的工具以相同系统用户运行时，文件权限不是防御恶意插件的硬边界。
- 跨主机部署需要受控工作区代理，不应把 NFS/共享根目录无认证暴露给所有节点。

### 8.5 模型费用和配额

当前“管理员默认方案”是共享凭据，不是按用户计费系统。若所有成员共用默认 Key，AOP 无法仅凭 DSH Web 使用情况精确拆分 Token 和费用。需要配额时应引入模型网关：AOP 为每用户或每节点分配虚拟 Key，DSH 指向网关，网关执行认证、限流、预算、审计和上游路由。个人自带 Key 可继续作为独立通道，但其用量不一定能被平台完整观测。

---

## 9. 任务系统、设备接入与终端连接

### 9.1 任务状态机

```text
queued ──ACK──> running ──result──> succeeded
   │                └────result────> failed
   ├──────────────result───────────> succeeded/failed
   └──────────────cancel────────────> canceled
```

终态结果不能覆盖。创建任务时若同一用户使用相同 `Idempotency-Key`，且 device、conversation、kind 和 payload 完全一致，则返回已有任务；内容不同则 409。数据库唯一约束为 `(owner_id, idempotency_key)`。这能避免重复创建记录，但不能保证外部副作用天然幂等，例如已发邮件、已写文件或已调用支付接口。

### 9.2 设备认证和授权

设备注册时生成 `dsh_device_` 前缀高熵 Key，响应只显示一次，数据库只保存 SHA-256 哈希。设备通过 `X-Device-Key` 认证，不能使用用户 Bearer JWT 代替。设备撤销后，轮询、ACK、结果和 WebSocket 均应失败。

私有设备只有所有者可派发；共享设备只有管理员能登记，但所有启用成员可使用。每个任务保存实际 `owner_id`，不能因为共享 worker 执行就把任务归属改成管理员。设备只能 ACK/完成分配给自己的任务，不能通过更换路径中的 task_id 操作其他设备任务。

### 9.3 WebSocket 与轮询的关系

设备 WebSocket 使用 `X-Device-Key` 认证，连接后收到 `sync.required`，可发送 `{"type":"ping"}` 获得 `pong` 并更新 `last_seen_at`。创建任务时，AOP 尝试通过内存连接表发送 `task.created`。这只是低延迟提示：连接表不持久，进程重启即丢失；同一设备的新连接会替换旧连接。

真正可靠的同步是 `GET /api/v1/devices/{id}/tasks`，返回该设备最多 100 条 queued/running 任务。当前 Node worker 使用轮询，不依赖 WebSocket。未来若增加多实例 AOP，需要把提示通道移到共享总线，但 SQLite 任务事实源在迁移前仍必须保留一致语义。

### 9.4 Node worker 的执行细节

worker 启动时要求 `HUB_BASE_URL`、`HUB_DEVICE_ID`、`HUB_DEVICE_KEY`、`DSH_HOME`。默认能力为 `dsh.run`，默认 profile 为 `headless`，权限为 `workspace-write`，任务超时 900 秒，轮询间隔 3 秒。启动后先把数据库中仍为本设备 running 的孤儿任务标记失败，错误说明“Worker restarted before a result was recorded; execution state is unknown”。

每个 queued 任务的处理顺序为：

1. 先 ACK。
2. 检查任务 kind 是否在本地 capabilities。
3. 校验 `payload.prompt` 必须是 1–100000 字符字符串。
4. 创建受限环境并启动 DSH。
5. 等待最终事件或错误。
6. finish reason 必须为 `completed`，否则任务失败。
7. 回传 result，包含 worker、profile、dsh_session_id、finish_reason，成功时可带 message。
8. 结果提交失败时最多尝试 5 次，间隔按 1、2、4、8 秒增长。

实际 DSH 参数为：

```bash
dsh --profile headless --json \
  --permission-mode workspace-write \
  --approval-policy never -
```

Prompt 通过 stdin 写入，cwd 为 worker workspace。stdout 按行解析 NDJSON，只关心 `session`、`final` 和 `error`；非 JSON 行忽略。stderr 当前只消费、不持久化。stdout 总上限 16 MiB，超限杀死子进程；超时先 SIGTERM，5 秒后 SIGKILL。只有 final.text、sessionId 和 reason.kind 回传，不保存完整工具流。

### 9.5 DSH 子进程环境白名单

worker 总是设置 HOME、DSH_HOME、XDG_CACHE_HOME、TMPDIR 和 PATH；只允许继承 PATH、语言/时区/终端变量、DEEPSEEK_API_KEY、DEEPSEEK_BASE_URL、DSH_MODEL、DSH_SYSTEM_PROMPT、代理和 CA 相关变量，以及管理员显式加入 `WORKER_ENV_ALLOWLIST` 的名称。HUB_DEVICE_KEY、HUB_DEVICE_ID、HUB_JWT_SECRET 不会自动传入。

白名单只减少意外泄露，不是对恶意插件的安全沙箱。插件仍能读取允许传入的模型 Key 和插件凭据；同一 UID 的进程还可能检查进程信息。高价值 Key 应通过独立节点、独立 UID、网关短期凭据或更强沙箱隔离。

### 9.6 个人终端的连接方式

个人终端推荐复用 worker 模型：在 AOP 登记私有设备，保存设备 ID 和 Key，准备独立 DSH_HOME/workspace，运行 worker 并使其出站访问 AOP HTTPS。无需公网 IP、端口映射或开放数据库。当前 worker 可以顺序执行 `dsh.run`，但还没有正式的 Windows 安装器、系统服务包装、自动更新、交互审批和 ACP 对话界面。

如果用户只是要在终端自由聊天，应直接运行本地 `dsh` CLI，这条会话不自动进入 AOP，也不应与 DSH Web 共享运行中的 DSH_HOME。若目标是“登录 AOP 后在终端对话并共享 Web 会话”，需要单独设计 ACP/SDK 网关和会话归属，不属于当前 worker 已完成能力。

---

## 10. 插件整合与供应链要求

### 10.1 插件运行位置

| 位置 | 是否可使用 DSH 原生插件 | 原因和限制 |
|---|---|---|
| 用户 DSH Web | 可以，web profile | UI、工具和工作区能力按 DSH 原生方式运行 |
| 服务器 headless worker | 可以，但仅限兼容 headless 的插件 | 纯 UI 插件没有可见界面 |
| 个人终端 DSH | 可以，按本地 profile | 可访问本地工具，也带来本地权限风险 |
| AOP `/reply` | 不可以 | 该接口直接调用 DeepSeek，不包含 Cordis/DSH 工具树 |
| FastAPI 进程 | 不应加载 | 会把第三方代码和数据库权限放到同一进程 |

DSH 当前不是由 AOP 提供一个固定“官方商店”。应复用 DSH 原生的 HTTP(S) 索引、npm/Git 安装能力。AOP 不代理插件索引、下载或执行，DSH 实例需要相应的出站 HTTPS 网络。若组织需要白名单，应在网络层和内部索引层实施，而不是只在 Web 页面隐藏安装按钮。

### 10.2 插件准入清单

每个拟上线插件至少记录：名称、版本、来源 URL、commit/digest、适用 DSH 版本、profile、安装脚本、所需凭据、文件访问范围、网络目的地、维护者、审核人、审核日期和回滚方法。首次验证使用一次性 workspace 和专用低权限 Key，依次检查安装、加载、最小任务、异常输入、断网、升级和卸载。

以下情况默认拒绝进入服务器共享 worker：来源和版本不固定；要求 Docker socket、宿主机根目录或 AOP hub_data；要求管理员个人 Key；安装阶段访问不明域名；没有明确维护者；要求关闭全部沙箱；只验证过安装成功而未验证运行行为；会把完整工作区或会话上传到未批准第三方。

### 10.3 资源与权限

服务器 worker Compose 已提供 1.5 CPU、2 GiB 内存、512 进程数、512 MiB tmpfs、只读根和 drop ALL capabilities 的示例基线。实际插件若需要额外能力，应逐项说明，不得直接改 `--privileged`。不得挂载 AOP 数据库卷，不得共享服务器 worker 与用户 DSH_HOME，不得默认把模型 Key 暴露在插件安装命令环境中。

---

## 11. 遗留会话接口与 DSH 会话的关系

AOP 仍保留 `conversations`、`messages`、`reply` 和 `summarize` API，但它们不再作为 Web 主导航中的聊天产品。该数据模型支持私有或全组共享会话、标题、摘要、消息和事件；`reply` 使用 `HUB_DEEPSEEK_API_KEY`，从摘要和最近 20 条消息构造上下文，直接请求 `/chat/completions`；`summarize` 最多读取最近 200 条消息。

它与 DSH 的差异必须明确：

- 不使用个人或管理员 DSH 默认模型配置，除非另行改造。
- 不加载 DSH 插件，不执行 DSH 工具，不读取 DSH Session。
- 设备任务成功时可以把最终 message 写回关联会话，这只是结果归档，不是双向会话同步。
- DSH 原生工作区中的新会话不会自动出现在 AOP conversations。
- 长期保留该 API 的理由是兼容和任务结果归档；如果不再需要，应先冻结、导出和迁移，再删除，避免形成第二套隐蔽聊天入口。

---

## 12. Web 前端与交互技术细节

前端由 `server/web/index.html`、`style.css`、`app.js` 组成，FastAPI StaticFiles 挂载在 `/web`。没有 React/Vue 构建链，部署简单。页面使用 DOM API 和 `textContent` 构造主要内容，减少 XSS 风险。安全响应头包含 `X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: no-referrer`；Web 页面 CSP 限制脚本、样式、连接和 frame ancestors。

当前导航包括：DSH 工作区、模型设置、概览、自动化任务、执行节点；管理员另有用户管理、默认模型、服务器。登录、邀请注册、忘记密码和重置密码是独立认证面板。普通成员登录后默认进入工作区，管理员默认进入概览。

访问令牌和刷新令牌保存在 `sessionStorage`，不是 localStorage，也不在 URL 中传递。API 封装自动添加 Bearer；收到 401 且有刷新令牌时，通过一个共享 `refreshPromise` 刷新并重试原请求一次。刷新失败会清空会话并回到登录页。sessionStorage 仍可能被同源 XSS 读取，因此 CSP、依赖可信和输出编码仍然重要；未来改 HttpOnly Cookie 时需同时设计 CSRF 和 SameSite 策略。

当前错误处理以 HTTP detail、Pydantic 校验信息和 toast 为主；没有统一的 5xx 自动三次重试。对于 GET 可安全增加有限重试，对于任务创建、凭据更新和登录不能盲目重试。任务创建已有 Idempotency-Key，可在保持同键的前提下安全重试。

---

## 13. API 清单与协议约定

### 13.1 公开与健康检查

| 方法与路径 | 认证 | 用途 |
|---|---|---|
| `GET /` | 无 | 307 到 `/web/` |
| `GET /healthz` | 无 | 进程存活 |
| `GET /readyz` | 无 | 实际执行 SQLite `SELECT 1` |
| `GET /web/` | 无 | 静态控制台 |
| `GET /docs`、`/openapi.json` | 无 | FastAPI 文档；公网可按需限制 |

### 13.2 认证与用户

| 方法与路径 | 认证 | 说明 |
|---|---|---|
| `POST /api/v1/auth/login` | 无 | 签发访问/刷新令牌 |
| `POST /api/v1/auth/register` | 邀请 token | 一次性邀请注册并自动登录 |
| `POST /api/v1/auth/refresh` | refresh token | 旋转刷新令牌 |
| `POST /api/v1/auth/logout` | 用户 JWT | 撤销当前刷新令牌 |
| `POST /api/v1/auth/password/forgot` | 无 | 统一 accepted；SMTP 可用时发邮件 |
| `POST /api/v1/auth/password/reset` | reset token | 单次重置并撤销全部旧会话 |
| `GET /api/v1/auth/me` | 用户 JWT | 当前用户资料 |
| `GET /api/v1/users` | 用户 JWT | 启用成员列表 |
| `POST /api/v1/users` | 管理员 | 直接创建成员 |

### 13.3 管理员、工作区与模型

| 方法与路径 | 认证 | 说明 |
|---|---|---|
| `GET /api/v1/admin/stats` | 管理员 | 用户、设备、任务、数据库大小和磁盘余量 |
| `GET /api/v1/admin/users` | 管理员 | 用户、邮箱和 DSH 入口 |
| `PATCH /api/v1/admin/users/{id}/email` | 管理员 | 绑定/修正邮箱并标记验证 |
| `POST /api/v1/admin/users/{id}/password-reset` | 管理员 | 生成一次性恢复链接 |
| `PATCH /api/v1/admin/users/{id}/dsh-web` | 管理员 | 绑定或清空工作区 URL |
| `POST/GET /api/v1/admin/invites` | 管理员 | 创建和查看邀请 |
| `GET /api/v1/admin/model-default` | 管理员 | 默认 Key 是否配置、来源和 Base URL |
| `PUT /api/v1/admin/model-default` | 管理员 | 保存 Key/Base URL 或清除 Key |
| `GET /api/v1/workspace` | 用户 JWT | 只返回自己的工作区入口 |
| `GET /api/v1/workspace/model-credential` | 用户 JWT | personal/platform/none 状态和默认接口 |
| `PUT /api/v1/workspace/model-credential` | 用户 JWT | 保存个人 Key 到 DSH_HOME |
| `DELETE /api/v1/workspace/model-credential` | 用户 JWT | 删除个人 Key 并回退 |

### 13.4 设备、任务和事件

| 方法与路径 | 认证 | 说明 |
|---|---|---|
| `POST /api/v1/devices` | 用户 JWT | 创建设备；shared 仅管理员 |
| `POST /api/v1/devices/pairing-code` | 活动用户 JWT | 创建 10 分钟一次性终端绑定码 |
| `POST /api/v1/devices/pair` | 绑定码 | 终端插件配对并获取一次性设备 Key |
| `POST /api/v1/devices/token` | 设备 Key | 换取 15 分钟设备访问令牌，scope=dsh.run |
| `POST /api/v1/devices/rotate-key` | 当前设备凭据 | 轮换设备 Key，旧 Key 和旧令牌立即失效 |
| `GET/POST /api/v1/roles` | 活动用户 JWT | 列出/创建本人角色 |
| `PATCH/DELETE /api/v1/roles/{id}` | 活动用户 JWT | 修改/删除本人角色 |
| `GET /api/v1/roles/{id}/activation-preview` | 活动用户 JWT | 返回权限摘要、警告和 policy_hash |
| `POST /api/v1/roles/{id}/activate` | 活动用户 JWT | 需要 confirm=true 且 policy_hash 匹配；单活激活 |
| `POST /api/v1/roles/{id}/terminal-token` | 活动用户 JWT | 为已激活角色和授权设备签发 15 分钟 Role JWT |
| `POST /api/v1/roles/import` | 活动用户 JWT | 导入 Character Card V2 JSON 或 V1 平铺卡 |
| `POST /api/v1/roles/import-png` | 活动用户 JWT | 从 PNG tEXt/iTXt/zTXt chara 卡导入角色 |
| `POST /api/v1/roles/{id}/avatar` | 活动用户 JWT | 上传角色 PNG 头像，最大 4 MiB |
| `GET /api/v1/roles/{id}/avatar` | 活动用户 JWT | 读取本人角色头像 |
| `GET /api/v1/roles/{id}/export-png` | 活动用户 JWT | 导出内嵌 chara 卡和策略的 PNG |
| `GET /api/v1/roles/{id}/export` | 活动用户 JWT | 导出 V2 JSON；不执行卡内脚本 |
| `POST /api/v1/role/tasks` | Role JWT | 角色只能向绑定设备提交 dsh.run |
| `GET /api/v1/role/tasks` | Role JWT | 列出本角色、本设备的任务，最多 100 条 |
| `GET /api/v1/role/tasks/{id}` | Role JWT | 查询本角色任务结果；不能管理角色/设备 |
| `GET /api/v1/role/devices` | Role JWT | 列出用户已授权且支持 dsh.run 的私有设备，不含 Key |
| `POST /api/v1/role/token` | Device JWT/Key | 设备为当前活动角色换取 15 分钟 Role JWT |
| `POST /api/v1/projects` | 用户 JWT | 创建逻辑项目 |
| `GET /api/v1/projects` | 用户 JWT | 列出本人项目 |
| `GET /api/v1/projects/{id}/roles` | 用户 JWT | 项目绑定的角色 |
| `POST /api/v1/projects/{id}/roles` | 用户 JWT | 绑定角色到项目，设置 read/write/operator |
| `POST /api/v1/projects/{id}/sessions` | 用户 JWT | 登记角色项目的 DSH Session |
| `GET /api/v1/role/projects` | Role JWT | 角色可见项目 |
| `POST /api/v1/role/sessions` | Role JWT | 角色登记自己的 DSH Session |
| `GET /api/v1/role/role-runtime` | Device JWT/Key | 已授权设备读取当前用户活动角色卡和策略，供 DSH Role Runtime 创建受限 Agent |
| `GET /api/v1/devices` | 用户 JWT | 自己的设备加共享设备 |
| `POST /api/v1/devices/{id}/revoke` | 所有者/管理员 | 撤销设备 |
| `POST /api/v1/tasks` | 用户 JWT | 创建任务，支持 Idempotency-Key |
| `GET /api/v1/tasks` | 用户 JWT | 自己最近最多 200 条任务 |
| `GET /api/v1/tasks/{id}` | 用户 JWT | 自己的任务详情 |
| `POST /api/v1/tasks/{id}/cancel` | 用户 JWT | 取消 queued |
| `GET /api/v1/devices/{id}/tasks` | 设备 Key | 最多 100 条 queued/running |
| `POST /api/v1/device/tasks/{id}/ack` | 设备 Key | 标记 running |
| `POST /api/v1/device/tasks/{id}/result` | 设备 Key | succeeded/failed、result、error、message |
| `WS /api/v1/ws/devices/{id}` | 设备 Key Header | 任务提示和 ping/pong |
| `GET /api/v1/events?after=N` | 用户 JWT | 递增事件补偿，最多 500 条 |

### 13.5 遗留会话 API

包括 `POST/GET/PATCH /api/v1/conversations`、`GET/POST /conversations/{id}/messages`、`POST /reply`、`POST /summarize`。使用时应标注为 AOP 遗留会话，不得将其数量或内容解释为 DSH 会话统计。

### 13.6 通用错误与重试约定

- 400：邀请、重置令牌或请求语义无效。
- 401：缺少/过期 JWT、版本失效、设备 Key 无效或撤销。
- 403：角色不足、设备不匹配或共享节点权限不足。
- 404：资源不存在或无权访问；部分接口用 404 避免泄露资源存在性。
- 409：状态冲突、重复邀请/密钥、终态覆盖、凭据文件问题。
- 422：Pydantic 校验、能力不匹配、失败任务携带 message 等。
- 413：声明的 Content-Length 超过 `HUB_MAX_BODY_BYTES`。
- 502/503：遗留模型适配器上游失败或未配置。

应用请求体限制主要依据 Content-Length，不能替代反向代理对 chunked/body 的实际限制。CORS 默认同源；一旦开放跨域，当前 allow_methods 还需包含实际使用的 PUT、DELETE，不能只配置 Origin 后假设所有接口可用。

---

## 14. 数据模型、迁移与保留策略

### 14.1 主要表

| 表 | 关键字段 | 用途和敏感级别 |
|---|---|---|
| `users` | id、username、email、password_hash、role、token_version、dsh_web_url | 账号与入口；高敏感 |
| `registration_invites` | email、role、token_hash、expires_at、used_at | 邀请；哈希令牌 |
| `password_reset_tokens` | user_id、token_hash、expires_at、used_at | 重置；哈希令牌 |
| `refresh_tokens` | user_id、token_hash、expires_at、revoked_at | 会话撤销；高敏感 |
| `devices` | owner_id、capabilities、shared、key_hash、last_seen_at、revoked_at | 执行节点；设备 Key 哈希 |
| `tasks` | owner_id、device_id、conversation_id、kind、payload、status、result、error | 任务事实；可能含用户内容 |
| `conversations` | owner_id、title、summary、shared | 遗留会话元数据 |
| `messages` | conversation_id、author_id、role、content、metadata | 遗留消息正文；敏感 |
| `model_defaults` | api_key_encrypted、base_url、updated_by、updated_at | 默认模型；高敏感密文 |
| `events` | user_id、type、data、递增 id | 用户同步事件 |

用户、设备和任务使用 UUID 字符串；事件使用自增整数，便于 `after` 补偿。消息按会话和时间建索引，任务按设备与状态建索引，幂等键有唯一约束。SQLite 连接启用 foreign_keys、WAL 和 5000 ms busy_timeout。

### 14.2 当前迁移链

```text
55c6ce935305  初始结构
  → 7a1b2c3d4e5f  共享服务器 worker
  → 9c2d3e4f5a6b  每用户 DSH Web 入口
  → a1b2c3d4e5f6  邀请注册与密码恢复
  → b2c3d4e5f6a7  默认模型配置
  → c3d4e5f6a7b8  唯一管理员约束
  → d4e5f6a7b8c9  账号与数据生命周期
  → e5f6a7b8c9d0  终端一次性绑定码
  → f6a7b8c9d0e1  设备凭据版本
  → a7b8c9d0e1f2  角色与角色任务
  → b8c9d0e1f2a3  角色工具策略
  → c9d0e1f2a3b4  角色头像
```

升级必须先备份，记录应用版本和 Alembic head。回滚不能只换旧镜像：若新版已修改数据库，需要同时恢复与旧应用匹配的备份。

### 14.3 数据保留待决策项

当前没有自动清理。上线前需确定：已完成任务保留多久；错误内容和 message 是否含敏感数据；事件表是否定期归档；撤销设备记录是否保留；删除用户时 DSH_HOME/workspace 如何处理；DSH 会话和插件授权是否由用户自行导出；备份保留多少代；日志中的 token 和用户内容多久删除。删除策略必须同时覆盖主存储和备份，不可只删在线数据库。

---

## 15. 配置项与环境依赖

### 15.1 AOP 主要配置

| 环境变量 | 默认/要求 | 说明 |
|---|---|---|
| `HUB_JWT_SECRET` | 必填，至少 32 字符 | HS256 JWT 签名 |
| `HUB_CREDENTIAL_ENCRYPTION_KEY` | 可选但生产强烈建议，至少 32 字符 | 默认模型 Key 加密；未设时回落 JWT secret |
| `HUB_DATABASE_URL` | `sqlite:///./data/hub.db` | 当前备份 CLI 主要支持文件 SQLite |
| `HUB_ACCESS_TOKEN_MINUTES` | 30 | 访问令牌时长 |
| `HUB_REFRESH_TOKEN_DAYS` | 30 | 刷新令牌时长 |
| `HUB_DEEPSEEK_API_KEY` | 空 | 仅遗留 `/reply`，不要与 DSH 默认来源混淆 |
| `HUB_DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | 遗留模型适配器接口及默认回落 |
| `HUB_DEEPSEEK_MODEL` | `deepseek-chat` | 遗留 `/reply` 模型 |
| `HUB_ALLOWED_ORIGINS` | 空 | 逗号分隔显式 Origin；默认同源 |
| `HUB_MAX_BODY_BYTES` | 1048576 | 声明请求体上限 |
| `HUB_PUBLIC_BASE_URL` | 空 | 邮件链接应设置为浏览器 HTTPS 根 |
| `HUB_DSH_HOME_ROOT` | 空 | 个人凭据写入根目录；生产需共享卷/代理 |
| `HUB_SMTP_*` | 空/587 等 | 邀请和找回邮件；同步发送，15 秒超时 |

`DEEPSEEK_API_KEY` 和 `DEEPSEEK_BASE_URL` 不带 HUB 前缀，供真实 DSH 进程使用；`HUB_DEEPSEEK_API_KEY` 只供 FastAPI 遗留适配器。两者必须在部署文档和秘密管理中分开命名和授权。

### 15.2 worker 配置

| 变量 | 默认 | 说明 |
|---|---|---|
| `HUB_BASE_URL` | 容器示例 `http://hub:8000` | 终端远程应为 HTTPS |
| `HUB_DEVICE_ID` | 必填 | 设备 UUID |
| `HUB_DEVICE_KEY` | 必填 | 一次性设备 Key |
| `WORKER_CAPABILITIES` | `dsh.run` | 逗号分隔能力 |
| `DSH_BIN` | `dsh` | DSH 可执行文件 |
| `DSH_HOME` | 必填 | 独立 DSH 主目录 |
| `WORKSPACE` | 容器 `/workspace` | 子进程 cwd |
| `DSH_PROFILE` | `headless` | 当前推荐 |
| `DSH_PERMISSION_MODE` | `workspace-write` | 权限模式 |
| `DSH_TIMEOUT_SECONDS` | 900，最小 30 | 单任务超时 |
| `WORKER_POLL_SECONDS` | 3，最小 1 | 轮询间隔 |
| `WORKER_ENV_ALLOWLIST` | 空 | 额外允许传给 DSH 的变量名 |

### 15.3 软件版本

- AOP：Python 3.12+；当前 Docker 使用 Python 3.13 slim。
- DSH：0.2.2-rc.3，developer preview。
- DSH Node：要求至少 24.9；本地便携基线 24.22.3，容器为 node:24-bookworm-slim。
- worker 包管理基线包含 pnpm 11.28.5。
- 主要 Python 依赖：FastAPI、Uvicorn、SQLAlchemy、Alembic、Pydantic Settings、httpx、PyJWT、pwdlib Argon2、cryptography、PyYAML。

---

## 16. 使用方式：从本地启动到日常操作

### 16.1 本地环境准备

在项目根目录执行，不要在 `C:\Users\<name>` 下直接输入相对路径。Windows PowerShell 推荐：

```powershell
cd <仓库根目录>
.\server\.venv\Scripts\python.exe .\simulation\setup_dsh_runtime.py
```

安装脚本把便携 Node 和 DSH 放在 `.runtime/`，不修改系统 Node，不需要 VM。真实 DSH 包及依赖体积较大，应预留磁盘并保证 npm/Git 网络可用。真实 `.env` 不得提交；`.runtime/` 和 `simulation/data/` 已被忽略。

### 16.2 启动真实演示

```powershell
cd <仓库根目录>
.\server\.venv\Scripts\python.exe .\simulation\run_demo.py
```

默认入口：AOP `http://localhost:8765/web/`；Alice DSH `http://localhost:3181/`；Bob DSH `http://localhost:3182/`。演示账号为 admin、alice、bob，密码均为 `demo-password-123`，只能用于本机演示。

如果只想验证控制面：

```powershell
.\server\.venv\Scripts\python.exe .\simulation\run_demo.py --mock
```

`--reset` 只重建演示数据库，不清空 DSH_HOME/workspace。彻底重置需先正常停止所有进程，再按明确路径处理 `simulation/data/`；不要在服务运行时删除数据库或凭据文件。

### 16.3 管理员首次配置

1. 登录 admin，进入“默认模型”。
2. 输入默认 API Key 和 Base URL；Key 留空表示保留原值。
3. 保存后确认来源是 AOP 配置，而非误以为仍使用环境变量。
4. 若 DSH 已运行，按维护窗口重启相关实例；个人 Key 用户不受默认环境变化影响。
5. 在“用户管理”创建邀请或直接创建成员，补绑邮箱。
6. 为每用户启动独立 DSH Web，并把对应启动 URL 绑定到正确用户。
7. 如需共享执行节点，登记 `shared=true`、能力为 `dsh.run` 的设备，安全保存一次性设备 Key。
8. 在“服务器”检查数据库大小、磁盘余量和任务积压。

### 16.4 普通成员日常使用

- 只想使用平台默认方案：直接打开“DSH 工作区”。
- 想使用个人额度：进入“模型设置”，保存个人 Key；状态应变为 personal。
- 想回退平台：点击“切换为默认方案”，状态应变为 platform；若平台未配置则为 none。
- 打开 DSH 后，会话、文件、插件和自动化在 DSH 内完成；AOP 的“自动化任务”用于设备任务，不会自动显示 DSH 会话正文。
- 如果个人 Key 保存后 DSH 模型列表未刷新，先刷新 DSH 页面；若仍无效，检查接口兼容性、凭据文件和 DSH 日志，不要把 Key 贴到群聊或工单。

### 16.5 邀请与密码找回

管理员创建邀请后，有 SMTP 时系统尝试邮件发送；无 SMTP 或发送失败时，通过可信渠道交付一次性链接。成员注册后邀请被消费。忘记密码始终返回统一受理结果；管理员恢复链接与邮件链接具有相同一次性语义。重置成功后用户应使用新密码重新登录，旧 JWT 和刷新令牌失效。

### 16.6 创建任务示例

```bash
curl -X POST https://hub.example.com/api/v1/tasks \
  -H "Authorization: Bearer $MEMBER_ACCESS_TOKEN" \
  -H "Idempotency-Key: $REQUEST_UUID" \
  -H "Content-Type: application/json" \
  -d '{
    "device_id":"DEVICE_UUID",
    "kind":"dsh.run",
    "payload":{"prompt":"检查 workspace 中的 README，并给出摘要"}
  }'
```

随后通过任务列表/详情观察 queued、running、succeeded/failed。失败时应读取 error 和 result.finish_reason；当前没有实时 stdout 面板。重试同一请求必须保持相同 Idempotency-Key 和 payload；如果要创建新任务，应使用新键。

### 16.7 终端 worker 使用

终端登记私有设备后，配置 HUB_BASE_URL、设备 ID/Key、独立 DSH_HOME、workspace 和模型凭据，运行 `node worker/index.mjs`。远程连接只走 HTTPS 出站。正式使用应包装为 systemd、Windows 服务或计划任务，并限制系统用户和目录权限。当前没有官方终端安装器，不应把示例命令当成自动更新、无人值守的完整产品。

---

## 17. 生产部署拓扑与整合实施细节

### 17.1 推荐第一阶段拓扑

```text
公网/私网客户端
       │ 443 HTTPS
       ▼
Caddy/Nginx/受控私有接入
  ├─ hub.example.com       → 127.0.0.1:8000 AOP
  ├─ alice.example.com     → Alice DSH 私网监听
  └─ bob.example.com       → Bob DSH 私网监听

同一受控主机：
  AOP 容器 + hub_data volume
  每用户 DSH Web 容器 + 各自 home/workspace volume
  可选服务器 worker 容器 + 独立 home/workspace volume
```

远程接入可以先用私有组网减少公网暴露；无论采用哪种方式，都不能替代 TLS、认证、备份和系统更新。AOP 与 DSH 私网端口不应对公网直接映射，数据库不开放网络端口。

### 17.2 目录和卷规划

```text
/var/lib/aop/
  ├─ hub/                  # SQLite 与 AOP 在线备份
  ├─ dsh-homes/alice/      # 只挂给 AOP 凭据写入面和 Alice DSH
  ├─ dsh-homes/bob/
  ├─ workspaces/alice/
  ├─ workspaces/bob/
  ├─ logs/                 # 脱敏、轮转、限权
  └─ backups/              # 本地第一代备份，仍需异地复制
```

AOP 容器若需写个人 Key，必须能访问各用户 DSH_HOME；这意味着 AOP 控制面具有较高秘密访问权限，应缩小其网络与执行面。若不愿把全部 DSH_HOME 挂给 AOP，应实现工作区代理：每个 DSH 节点只暴露受 mTLS/设备凭据保护的最小凭据写入接口，AOP 不直接挂载用户目录。

### 17.3 反向代理要求

- 保留原始 Host；DSH `--trusted-host` 与浏览器域名一致。
- 支持 HTTP/1.1 Upgrade 和 Connection 头，保证 WebSocket。
- 外部 HTTPS 使用受信证书；HTTP 公网启动 token 和 Cookie 不安全。
- 设置请求体、头部、连接数、超时和速率限制；模型长任务与普通 API 超时分路径配置。
- 代理访问日志默认可能记录 query string，应对 launch/token 路径脱敏或不记录 query。
- AOP `/web/` CSP 不允许被 iframe 嵌入；如需嵌入，必须单独评审，不应简单全局关闭安全头。

### 17.4 DSH Web 容器基线

`worker/Dockerfile.web` 以非 root node 用户运行，要求 DSH_HOME、DSH_PUBLIC_URL、DSH_PUBLIC_HOST。生产应增加：独立只读根、tmpfs、cap drop、no-new-privileges、内存/CPU/PID 限额、持久卷、日志轮转和私网端口。不要为方便插件直接给特权模式；逐项定位缺失能力。

每个用户独立容器可防止进程级混淆，但不自动解决共享内核、恶意插件和网络安全。高敏数据可进一步按用户分 VM 或物理边界；这属于更高安全等级，不是当前最低成本方案。

### 17.5 默认模型变更流程

1. 备份 AOP 数据库，记录当前默认配置版本。
2. 管理员保存新 Key/Base URL。
3. 在测试 DSH 实例验证接口、模型和工具搜索行为。
4. 通知无个人 Key 的用户，安排逐实例重启。
5. 重启后确认模型来源和无登录提示，执行一次受控最小模型请求。
6. 若失败，恢复旧配置并重启；个人 Key 文件不应被默认回滚覆盖。
7. 清理旧 Key 的日志、临时文件和不必要备份副本，按供应商流程撤销旧 Key。

### 17.6 AOP 与 DSH 升级顺序

AOP 升级：备份数据库和配置 → 构建新镜像 → 在测试数据库执行迁移 → 启动单实例 → 检查 readyz、登录、任务和模型状态 → 正式切换。DSH 升级：固定候选版本 → 在测试用户的新 DSH_HOME 复制必要数据 → 验证会话、插件、模型、凭据热加载和 Web 启动 → 逐用户升级 → 保留旧版本与数据快照。不要同时升级 AOP、DSH、全部插件和反代，否则故障定位困难。

---

## 18. 资源需求、容量估算与成本边界

### 18.1 资源构成

资源消耗主要来自五部分：AOP Python 进程和 SQLite；每用户常驻 Node/DSH Web；共享 worker 的 DSH 子进程和插件；会话、文件、依赖与日志磁盘；备份和临时升级副本。模型推理由外部 API 完成，不需要 GPU，但 API 费用、网络出口和供应商限流是独立成本。

### 18.2 规划估算而非实测

下表用于采购和限额起点，不是 benchmark。实际占用随 DSH 版本、插件、会话长度和文件变化，应在上线后测量。

| 组件 | 初步内存估算 | 说明 |
|---|---:|---|
| AOP + SQLite + 系统余量 | 0.5–1.5 GiB | 单 Uvicorn，元数据负载低 |
| 每个轻量活跃 DSH Web | 0.3–0.8 GiB | 插件多或长会话可能更高 |
| 每个服务器 DSH worker | 峰值 1–2 GiB | 当前 Compose 限额 2 GiB |
| 备份/升级临时空间 | 视数据量 | 至少保留当前数据 1–2 倍空闲 |
| 本地完整 `.runtime` | 曾观察到约 1.4 GiB | 不是每用户一份，版本不同会变化 |

可用规划公式：`建议内存 ≈ 1.5 GiB 基础 + 活跃 DSH 实例数 × 0.75 GiB + 活跃 worker 数 × 2 GiB`，再增加约 30% 余量。该公式只用于初始预算，不能替代压力测试。

### 18.3 分规模建议

| 规模 | CPU | 内存建议 | 磁盘建议 | 运行策略 |
|---|---|---:|---:|---|
| 本机 1–2 人开发 | 2–4 核 | 8 GiB | 至少 20 GiB 空闲 | 两个 DSH 可同时运行，按需关闭 |
| 4–6 人低并发 | 4 核以上 | 16 GiB 推荐 | 系统/依赖 40 GiB + 数据/备份 100 GiB 起 | 不必让所有实例常驻，worker 并发 1 |
| 4–6 人多插件、较常同时在线 | 6–8 核更稳 | 32 GiB | SSD 200 GiB 以上并按数据增长扩展 | 每实例限额、监控和分批升级 |
| 10 人以上或高任务积压 | 需实测 | 不提前承诺 | 按数据测算 | 评估按需实例、独立节点、PostgreSQL/总线 |

N150/N305 对元数据中枢通常足够；当多个 Node/DSH 常驻时，内存和 SSD 往往比 CPU 更早成为瓶颈。优先可靠 SSD、足够内存、UPS 和异地备份，不把钱花在本地 GPU 上。

### 18.4 网络与外部服务

- 用户到 AOP/DSH：HTTPS 或私网，普通元数据流量小，文件和工具内容可能增大。
- DSH 到模型接口：受模型响应、上下文和工具搜索影响，需要供应商可用性与费用监控。
- DSH 到 npm/Git/插件索引：只开放批准目的地；安装期与运行期可分开控制。
- AOP 到 SMTP：587 STARTTLS 或 465 SSL；当前同步 15 秒，失败不保证重试。
- 备份到异地：应加密并限制带宽，不能因每日全量备份挤占家庭上行。

### 18.5 并发和资源治理

初期建议：AOP 单进程；每用户最多一个 DSH Web；服务器 worker 单副本、单任务；必要时限制每用户排队任务数；DSH Web 配置内存和 PID 限额；worker 已有 1.5 CPU/2 GiB 基线。超过限制时应排队或明确拒绝，而不是无限创建 Node 子进程导致整机 OOM。

---

## 19. 安全设计与威胁应对

### 19.1 认证与令牌安全

密码使用 Argon2；JWT 使用 HS256，包含 sub、type、ver、iat、exp、jti；每个受保护请求都会重新读取用户并检查 active 与 token_version。刷新、设备和邀请/重置令牌使用高熵随机值，数据库只保存 SHA-256 哈希。设备认证和用户认证完全分离。

需要补充的生产措施包括：登录和找回限流、刷新令牌重用检测与全链撤销、管理员操作审计、异常登录告警、密钥轮换流程、 sessionStorage 的 XSS 风险评估。HS256 主密钥与模型加密主密钥应分开；当前模型加密可独立配置，不应为了省事长期共用。

### 19.2 DSH token、Cookie 和日志

当前用户 DSH URL 包含秘密，管理员可见，用户本人可读；AOP 数据库和备份必须加密保护。DSH 启动日志可能打印 token，不能笼统声称“所有日志都无秘密”。应对 DSH 启动日志设置仅服务账号可读、短保留、轮转和脱敏；生产一次性票据落地后，尽量让 token 只在服务间内存和受控秘密存储出现。

DSH Cookie 为 HttpOnly、SameSite=Strict，降低了部分 CSRF 和跨站风险，但不替代每用户主机隔离。独立子域、正确 trusted-host、HTTPS 和代理日志脱敏缺一不可。

### 19.3 模型 Key 安全

默认 Key 落盘加密，个人 Key 依赖 DSH 文件权限；两者都可能在运行时进入 DSH 内存、环境或插件可访问上下文。不得把“页面不回显”误解为“恶意插件无法窃取”。共享 worker 使用专用、低额度、可撤销 Key；个人高价值 Key 不应安装未审核插件；怀疑泄露时同时轮换 Key、检查 DSH 日志和备份、撤销异常插件授权。

### 19.4 执行和文件安全

worker 的 workspace-write 和 approval-policy=never 适合受控自动化，不适合开放互联网用户提交任意高风险操作。实际文件权限仍取决于操作系统用户和挂载。生产应使用专用 UID、最小挂载、只读系统目录、独立 tmp、网络白名单和资源限额。涉及删除、发送、支付、发布或批量覆盖的任务，应增加审批和幂等保护。

### 19.5 Web、API 与输入安全

Pydantic 负责主要边界校验；用户名、URL、Key、任务 kind 和时间均有限制。个人凭据服务防路径穿越和符号链接；管理员 Base URL 禁止内嵌用户名密码。前端主要使用 textContent，CSP 限制外部脚本。

仍需关注：应用 Content-Length 限制不是完整流式限制；CORS 若开放要补 PUT/DELETE；公网 `/docs` 可暴露接口结构；SMTP 和模型调用是同步外部依赖；通用任务 payload 需要按 kind 严格 schema；任务错误和结果可能包含敏感文本，需限制长度、日志和可见范围。

### 19.6 主要威胁表

| 威胁 | 影响 | 当前/建议控制 |
|---|---|---|
| XSS 读取 sessionStorage | 账号被接管 | CSP、textContent、依赖可信；可评估 HttpOnly Cookie |
| DSH token 泄露 | 进入对应用户工作区 | 子域、短日志保留、一次性 ticket、重启轮换 |
| 设备 Key 泄露 | 冒领/伪造该设备任务结果 | 哈希存储、撤销、HTTPS、最小设备权限 |
| 恶意插件 | 读文件、Key、执行网络/Shell | 审核、固定版本、独立容器/UID、egress、专用 Key |
| 默认 Key 与主密钥同时泄露 | 平台模型额度被盗用 | 分开存储、备份加密、轮换和费用告警 |
| 路径穿越写凭据 | 覆盖其他文件 | 用户名约束、resolve 父目录检查、拒绝 symlink |
| 任务重放 | 重复副作用 | 幂等键、终态保护、业务幂等、审批 |
| worker 宕机 | running 悬挂或重复执行 | 重启标失败；后续租约/心跳/人工恢复 |
| 资源耗尽 | 全机不可用 | 每实例限额、任务队列、并发和磁盘告警 |
| 提示注入 | 工具执行非预期操作 | 最小权限、可信内容标识、审批和人工复核 |

---

## 20. 备份、恢复、升级与故障处理

### 20.1 备份范围

仅执行 `aop backup` 只能备份 AOP SQLite，不能恢复 DSH 会话、个人 Key、插件和工作区文件。完整备份至少包括：

1. AOP SQLite 一致性备份及 WAL 相关一致性保证。
2. 每用户 DSH_HOME，包含会话、配置、凭据和插件。
3. 每用户 workspace。
4. `HUB_CREDENTIAL_ENCRYPTION_KEY`、JWT secret、部署 `.env` 的安全秘密备份。
5. 反向代理、Compose/systemd、域名和证书配置。
6. 应用版本、Alembic 版本、DSH/Node 版本和插件锁定清单。

### 20.2 SQLite 在线备份

```bash
cd /opt/dsh-hub/server
sudo docker compose exec hub aop backup \
  --output /data/backups/hub-manual.db
```

备份后复制到另一物理位置并加密。建议每日在线备份、每周异地复制、定期离线副本、季度恢复演练。保留周期应与数据删除政策一致；备份本身含 DSH token 和默认 Key 密文，不能放在公开共享目录。

### 20.3 恢复顺序

1. 准备相同或兼容的 OS、Docker、AOP/DSH 版本和足够磁盘。
2. 恢复部署配置与秘密，限制文件权限。
3. 恢复与目标 AOP 版本匹配的 SQLite，执行必要迁移前先保留原始副本。
4. 恢复每用户 DSH_HOME/workspace，保持 UID/GID 和路径一致。
5. 先启动 AOP，检查 readyz、用户和任务；再逐用户启动 DSH。
6. 如 DSH 重启生成新启动 token，更新 AOP 入口；不要继续使用备份中的旧 URL 假设它仍有效。
7. 验证登录、个人/默认模型状态、一个无破坏任务和文件访问。
8. 将运行中任务按恢复策略处理，不自动重放有副作用任务。

### 20.4 常见故障

| 故障 | 首先检查 | 不应采取的做法 |
|---|---|---|
| 相对路径 python 无法识别 | 当前目录是否正确，使用绝对路径 | 随意改用 Conda Python 导致依赖不一致 |
| DSH 端口被占 | 8765/3181/3182 残留进程 | 直接删除数据库 |
| DSH 打开提示认证 | token 是否过期、Host/Cookie 是否同站、入口是否最新 | 把 token 发到公开群聊求助 |
| 个人 Key 未生效 | 文件路径、YAML、DSH 日志、接口兼容性 | 在日志或截图中暴露 Key |
| 默认 Key 未生效 | 是否在保存后重启 DSH、个人 Key 是否覆盖 | 反复重建用户账号 |
| 任务一直 queued | worker 在线、设备 ID/Key、能力匹配 | 无幂等保护地重复创建多条任务 |
| 任务一直 running | worker 进程、超时、DSH 子进程、结果回传网络 | 直接改数据库为成功 |
| SQLite locked | 单实例、长事务、磁盘和 busy timeout | 多开 Uvicorn worker |
| 磁盘快速增长 | DSH 会话、插件、workspace、日志、备份 | 无清单递归删除个人目录 |

---

## 21. 日志、监控、审计与告警

当前 AOP 主要使用 Uvicorn/FastAPI 标准日志和 print，worker 使用 console，DSH 输出写入本地文件。还没有统一 JSON 日志、请求 ID、Prometheus 指标或集中审计。生产最低应补充：

- 每个 HTTP 请求生成 request_id，记录方法、路径模板、状态、耗时、用户/设备 ID 的必要时脱敏标识；不记录 Authorization、Cookie、query 中的 token、请求体和 Key。
- 任务创建、ACK、结果、取消、设备撤销、默认模型修改、个人 Key 设置/清除、邀请和重置形成安全审计；个人 Key 操作只记“发生”，不记值。
- DSH 实例记录用户名、版本、启动/退出、重启原因、配置版本和资源使用；启动 token 必须脱敏。
- 指标至少包括 readyz、进程重启次数、内存/CPU/磁盘、queued/running 数量、最老 queued 年龄、worker last_seen、结果失败率、SMTP 失败和模型网关错误。
- 告警建议：磁盘低于 20%、DSH/AOP 反复重启、最老任务超过阈值、共享 worker 长时间离线、备份失败、模型费用异常和证书即将过期。
- 用户内容和 DSH 工具日志默认不进入集中日志；确需排障时短期、限权、脱敏采集。

审计事件不可被普通成员修改或删除；管理员也不能通过模型设置接口读取其他用户个人 Key。若未来引入独立审计角色，再拆分“系统管理”和“审计查看”权限。

---

## 22. 测试策略与验收方案

### 22.1 测试分层

**第一层：后端单元与 API 集成测试。** 使用临时 SQLite 数据库和 FastAPI TestClient，覆盖正常流程、权限、状态冲突、令牌轮换、密码恢复、默认/个人模型方案和输入校验。测试数据库与真实演示/生产数据库隔离，测试 DSH_HOME 指向临时目录。

**第二层：worker 单元测试。** 使用 Node 内置 test runner，验证 DSH 参数、环境白名单、NDJSON 解析、缺失 final 和 stream error。另应使用可控假 DSH 进程覆盖启动失败、非零退出、超时、输出超限、断网结果重试和重启恢复，避免测试依赖真实付费模型。

**第三层：真实进程联调。** 启动便携 Node 和真实 DSH Web，验证启动 token、Cookie、工作区文件、模型来源、热加载、两个用户隔离和正常停止。此层不要求每次发送付费请求，但至少应在上线前用受控小额 Key 完成一次最小真实对话。

**第四层：部署验收。** 在目标 Ubuntu/Docker/反向代理环境验证构建、迁移、健康检查、TLS、WebSocket、重启、备份和恢复。开发机上“代码存在”或“本机可启动”不能替代这一层。

**第五层：安全与故障演练。** 覆盖错误设备 Key、跨用户 URL、路径穿越、失效邀请、重放 token、插件恶意行为、进程崩溃、磁盘满、模型超时、SMTP 失败、备份损坏和主密钥丢失。

### 22.2 当前测试基线

当前后端测试文件包含认证、会话、任务、设备、共享 worker、Web 权限、邀请/恢复、个人凭据和默认方案用例；worker 测试覆盖核心库函数。测试数量会随迭代变化，交付时以实际命令输出为准，不将历史数量写成永久指标。

推荐命令：

```bash
cd server
.venv/Scripts/python -m pytest
cd ../worker
node --test lib.test.mjs
node --check index.mjs
node --check lib.mjs
```

### 22.3 核心验收用例

| 验收 ID | 前置条件 | 操作 | 预期结果 |
|---|---|---|---|
| AC-001 | 全新数据库 | 创建管理员并登录 | 返回令牌；错误密码统一失败 |
| AC-002 | 已登录用户 | 刷新令牌后再次使用旧刷新令牌 | 第一次成功，第二次 401 |
| AC-003 | 有效邀请 | 注册两次 | 第一次成功，第二次邀请无效 |
| AC-004 | 有效重置链接 | 重置后使用旧访问 JWT | 旧 JWT 立即 401 |
| AC-005 | 管理员已配置默认 Key | 成员查看模型状态 | source=platform，不含 Key 明文 |
| AC-006 | 成员有个人 Key | 保存后查看 DSH | source=personal；DSH 热加载 |
| AC-007 | 成员已有个人 Key | 删除个人 Key | 回退 platform；无默认时 none |
| AC-008 | 两个用户有独立 DSH | 分别打开入口 | 只进入各自 DSH，会话和文件隔离 |
| AC-009 | 成员尝试改管理员默认模型 | PUT 管理接口 | 403 |
| AC-010 | 私有设备属于其他用户 | 创建任务 | 404，不泄露设备 |
| AC-011 | 设备未声明 shell.exec | 创建该类型任务 | 422 |
| AC-012 | 同一 Idempotency-Key | 重复提交相同任务 | 返回同一 task，不重复执行 |
| AC-013 | 同键不同 payload | 再次提交 | 409 |
| AC-014 | 任务已终态 | 设备再次提交结果 | 409，原结果不被覆盖 |
| AC-015 | worker 重启且有 running | 启动恢复 | 孤儿任务标 failed，不自动重放 |
| AC-016 | DSH 输出超过限制 | 执行任务 | 子进程终止，任务失败，不写超大结果 |
| AC-017 | 代理未转发 WebSocket | 打开 DSH | 应被部署验收发现，不得以偶然页面加载判通过 |
| AC-018 | 完整备份后删除测试数据 | 在隔离环境恢复 | 账号、任务、模型配置、DSH 文件按范围恢复 |
| AC-019 | 反向代理记录 query | 检查访问日志 | token 不应以明文进入普通日志 |
| AC-020 | 默认接口修改 | 不重启与重启分别观察 | 文档和实际行为一致，不宣称热更新 |

### 22.4 性能与容量验收

建议构造 4–6 个用户、预期数量的 DSH 实例和至少一个共享 worker，执行以下场景：连续登录/刷新、批量任务创建、worker 断网恢复、DSH 同时在线、插件加载、长会话和备份。记录内存 P50/P95/峰值、CPU、磁盘增长、任务最老 queued 时间和模型失败率。只有在实测后，才能确定 16 GiB 或 32 GiB 是否满足团队真实工作负载。

### 22.5 安全验收

上线前至少验证：无匿名注册；跨用户 404/403；设备撤销生效；邀请和重置一次性；Key 不明文出现在 API 响应；DSH token 不出现在公开日志；个人凭据路径不能逃逸；插件容器没有 hub_data；公网只开放批准端口；CORS 不是通配符；请求体和速率限制生效；备份文件权限正确。

---

## 23. 分阶段实施路线与交付物

### 阶段 A：冻结当前基线

目标：让当前代码、文档和测试口径一致。

- 以本文档为产品与技术合并基线，早期文档中的 SDK/JSON-RPC 描述标为候选路线。
- 固定 DSH、Node、Python 依赖和迁移 head。
- 运行后端、worker 和真实 DSH 本机联调，保存脱敏验证记录。
- 明确 mock 只用于控制面，不纳入真实插件和模型验收。
- 为遗留 conversations/reply 标明兼容边界。

交付：需求规格书、现状矩阵、可重复启动脚本、测试报告、已知问题列表。

### 阶段 B：本地基本可用闭环

目标：小团队可在受控本机/局域网完成真实使用。

- 完成管理员默认模型和个人 Key 的完整验收。
- 使用至少一个真实但受控的模型 Key 完成最小对话。
- 每用户独立 DSH_HOME/workspace，验证文件、会话和插件页。
- 建立 DSH 启动 token 的日志保护和重启入口更新流程。
- 提供一个共享 worker 的真实 DSH 任务执行验证。
- 验证备份、恢复和正常停止，不残留进程。

交付：本地操作手册、管理员手册、用户手册、故障排查清单。

### 阶段 C：生产单机部署

目标：在 Ubuntu 单机上为可信成员提供受控远程访问。

- 配置 hub.example.com 和每用户子域、HTTPS、Host 保留和 WebSocket。
- 用 Docker/systemd 管理 AOP 和 DSH 实例，配置资源限额、重启策略和日志轮转。
- 挂载独立数据卷，实施 AOP 到 DSH_HOME 的受控凭据写入。
- 建立每日备份、异地复制、恢复演练和版本记录。
- 配置反向代理限流、请求体和 query 脱敏。
- 完成真实模型、插件、任务、升级和回滚验收。

交付：生产 Compose/配置模板、部署记录、备份恢复记录、上线检查表。

### 阶段 D：SSO 与生命周期增强

目标：减少秘密暴露和人工运维。

- 实现一次性 workspace launch ticket。
- 增加 DSH supervisor：健康检查、崩溃重启、按需启动、配置版本和滚动重启。
- 默认模型变更自动触发受控重启。
- 增加管理员停用用户、会话撤销、审计和异常告警。
- 跨主机通过工作区代理管理凭据，避免 AOP 挂载所有远端目录。

交付：SSO 票据协议、supervisor、审计与告警、故障恢复策略。

### 阶段 E：执行与协作扩展

目标：按真实需求扩展，而非预先堆叠基础设施。

- 任务运行中流式进度、运行取消、租约和超时回收。
- 个人终端安装器、系统服务和 ACP/SDK 交互评估。
- 模型网关、用户虚拟 Key、额度和费用审计。
- 内部插件索引、锁定清单和审批流。
- 有负载证据后再引入 PostgreSQL、共享消息总线和多实例。

---

## 24. 风险登记册与应对措施

| 风险 | 概率/影响 | 早期信号 | 应对 |
|---|---|---|---|
| DSH developer preview 发生破坏性变更 | 高/高 | 升级后插件或 Web 启动失败 | 固定版本、测试实例、数据快照、逐用户升级 |
| 多 DSH 常驻导致内存不足 | 中/高 | OOM、Node 重启、系统交换 | 按需启动、每实例限额、16/32 GiB 实测、并发限制 |
| DSH token 从日志/历史泄露 | 中/高 | 日志出现完整 URL | 脱敏、短保留、子域、一次性 ticket、重启轮换 |
| 默认 Key 共享造成费用失控 | 中/高 | 供应商费用异常 | 专用低额度 Key、网关配额、费用告警、个人 Key |
| 个人 Key 被插件读取 | 中/高 | 插件要求异常权限/网络 | 审核、专用节点、低权限 Key、禁用不明插件 |
| 共享目录扩大秘密访问面 | 中/高 | AOP 可读所有 DSH_HOME | 最小挂载、代理化、目录 ACL、审计 |
| 默认配置修改未重启 | 高/中 | UI 显示 platform 但 DSH 未生效 | 明确配置版本、自动重启、验收用例 AC-020 |
| worker 断网导致结果丢失 | 中/中 | 结果提交失败 | 5 次重试、最终状态检查、后续租约/人工恢复 |
| 任务副作用重复执行 | 中/高 | 重试后重复写文件/调用外部服务 | 幂等键、业务幂等、终态保护、审批 |
| SQLite 锁或备份不一致 | 低/高 | database locked、恢复失败 | 单实例、busy timeout、在线备份、恢复演练 |
| 主密钥丢失 | 低/高 | 默认 Key 无法解密 | 独立秘密备份、轮换流程、重新录入预案 |
| 家庭断电断网 | 中/中 | 服务不可用、任务 running | UPS、安全关机、恢复标记失败、异地备份 |
| 文档与代码漂移 | 高/中 | 文档写 SDK，代码实际 CLI | 每次变更更新状态矩阵和测试证据 |
| 模拟环境被误当生产 | 中/高 | mock 插件被认为已验证 | 页面和文档明确标识，真实验收单独记录 |
| 同步 SMTP/模型阻塞请求 | 中/低 | 找回/回复耗时过长 | 超时、可读错误；后续后台队列 |

---

## 25. 待决策事项与建议默认值

| 决策 | 选项 | 建议 |
|---|---|---|
| 默认模型成本 | 全组共享、个人承担、网关配额 | 小规模先共享专用低额度 Key；正式多人用网关 |
| 个人接口范围 | 仅 Key、Key+Base URL、完整多供应商 | 当前仅 Key；需要不同接口时新增完整个人方案 |
| DSH 工作区形态 | 新标签、iframe、源码内嵌 | 保持新标签；生产稳定后再评估 iframe |
| DSH 实例运行 | 全部常驻、按需启动、定时停止 | 初期常驻少量；内存紧张时按需启动 |
| 跨主机凭据写入 | 共享卷、工作区代理、用户自行配置 | 单机共享卷；跨主机必须代理 |
| 终端能力 | 任务 worker、ACP 对话、共享 Web 会话 | 先任务 worker；ACP 另立阶段 |
| 遗留会话 API | 长期兼容、只读归档、移除 | 先保留兼容，禁止与 DSH 会话混淆 |
| 用户删除 | 立即删除、保留归档、人工审批 | 默认可逆停用，数据保留期后再删除 |
| 日志保留 | 长留存、短留存、按需调试 | 安全审计长一点；token/内容日志短且脱敏 |
| 公网接入 | 直接反代、Tailscale、WireGuard | 小团队先私网；公网必须 HTTPS 和限流 |
| 多实例扩展 | 立即 PostgreSQL/总线、按需 | 有锁、队列、负载证据后再做 |

---

## 26. 需求到实现与验收的追踪矩阵

| 需求域 | 主要代码位置 | 验证证据 | 剩余缺口 |
|---|---|---|---|
| 登录/刷新/撤销 | `server/hub/auth.py`、`security.py` | 后端认证测试 | 限流、审计、Cookie 方案评估 |
| 邀请/找回 | `auth.py`、`recovery.py`、`email.py` | 邀请和恢复测试 | 邮件失败重试、限流 |
| 用户与工作区入口 | `admin.py`、`users.py`、`workspace.py` | 角色和入口隔离测试 | 停用用户、入口轮换 |
| 默认模型 | `model_defaults.py`、`model_defaults` 表 | 加密、权限、回退测试 | 配置版本和自动重启 |
| 个人模型 | `model_credentials.py` | 文件写入、records 保留、热加载联调 | 跨主机代理、写锁、个人 Base URL |
| DSH Web | `simulation/dsh_runtime.py`、`worker/Dockerfile.web` | 真实 Node/DSH 本机联调 | 生产 supervisor、一次性 ticket |
| 设备任务 | `devices.py`、`tasks.py` | 生命周期、幂等、权限测试 | 租约、流式进度、运行取消 |
| 服务器执行 | `worker/index.mjs`、`lib.mjs` | Node 核心函数测试 | 真实插件/模型逐项验收 |
| 终端执行 | 复用 worker | 架构和配置示例 | 安装器、系统服务、ACP 对话 |
| 插件 | DSH 原生 profile | 仅架构与部署约束 | 白名单、供应链和兼容性实测 |
| Web UI | `server/web/` | 本机浏览器联调 | 无障碍、完整 E2E、统一错误规范 |
| 数据库/备份 | `database.py`、Alembic、`cli.py` | 迁移和 API 测试 | 全量 DSH 数据备份自动化 |
| 部署运维 | `compose*.yaml`、Ubuntu 文档 | 配置存在 | 目标 Ubuntu/反代/TLS 实测 |
| 监控审计 | 基础日志和 admin stats | 健康检查测试 | JSON 日志、request_id、指标告警 |

该矩阵应在每次迭代更新。不能只因为代码路径存在，就把“生产完成”写成已实现；同样不能只因为 UI 可见，就认为后端权限或安全边界已验证。

---

## 27. 上线前检查清单

### 27.1 产品与账号

- [ ] 已确认注册仅邀请制，无匿名入口。
- [ ] 首位管理员使用强密码，未使用演示密码。
- [ ] 成员邮箱、角色和恢复渠道已验证。
- [ ] 刷新旋转、登出、重置后旧会话失效已测试。
- [ ] 普通成员不能访问管理员接口和其他用户入口。
- [ ] 演示账号和测试 Key 未进入生产。

### 27.2 DSH 与模型

- [ ] 每用户独立 DSH 进程、DSH_HOME、workspace 和主机名。
- [ ] DSH/Node 版本已固定并记录。
- [ ] 默认 Key 密文落盘，加密主密钥独立保存。
- [ ] 个人 Key 写入正确用户目录，权限和热加载通过。
- [ ] 默认方案修改后的重启流程已演练。
- [ ] 已用受控真实 Key 完成最小对话，而非仅验证 UI。
- [ ] DSH token 不出现在公开日志、截图和工单。
- [ ] 模型费用、额度和异常调用有负责人。

### 27.3 执行与插件

- [ ] 设备 Key 只显示一次，保存位置和撤销流程明确。
- [ ] worker 只能访问自己的 DSH_HOME/workspace，不挂载 AOP 数据库。
- [ ] 任务幂等、ACK、终态、超时、输出上限和重启恢复已测试。
- [ ] 所有插件有名称、版本、来源、profile 和审核记录。
- [ ] 插件安装与运行的网络目的地已审查。
- [ ] 高风险任务有审批，不依赖 approval-policy=never 处理所有场景。
- [ ] 终端和服务器 worker 的并发与资源限额符合实测。

### 27.4 网络与系统

- [ ] AOP/DSH 私网监听未直接暴露公网。
- [ ] HTTPS 证书、Host、trusted-host 和 WebSocket 已验证。
- [ ] 反向代理限制请求体、速率、连接数并脱敏 query。
- [ ] 容器非 root、只读根、drop capabilities、no-new-privileges。
- [ ] CORS 使用显式 Origin；如跨域已补 PUT/DELETE 并验证。
- [ ] SSH/UFW 顺序正确，未因启用防火墙切断管理通道。

### 27.5 数据与运维

- [ ] Alembic head 与应用版本匹配，升级前已备份。
- [ ] 备份同时覆盖 AOP DB、DSH_HOME、workspace、配置和秘密。
- [ ] 备份已复制到另一物理位置并加密。
- [ ] 已在隔离环境完成恢复演练。
- [ ] 磁盘、内存、任务积压、进程重启和证书有监控/告警。
- [ ] 日志轮转、保留期、用户内容和 token 脱敏已配置。
- [ ] 数据保留、用户停用/删除和备份删除政策已确认。
- [ ] 故障联系人、维护窗口和回滚负责人明确。

---

## 28. 关键文件与后续维护地图

| 路径 | 职责 | 修改时的注意事项 |
|---|---|---|
| `server/hub/main.py` | 应用装配、安全头、CORS、健康检查 | 不要因跨域/嵌入直接关闭 CSP；保持单 worker 约束 |
| `server/hub/auth.py` | 登录、邀请、刷新、找回 | 密码重置必须撤销所有旧会话 |
| `server/hub/security.py` | 密码、JWT、设备/刷新令牌 | 不降低哈希、随机性和令牌校验 |
| `server/hub/models.py` | SQLAlchemy 数据模型 | 必须配套 Alembic 迁移和回滚测试 |
| `server/hub/model_defaults.py` | 默认模型与加密 | 主密钥兼容、不得回显、变更需重启 DSH |
| `server/hub/model_credentials.py` | 个人 Key 文件写入 | 路径限制、原子写入、records 保留、文件权限 |
| `server/hub/devices.py` | 设备和 WebSocket | WebSocket 是提示，轮询补偿不可删除 |
| `server/hub/tasks.py` | 任务状态、幂等、结果 | 终态保护、设备归属、共享权限必须保留 |
| `server/hub/conversations.py` | 遗留会话与直接模型调用 | 不得误认为 DSH 会话或插件能力 |
| `server/web/` | AOP 登录与管理控制台 | 不再引入第二套 DSH 聊天事实源 |
| `simulation/run_demo.py` | 本地编排、种子数据、启动停止 | 默认真实 DSH；mock 必须显式标识 |
| `simulation/dsh_runtime.py` | DSH 进程启动与 token 捕获 | 日志含秘密、进程清理、Node 版本 |
| `simulation/setup_dsh_runtime.py` | 便携 Node/DSH 安装 | 下载来源、版本、磁盘和 NODE_OPTIONS |
| `worker/index.mjs` | 轮询、执行、结果、恢复 | 不盲目重放，限制 prompt/时间/输出 |
| `worker/lib.mjs` | DSH 参数、NDJSON、环境白名单 | 不扩大到传 HUB 秘密，保持 final 校验 |
| `worker/Dockerfile*` | DSH 与 worker/Web 镜像 | 固定版本、非 root、无预装插件 |
| `server/compose*.yaml` | 容器与资源基线 | 不暴露公网端口，不共享敏感卷 |
| `docs/architecture.md` | 早期架构和方案比较 | 与本文状态矩阵同步，避免 SDK/CLI 混淆 |
| `docs/local-simulation.md` | 本地操作手册 | 启动路径、账号、模型和重置口径一致 |
| `docs/ubuntu-server.md` | 生产部署参考 | 新能力需实测后才能标记为完成 |

---

## 29. 推荐的数据库与接口演进原则

未来增加功能时，应优先保持兼容而不是频繁破坏：

1. 新字段优先可空或有安全默认值；迁移先在备份副本上执行。
2. 任务状态新增“canceling”“expired”等状态时，必须同步修改终态判断、worker、UI 和测试。
3. 模型配置若增加多方案，不要继续把所有字段塞入单行 `model_defaults`；可演化为 `model_profiles` 表，用户保存 `selected_profile_id` 或个人覆盖。
4. DSH 入口若迁移为一次性 ticket，应把长期 token 从 `users.dsh_web_url` 移到受控秘密存储，用户表只保存工作区 ID/公开 URL。
5. 个人模型配置若支持 Base URL，应区分凭据与路由，明确是否允许 SSRF 风险较高的内网地址，并限制协议、重定向和响应大小。
6. 跨主机代理不传输长期明文数据库权限；使用短期、节点绑定、可撤销凭据。
7. 事件同步保留递增 ID 和补偿接口；换消息总线时仍需可重放或持久化游标。
8. 删除遗留 API 前先标记弃用、统计调用、提供导出和迁移窗口。

---

## 30. 最终实施基线

本项目当前推荐的正式需求与技术基线可以概括为：

> **一个 AOP 账号入口，一套 AOP 任务与设备协议，每用户一个真实 DSH Web/DSH_HOME/workspace，个人模型 Key 覆盖管理员默认方案，执行插件留在 DSH 进程，服务器和个人终端通过设备任务接入，SQLite 与单实例先满足小团队，生产以 HTTPS、隔离、备份、恢复和版本固定为上线门槛。**

这条路线保留 DSH 原生功能和数据所有权，避免自研 UI 与上游内部格式绑定，也把真正困难的部分——秘密管理、进程生命周期、执行权限、终端连接和长期运维——明确列为工程工作，而不是用“登录成功”或“页面打开”掩盖。

任何后续迭代都应回答五个问题：数据由谁拥有；秘密在哪里出现；代码在哪个权限边界执行；失败后如何恢复；对应需求是否有测试证据。只有这五项都能回答，功能才可从“页面可用”进入“可长期运行”。

---

## 31. 账号初始化与数据生命周期

新增需求已确认，但尚未实现。完整状态机、数据模型、接口和验收见：[AOP 账号初始化与数据生命周期设计](identity-data-lifecycle.md)。

| 需求 ID | 规则 | 状态 |
|---|---|---|
| LIFE-001 | 首次初始化必须创建唯一管理员后才能使用业务功能 | 已实现/已验证 |
| LIFE-002 | 初始化含管理员/用户两步，均可跳过；无管理员时保持锁定 | 已实现/已验证 |
| LIFE-003 | 系统最多一个管理员，邀请/API/数据库三处同时约束 | 已实现/已验证 |
| LIFE-004 | 管理员注销需重新认证、确认短语和数据处置选择 | 已实现/已验证 |
| LIFE-005 | 管理数据在注销时立即清理；用户数据可选保留 | 已实现/已验证 |
| LIFE-006 | 不保留用户数据时必须先成功送达通知，再开始 72 小时倒计时 | 已实现/已验证（Web/API 送达；邮件待补） |
| LIFE-007 | 用户可在网页/终端导出数据、确认通知、接受或拒绝接管 | 部分完成（网页/API已实现；终端CLI待补） |
| LIFE-008 | 拒绝接管后长期冻结，仅本人可导出和主动注销 | 已实现/已验证（主动注销接口待补） |
| LIFE-009 | 新管理员接管仅获得治理权，不能读取用户内容 | 已实现/已验证 |
| LIFE-010 | 管理员所有内容读取接口均禁止，应用层采用最小元数据 | 部分完成（管理API已隐藏入口；root/DB边界待加固） |
| LIFE-011 | 用户导出默认排除模型 Key、设备 Key、插件秘密和其他用户数据 | 已实现/已验证 |
| LIFE-012 | 清理任务幂等、可审计、可重试，禁止越界删除 | 已实现基础清理与审计；断电恢复演练待补 |
| LIFE-013 | 最高机密按应用层隔离+磁盘/备份加密实施，不宣称防服务器 root | 规划（磁盘/备份加密未配置） |
| LIFE-014 | 清理/导出/接管的全链路状态在数据库持久化，不依赖管理员在线 | 已实现/已验证 |

该需求改变了系统初始化、用户表、后台任务、通知、文件删除和审计模型；在迁移和恢复演练完成前，不应在 UI 暴露不可逆操作。

---

## 32. 角色卡 Runtime 与知识库

角色功能已完成需求澄清和技术选型，但尚未实现。完整设计见：[AOP 角色卡 Runtime 与知识库技术设计](role-runtime-and-knowledge-base.md)。

核心规则：

- 用户可创建多个 Character Card V2 兼容角色，但每用户同时仅一个活动运行时。
- 激活前必须显式警告：角色可访问用户 DSH workspace、明确授权的终端目录，并可能将检索片段发送给所选模型接口。
- Web 与终端接入同一角色会话，切换角色必须停止旧运行时和旧令牌。
- 每角色知识库原始资料上限 500 MB，每用户总量 2 GB；资料异步解析和向量化。
- 推荐本地 RAG 栈：Docling + Qwen3-Embedding-0.6B + Qwen3-Reranker-0.6B + Qdrant。
- 向量隔离采用每用户独立 collection + 强制 role_id payload filter；缺失 scope 必须 fail closed。
- 管理员不得读取角色提示词、资料、会话或模型凭据。
- Role Gateway 的 DSH SDK/ACP 交互能力是实施硬门槛；当前 AOP 尚无该网关。

| 需求 ID | 规则 | 状态 |
|---|---|---|
| ROLE-001 | 多角色定义，仅一个活动运行时 | 部分完成（CRUD/单活已实现，Runtime 未实现） |
| ROLE-002 | Character Card V2 JSON/PNG 兼容 | 已实现（V2/V1 JSON、PNG chara 导入、PNG 导出、角色头像；仅 RGB/RGBA） |
| ROLE-003 | 切角色停止旧运行时与令牌 | 部分完成（旧 Role JWT 立即失效；旧 Runtime 停止待实现） |
| ROLE-004 | Web/终端共享同一角色会话 | 规划 |
| ROLE-005 | 激活前展示文件、终端和模型权限 | 已实现（摘要/警告/策略哈希确认；模型权限固定为部署默认） |
| ROLE-006 | 每角色 500 MB、每用户 2 GB 配额 | 规划 |
| ROLE-007 | 异步解析、向量化、引用和失败重试 | 规划 |
| ROLE-008 | user_id/role_id 强隔离，跨用户不可见 | 规划 |
| ROLE-009 | 外部模型默认、可切本地模型 | 规划 |
| ROLE-010 | 管理员不可读取角色内容 | 规划 |
| ROLE-011 | 终端一次性绑定码，角色仅持 role-scoped 令牌 | 部分完成（配对码与 Role JWT 已实现，Runtime 未实现） |
| ROLE-012 | 角色不能创建角色或递归启动 Runtime | 部分完成（服务端 API 已拒绝；工具策略未执行） |
| ROLE-013 | DSH 终端插件支持配对、状态、连接和断开 | 已实现基础插件；角色作用域连接待补 |

---

## 附录 A：最小上线验收记录模板

```text
验收日期：
验收环境：本机 / 局域网 / Ubuntu 生产
AOP 版本与提交：
Alembic head：
DSH 版本：
Node 版本：
反向代理与 TLS：

账号与权限：通过 / 失败 / 未测
邀请注册：通过 / 失败 / 未测
密码找回与旧会话失效：通过 / 失败 / 未测
管理员默认模型：通过 / 失败 / 未测
个人 Key 热加载与回退：通过 / 失败 / 未测
真实最小模型请求：通过 / 失败 / 未测
每用户 DSH 隔离：通过 / 失败 / 未测
设备任务与幂等：通过 / 失败 / 未测
worker 超时/重启恢复：通过 / 失败 / 未测
插件名称、版本与验证范围：
备份与恢复：通过 / 失败 / 未测
日志秘密检查：通过 / 失败 / 未测
资源峰值与磁盘增长：
已知问题与回滚条件：
验收人和复核人：
```

## 附录 B：禁止作为验收证据的表述

- “能打开登录页，所以账号安全。”
- “DSH 页面加载了，所以模型和插件都可用。”
- “mock 能编辑文件，所以真实 DSH 文件权限已验证。”
- “测试 Key 显示模型，所以真实模型调用成功。”
- “有 Dockerfile，所以 Ubuntu 已部署。”
- “SQLite 有备份命令，所以所有 DSH 数据已备份。”
- “Key 页面不回显，所以插件不能读取 Key。”
- “任务有幂等键，所以外部副作用绝不会重复。”
- “使用 SameSite=Strict，所以无需独立主机名和日志保护。”
- “代码里用了加密库，所以密钥轮换和备份恢复已经完成。”

这些限制不是降低项目目标，而是保证每次交付都有可复核边界。真正完成某项能力时，应补充对应环境、步骤、脱敏输出和复核人。

## 附录 C：文档变更记录

| 版本 | 日期 | 内容 |
|---|---|---|
| 1.0 | 2026-11-27 | 建立完整需求清单、DSH 整合方式、模型双方案、任务 worker、资源、部署、安全、测试和运维基线；区分当前实现与规划。 |
| 1.1 | 2026-11-27 | 新增唯一管理员初始化、管理员注销、72 小时通知、数据导出和新管理员接管生命周期；明确应用层隔离+磁盘加密边界。 |
| 1.2 | 2026-11-27 | 新增角色卡 Runtime、单活角色、跨 Web/终端会话、500MB 知识库、RAG 选型与用户/角色隔离要求。 |
| 1.3 | 2026-11-27 | 实现首次初始化向导、bootstrap token、唯一管理员约束、无管理员业务锁定；管理端不再返回用户 DSH 启动 URL。 |
| 1.4 | 2026-11-27 | 实现用户基础数据导出：本人资料/任务/消息/DSH_HOME/workspace，排除秘密与其他用户数据；完成批次冒烟。 |
| 1.5 | 2026-11-27 | 实现管理员注销双模式、通知送达/72小时清理、账号冻结、新管理员接管、用户接受/拒绝、本机管理员离线恢复；迁移升至 d4e5f6a7b8c9。 |
| 1.6 | 2026-11-27 | 实现终端一次性绑定码与配对设备；固化角色终端权限边界：角色只持 role-scoped 令牌，不能创建角色或递归 Runtime。 |
| 1.7 | 2026-11-27 | 新增可安装的 `aop-dsh-terminal` DSH 插件：pair/status/connect/disconnect；真实 DSH 已加载并记录命令执行。 |
| 1.8 | 2026-11-27 | 设备改为设备 Key 换 15 分钟 Device JWT；任务轮询/ACK/结果/WebSocket可以用短时令牌，保留 Key 兼容。 |
| 1.9 | 2026-11-28 | DSH 插件设备 Key 迁移到 Windows DPAPI/Linux Secret Service，macOS 回退 0600；旧 JSON 配置自动迁移。 |
| 2.0 | 2026-11-28 | 增加 `/aop-config dsh-entry` 显式 DSH 入口；增加 macOS Keychain helper 源码与构建脚本；macOS 未构建 helper 时保留 0600 回退。 |
| 2.1 | 2026-11-28 | 增加设备 Key 自轮换与 credential_version；旧设备 Key 和旧 Device JWT 立即失效；插件新增 `/aop-rotate`。 |
| 2.2 | 2026-11-28 | 实现服务端角色 CRUD、单活角色、role-scoped 终端令牌、角色任务；角色令牌不能访问角色/设备管理接口。 |
| 2.3 | 2026-11-28 | 实现 Character Card V2/V1 JSON 校验与角色导入导出，单卡限制 1 MiB；PNG 内嵌卡仍未实现。 |
| 2.4 | 2026-11-28 | 实现角色工具策略 schema、策略哈希、激活预览/确认；默认关闭终端和文件权限，保留角色/设备管理禁令。 |
| 2.5 | 2026-11-28 | 实现 PNG chara 卡导入（tEXt/iTXt/zTXt、CRC、8 MiB/1 MiB 限制）；PNG 导出仍未实现。 |
| 2.6 | 2026-11-28 | 实现角色头像存储、头像读取/删除、无头像占位图、内嵌 chara/策略的 PNG 导出；迁移升至 c9d0e1f2a3b4。 |
| 2.7 | 2026-11-28 | 将 `max_terminal_tasks_per_hour` 落为服务端限流，角色小时任务超限返回 429。 |
| 2.8 | 2026-11-28 | 角色任务支持 `Idempotency-Key`；相同内容重试返回原任务，不复用内容不同请求。 |
| 2.9 | 2026-11-28 | DSH 插件增加独立 Role Agent：空 preset + 独立 Session + AOP 任务工具注册；旧当前会话叠加已废弃，客户端映射待补。 |
| 3.0 | 2026-11-30 | 增加项目、角色-项目多对多绑定、角色 Session 映射；迁移升至 d0e1f2a3b4c5。 |
| 3.1 | 2026-11-30 | 任务增加项目归属与项目任务板；项目页支持编辑/删除；迁移升至 e1f2a3b4c5d6。 |

## 附录 D：典型业务场景的端到端流程

### D.1 新成员从邀请到开始工作

管理员首先确认成员邮箱和角色，创建一次性邀请。系统只保存邀请令牌哈希，明文链接通过邮件或可信渠道交付。成员打开链接后设置用户名、显示名称和密码，系统校验邀请有效期、邮箱占用和用户名的唯一性，消费邀请并签发令牌。成员第一次登录后看到的不是需要另行注册的 DSH 账号，而是自己的工作区启动页。

如果管理员已经配置默认模型，成员打开 DSH 后即可看到可用模型；如果没有默认模型，页面状态应明确显示未配置，而不是让用户反复尝试对话。管理员随后启动或确认该用户独立的 DSH 实例，并检查入口绑定是否正确。验收时应确认另一位登录成员不能读取这个入口，且两人的 DSH_HOME 和 workspace 完全不同。首次真实对话应使用受控的小请求，观察模型响应、会话保存和文件写入位置，不能用页面加载代替完整验收。

成员忘记密码时，自助找回只返回统一受理结果；邮件不可用则联系管理员。完成重置后旧访问令牌和刷新令牌全部失效，成员重新登录。工作区文件和 DSH 会话不应因密码重置被删除，但泄露的 DSH 启动令牌是否轮换需要按事件风险单独处理。

### D.2 管理员提供默认模型并处理轮换

管理员在“默认模型”中录入平台专用 Key 和接口地址。该 Key 不应是管理员个人长期高额度 Key，而应是可撤销、可设置预算的服务凭据。保存后数据库只出现密文，API 只返回是否配置、来源和接口。管理员先在一个测试用户的 DSH 实例上重启并执行最小模型请求，再安排其他实例分批更新。

轮换时先准备新 Key 并确认其权限和额度，不立即撤销旧 Key。保存新配置、重启测试实例、验证模型与搜索行为，然后逐用户重启没有个人覆盖的实例。若失败，恢复旧配置并重启，保持服务可用。全部验证通过后再撤销旧 Key，并检查运行日志、临时文件和备份是否包含不应长期保留的秘密。整个过程中，个人 Key 文件保持不动，个人用户无需因平台轮换重新登录。

### D.3 用户从默认方案切换到个人方案再回退

用户在 AOP 输入个人 Key，后端校验长度和格式，定位其独立 DSH_HOME，读取现有凭据文件并只修改 `refs.DEEPSEEK_API_KEY`。写入成功后状态变为 personal，DSH 通过文件监听识别新值。若凭据文件已经包含插件授权 records，更新后这些记录必须保留。用户不需要重启 DSH，也不需要把 Key 再输入到 DSH 登录页。

当用户希望停止个人计费时，点击“切换为默认方案”。后端只删除个人 ref，DSH 回落到启动环境或平台默认凭据。若管理员默认方案存在，状态变为 platform；若平台未配置，状态变为 none，用户应看到明确的未配置提示。验收还应覆盖错误 Key、接口不兼容、凭据文件损坏和目录不可写，确保系统报错而不覆盖其他凭据。

### D.4 共享服务器执行一项任务

管理员创建共享设备并声明 `dsh.run`，将一次性设备 Key 配置到独立 worker。worker 启动时先处理上次遗留的 running 任务，避免未知执行状态被静默重放。成员创建任务后，AOP 检查设备存在、未撤销、共享权限和能力匹配，再保存 queued 记录并发送可选 WebSocket 提示。

worker 轮询到任务后先 ACK，再校验 prompt 和本地能力，使用独立 DSH_HOME、workspace 和专用模型 Key 启动 headless DSH。执行完成后只回传最终文本、完成原因和 session 引用。AOP 将任务置为 succeeded；若任务关联遗留会话，可追加一条带来源的 assistant 消息。失败时保留可读错误，但不能把完整秘密或无限日志写入数据库。

验收需要包括：其他用户的私有设备不能被该成员使用；错误设备 Key 不能 ACK；同一幂等键不会创建两条任务；已完成任务不能被覆盖；worker 重启后的孤儿任务按策略失败；模型超时和输出超限都能终止子进程。

### D.5 个人终端离线、重连与恢复

个人终端启动前准备专用系统用户、workspace 和 DSH_HOME，并通过 HTTPS 出站连接 AOP。终端离线时，任务保持 queued，不要求用户配置公网 IP。恢复网络后 worker 重新轮询并更新 last_seen。若终端在执行中途断电，重启后应识别 running 状态未知并报告失败，由用户决定是否新建任务，而不是自动再次执行删除、发送或覆盖操作。

终端本地会话与 DSH Web 的关系必须向用户说明：当前 worker 是任务执行通道，不自动同步交互会话。用户若要自由聊天可使用本地 DSH CLI，但不要与正在运行的 DSH Web 共用一个 DSH_HOME。未来实现 ACP/SDK 时，需要单独设计会话归属、访问控制、断线恢复和工具审批，不能通过共享目录直接拼接。

### D.6 插件从评估到上线

插件需求提出后，先判断它属于 DSH Web、headless worker 还是个人终端。纯 UI 插件不应为了服务器使用而强行部署到 headless；访问个人文件的插件不应集中到公司共享服务器。审核者检查来源、固定版本、安装脚本、权限、凭据和网络目的地，再在一次性环境中安装并执行无破坏任务。

上线时只给插件所需的最小变量和挂载，禁止访问 AOP 数据库和其他用户 DSH_HOME。升级插件与升级 DSH 分开进行，先验证兼容再扩大范围。出现异常网络、读取敏感文件或资源失控时，应立即停止对应实例、撤销相关 Key、保留脱敏证据并回滚插件版本。插件从市场安装成功只代表包管理成功，不代表安全审核通过。

## 附录 E：组件故障与降级策略

| 故障组件 | 对用户的影响 | 允许降级 | 禁止行为 |
|---|---|---|---|
| AOP 不可用 | 无法登录、管理模型或创建任务 | 已打开 DSH 的现有页面可能短期可用 | 为绕过认证直接公开 DSH 端口 |
| 某用户 DSH 不可用 | 仅该用户工作区受影响 | 重启该用户实例，其他用户继续 | 把所有用户切到同一个共享 DSH_HOME |
| 默认模型接口不可用 | 无个人 Key 的用户无法对话 | 个人 Key 用户继续；提示平台故障 | 自动换到未审核供应商 |
| 个人 Key 失效 | 该用户模型请求失败 | 用户更新 Key或回退平台 | 管理员通过 API 读取旧 Key 排障 |
| 共享 worker 离线 | 共享任务 queued | 等待恢复或改派已授权节点 | 无幂等保护地重复派发 |
| 个人终端离线 | 该终端任务等待 | 保持 queued，恢复后轮询 | 将终端任务伪装成已成功 |
| SMTP 不可用 | 邀请/找回邮件不发 | 管理员安全生成一次性链接 | 在日志输出完整恢复 URL |
| SQLite 磁盘满 | 写入失败、任务异常 | 停止写入、扩容、从一致备份恢复 | 直接删除 WAL 或用户目录 |
| 插件异常 | 对应 DSH 实例不稳定 | 禁用插件、回滚版本 | 给插件容器追加特权 |
| 加密主密钥丢失 | 默认 Key 无法解密 | 管理员重新录入默认 Key | 尝试把密文当明文或重置所有用户 |

降级的目标是保持可解释和可恢复，而不是不惜代价维持“页面看起来正常”。任何降级都不能跨越用户数据边界、公开秘密或伪造任务成功。

## 附录 F：团队分工与交付责任建议

**产品负责人**维护需求 ID、优先级、用户故事和待决策项，确认默认模型、个人模型、终端接入和数据保留的产品口径。每次需求变化应更新规格书、验收用例和用户说明，不只修改页面文案。

**后端负责人**维护认证、权限、数据库、任务状态机、默认模型和凭据写入，保证所有输入在边界校验，多步写入使用事务，迁移可回滚。涉及秘密时提供“不明文回显、不写普通日志、可撤销”的证据。

**DSH 集成负责人**维护版本固定、Web 进程启动、headless worker、插件 profile 和升级兼容，不修改上游源码来隐藏集成问题。每次升级至少验证一个真实 Web 实例和一个无破坏 headless 任务。

**前端负责人**维护登录、工作区、模型设置、设备任务和管理页面，保证加载、空状态、错误和权限提示清晰。不得为了视觉效果引入第二套会话事实源，也不得把令牌放进 URL 或 localStorage 作为长期方案。

**安全与运维负责人**维护域名/TLS、反向代理、容器权限、密钥、备份、日志、资源限额、告警和恢复演练。上线检查表中每一项必须有实际结果；未测项明确标记，不以“应该没问题”签字。

**复核人**应独立于主要实现者，抽查跨用户权限、秘密泄露、任务重复执行、备份恢复和文档状态。小团队可以一人兼多角色，但“实现”和“验收”最好保留两次不同视角的检查。

这种分工的目的不是增加流程负担，而是让需求、代码、测试和运维能相互追踪。任何重大缺陷都应回到需求 ID、代码位置、测试缺口和修复验证四个环节闭环。

