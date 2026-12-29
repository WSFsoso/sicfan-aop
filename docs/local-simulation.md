# 本地真实 DSH 演示

这套环境在本机运行真实 DSH Web，不依赖 VM、域名、TLS 或 Docker。AOP 负责登录、用户和入口，DSH 负责实际对话、文件、会话和插件。

## 1. 安装本地 DSH 运行时

```powershell
server/.venv/Scripts/python.exe simulation/setup_dsh_runtime.py
```

脚本会下载便携 Node.js 24 和 `@deepseek-ai/dsh@0.2.2-rc.3` 到 `.runtime/`。首次安装体积较大，时间取决于网络。不会修改系统 Node，也不需要管理员权限。

已验证可直接启动：

- Node `24.22.3`
- DSH `0.2.2-rc.3`
- Windows x64

## 2. 配置模型

有两种方式，均不需要登录 DSH：

### 管理员默认方案（推荐）

管理员登录 AOP → “默认模型” → 填写默认 API Key 和接口 Base URL。

- Key 加密后保存在 AOP 数据库，页面不回显。
- 未设置个人 Key 的用户自动使用默认方案。
- 修改默认 Key 或接口后，supervisor 会按配置版本逐个滚动重启受管 DSH 实例（失败即暂停后续重启）；个人 Key 写入凭据文件并热加载，不参与重启。
- 默认方案至少需要一个 Key：AOP 配置的 Key 或环境变量 `DEEPSEEK_API_KEY`。

### 用户个人方案

用户登录 AOP → “模型设置” → 保存自己的 DeepSeek API Key。

- Key 写入该用户独立的 `DSH_HOME/.credentials.yaml`。
- AOP 不把个人 Key 写入业务数据库，也不会在页面回显。
- DSH 自动热加载，不需要重启。
- 个人 Key 优先于管理员默认方案；点击“切换为默认方案”会删除个人 Key 并回退。

### 环境变量后备

```powershell
Copy-Item simulation/.env.example simulation/.env
```

```dotenv
DEEPSEEK_API_KEY=你的平台密钥
DEEPSEEK_BASE_URL=https://api.deepseek.com
DSH_MODEL=
```

环境变量 Key 会作为管理员未配置默认 Key 时的后备。`simulation/.env` 已被 Git 忽略。

### SMTP 邮件通知

首次安装创建管理员时强制填写 SMTP 主机/端口/账号/授权码/发件人，服务端验证连接与登录通过后才会创建管理员，并加密保存到系统设置。控制台“通知中心”可查看全部通知记录与发送状态，管理员也可在其中验证并更新 SMTP 与公网域名（公网域名会通过回源 `/api/v1/bootstrap/status` 验证，通过后所有链接均以其为基础；未配置时按组网候选地址生成链接）。

环境变量 `HUB_SMTP_HOST`、`HUB_SMTP_PORT`、`HUB_SMTP_USERNAME`、`HUB_SMTP_PASSWORD`、`HUB_SMTP_FROM`、`HUB_SMTP_STARTTLS`、`HUB_SMTP_SSL` 仍作为未保存控制台配置时的后备（`simulation/.env` 模板见 `simulation/.env.example`）。`run_demo.py` 会保留这些变量。

- QQ 邮箱示例：`HUB_SMTP_HOST=smtp.qq.com`、`HUB_SMTP_PORT=465`、`HUB_SMTP_USERNAME=your@qq.com`、`HUB_SMTP_FROM="AOP Hub <your@qq.com>"`、`HUB_SMTP_STARTTLS=false`、`HUB_SMTP_SSL=true`；`HUB_SMTP_PASSWORD` 填邮箱后台开启 POP3/SMTP 服务后生成的 16 位授权码（不是登录密码）。
- `simulation/.env` 含密码/授权码，已被 `.gitignore` 排除，切勿提交或贴到公开场合；邮件里的链接基于 `HUB_PUBLIC_BASE_URL`（本机默认 `http://localhost:8765`），在手机等其他设备上需用对应可达地址（见 §9）。
- 邀请邮件发送为 `multipart/alternative`（纯文本 + 响应式 HTML 品牌模板，含「接受邀请并创建账号」按钮与可复制链接）；按钮地址与纯文本链接一致，均由 `HUB_PUBLIC_BASE_URL` 拼接 `/web/?invite=<token>`，因此发给其他设备的邀请前务必先用 `--lan <可达域名>` 把该变量设为对方真正能打开的地址。
- 验证：以管理员登录控制台创建一次邀请，响应 `email_sent=true` 且邮箱收到邮件即成功；失败时可检查授权码、端口/SSL 组合与出站网络。
- 注意：`run_demo.py --reset` 会重建演示数据库，管理员邮箱等演示数据会回到默认值；重置后需在“用户管理”中重新绑定邮箱。

`HUB_DSH_HOME_ROOT` 指向包含各用户 DSH_HOME 的目录。本机演示自动设置为 `simulation/data/dsh-home`；生产环境需要共享卷或工作区代理，确保 AOP 能写入对应用户的凭据文件。`HUB_WORKSPACE_ROOT` 指向用户 workspace 根目录；数据导出和账号注销后的清理会使用该路径。

项目工作区与文件控制台：新建项目时由中枢在 `<HUB_WORKSPACE_ROOT>/<username>/projects/<slug>-<project_id前8位>/` 自动分配目录，空项目写入 `README.md`，可选上传 zip/tar 压缩包在暂存目录安全解压后原子移入（限制大小、条目数与符号链接）。项目详情页支持浏览、拖拽上传（含文件夹）、下载、移动、删除、新建文件/文件夹。

中枢不再运行脚本：项目详情页已移除真实 Shell 与受控项目终端（`HUB_TERMINAL_*`、bwrap 沙箱与终端历史接口均已删除）。脚本/分析任务通过任务页或项目详情页的「派发终端脚本任务（shell.exec）」交给配对绑定的终端设备：终端在本机 `WORKSPACE` 内执行命令，把 stdout / stderr、退出码与 `output_files` 产出文件回传中枢（写入项目 `artifacts/<任务ID>/`），中枢只负责校验、排队与记录。

默认 Key 加密依赖 `HUB_CREDENTIAL_ENCRYPTION_KEY`。本机演示使用固定值；生产必须自己设置并妥善备份，丢失后只能重新录入默认 Key。

## 3. 启动

```powershell
server/.venv/Scripts/python.exe simulation/run_demo.py
```

默认启动：

- AOP 控制台：`http://localhost:8765/web/`
- 工作区网关（launch + 反向代理）：`http://127.0.0.1:3181`
- Alice 工作区公开入口：`http://alice.localhost:3181/`
- Bob 工作区公开入口：`http://bob.localhost:3181/`

受控 supervisor 会在用户首次打开工作区时按需启动该用户的 DSH Web，并把内部端口分配在 `3300` 起的本地回环地址上；公开入口由同一网关按 Host 精确映射到一个工作区。`*.localhost` 在主流浏览器中解析到本机回环地址，因此本机演示用不同子域隔离 Cookie，且与生产“每用户独立子域”形态一致。生产环境仍必须接入独立域名、TLS 和反向代理，并为 Cookie 加 `Secure`。

账号：

| 账号 | 密码 | 角色 |
|---|---|---|
| `admin` | `demo-password-123` | 管理员 |
| `alice` | `demo-password-123` | 成员 |
| `bob` | `demo-password-123` | 成员 |

登录 AOP 后进入“DSH 工作区”，点击“打开 DSH 工作区”。浏览器先向 AOP 申请 30–60 秒一次性票据，再打开 `<用户子域>/aop-launch?ticket=...`；网关原子消费票据后，在服务器侧用 DSH 启动令牌完成 DSH 登录、捕获 `Set-Cookie`，以 303 跳转到 `/` 并在响应中只写入 DSH 会话 Cookie。打开的页面是完整 DSH 原生 UI，包含会话、工作区、插件和自动化任务。

本地演示会自动创建 admin/alice/bob 三个账号，因此不会显示首次初始化向导。全新空数据库启动时会先进入初始化页，必须使用 `HUB_BOOTSTRAP_TOKEN` 创建唯一管理员；管理员步骤不能真正跳过，用户邀请步骤可以跳过。


### 新建用户自动获得真实工作区

从本版起，通过邀请注册或管理员在“用户管理”中创建的新成员，会**自动创建工作区绑定**，不再需要管理员逐个手工填写 DSH 入口：

- `run_demo.py` 自动设置 `HUB_WORKSPACE_PUBLIC_BASE_URL`：默认本机为 `http://localhost:3181`，`--lan <域名>` 时为 `http://<域名>:3181`；
- 若 `--lan` 传的是**裸 IP**（如 `--lan 100.64.0.10` 或 `--lan <本机LAN IP>`），`run_demo.py` 自动开启**端口直连模式**（`HUB_WORKSPACE_PORT_BASE=4100`）：每个用户分配独立网关端口 `http://<IP>:4100/`、`4101`…，不依赖通配 DNS 或 hosts，Tailscale/WireGuard 组网或局域网内直接可用；
- 新用户创建时，系统按 `<username>.<base-host>[:port]/`（子域名模式）或 `<host>:<port>/`（端口直连模式）生成 `workspace_instances` 记录（初始 `stopped`）并写入 `users.dsh_web_url`；用户第一次点击“打开 DSH 工作区”时 supervisor 按需启动真实 DSH；
- 例如以域名模式启动（`--lan 100.64.0.10.sslip.io`）时，新用户 `newuser` 会自动绑定到 `http://newuser.100.64.0.10.sslip.io:3181/`；
- 用户名在子域名模式下需为单个 DNS 标签（字母/数字/连字符，`.`、`_` 等会跳过自动绑定，仍可由管理员在“用户管理”手工绑定）；端口直连模式不要求 DNS 标签，任意用户名都会自动绑定；
- 手工绑定仍然保留，用于覆盖自动生成地址或接入外部 DSH；如果管理员改绑，原地址和新票据立即失效；
- 该机制只在真实 DSH 模式有意义：`--mock` 下即使绑定了入口，打开仍是 mock 工作区；
- 生产或直接启动 `uvicorn` 时需显式设置 `HUB_WORKSPACE_PUBLIC_BASE_URL`（如 `https://example.com`，生成 `https://<username>.example.com/`），否则保持原来的手工绑定行为。

DSH 启动令牌不再出现在浏览器地址栏、`users.dsh_web_url`、日志或审计中：supervisor 捕获后只写入 `workspace_instances.token_encrypted`（由 `HUB_CREDENTIAL_ENCRYPTION_KEY` 派生密钥加密），日志中的 `token=` 被替换为 `***`。直接访问网关的 `?token=...` 会被拒绝，必须从 AOP 生成一次性票据。

## 4. 数据位置

```text
simulation/data/demo.db                 AOP 账号、任务、工作区实例与一次性票据
simulation/data/dsh-home/alice/         Alice 的 DSH_HOME、会话和插件
simulation/data/dsh-home/bob/           Bob 的 DSH_HOME
simulation/data/workspaces/alice/       Alice 的 DSH workspace
simulation/data/workspaces/bob/         Bob 的 DSH workspace
simulation/data/logs/                   DSH 启动日志
```

AOP 不再复制会话正文、DSH 文件或插件数据。DSH 是这些数据的唯一所有者。

## 4.1 终端绑定码

登录 AOP → “执行节点” → “生成终端绑定码”。

- 绑定码 10 分钟有效、只能使用一次。
- 终端插件提交服务器 URL 和绑定码后，AOP 创建该用户的私有设备并返回一次性设备 Key。
- 绑定码只能由活动用户生成；角色 Runtime 不能生成绑定码、创建角色或登记新终端。
- 当前 AOP 的配对 API 已实现；DSH 终端插件位于 `plugins/aop-terminal/`，支持 `/aop-pair`、`/aop-status`、`/aop-config dsh-entry`、`/aop-rotate`、`/aop-connect`、`/aop-disconnect`。
- 插件安装：在 DSH 插件管理中安装本地目录或使用 `link:` 包；安装后启用 `aop-dsh-terminal` bundle。
- 插件把设备 Key 存入系统安全存储（Windows DPAPI / Linux Secret Service / macOS Keychain helper），不可用时回退 `$DSH_HOME/aop-terminal.secret` 0600。
- macOS 需先运行 `plugins/aop-terminal/scripts/build-macos-keychain.sh` 构建 Keychain helper；Finder 启动导致 DSH 入口无法解析时使用 `/aop-config dsh-entry <绝对路径>`。

## 5. 轻量 mock 模式

没有安装 DSH 或只想验证控制面时：

```powershell
server/.venv/Scripts/python.exe simulation/run_demo.py --mock
```

mock 模式同样走 supervisor + 网关 + 一次性票据链路，只是受管进程替换为 `simulation/mock_dsh_web.py`：提供可编辑文本文件和模拟插件状态，不会运行真实 Agent、模型或原生插件。

## 6. 重置

```powershell
server/.venv/Scripts/python.exe simulation/run_demo.py --reset
```

`--reset` 只重建 AOP 演示数据库，不会清空 DSH_HOME 和 workspace。需要完全重来时，停止进程后手动删除 `simulation/data/`。

## 7. 当前边界

> 本节描述本地模拟环境的边界；当前功能全貌与验证状态见 `README.md`「当前验证状态与已知边界」。

本地模拟已验证：便携 Node 24 启动 DSH 0.2.2-rc.3；两个用户独立 `DSH_HOME`/workspace 的 DSH Web 启动；一次性 SSO 票据 → 网关 `/aop-launch` → 服务器侧令牌交换 → 303 + DSH 会话 Cookie → 原生界面（票据重放 401）；受管 DSH 按需启动、健康检查、崩溃重启、令牌轮换、日志脱敏与轮转、配置版本滚动重启；自研 `aop-terminal` 插件在真实 DSH 中安装、斜杠命令与设备配对/轮换；真实模型 Key 下的角色 Runtime 工具调用、角色对话与 headless 终端调用（测试后 Key 已清理）。

本地模拟不涵盖：中国大陆公网 80/443 的 ICP 备案与 DNS/TLS 接入、多主机/分布式部署、独立检索主机的 RAG 部署，以及 macOS 真机的全部交互场景；这些按 `README.md`、`docs/ubuntu-server.md` 与 `docs/rag-production-strategy.md` 的说明另行配置与评估。

## 8. 局域网跨机测试（`--lan`，2026-12-22 新增）

默认演示仍只绑定 `127.0.0.1` 并使用 `*.localhost`。要让同网段另一台电脑访问：

```powershell
server/.venv/Scripts/python.exe simulation/run_demo.py --lan aop.lan --no-browser
```

- hub 与工作区网关改为监听 `0.0.0.0`；`HUB_PUBLIC_BASE_URL=http://aop.lan:8765`；工作区入口变为 `http://alice.aop.lan:3181/`、`http://bob.aop.lan:3181/`，启动时打印本机 LAN IP 和测试机 hosts 行（例如 `<本机LAN IP> aop.lan alice.aop.lan bob.aop.lan`）。
- **零配置替代（裸 IP / 端口直连）**：`--lan <本机LAN IP>`（或 Tailscale 组网 IP，如 `--lan 100.64.0.10`）会改用端口直连模式：控制台 `http://<本机LAN IP>:8765/web/`，用户工作区 `http://<本机LAN IP>:4100/`、`4101`…，**测试机无需 hosts、无需通配 DNS**；只需防火墙放行 `8765` 与工作区端口段（默认 `4100` 起，按用户数递增，所有实例启动时按创建顺序稳定重排）。`HUB_WORKSPACE_PORT_BASE=0` 即关闭该模式，回到子域名模式。
- 本机防火墙需以管理员身份放行 `8765,3181`：`netsh advfirewall firewall add rule name="AOP LAN Demo" dir=in action=allow protocol=TCP localport=8765,3181`。
- 要同时启用完整版 RAG：先启动 `lab/rag/service.py`（`AOP_RAG_HOST=127.0.0.1` 即可，hub 在本机访问），再设置 `HUB_KNOWLEDGE_RAG_MODE=hybrid`（或 `full`）、`HUB_KNOWLEDGE_RAG_URL=http://127.0.0.1:8790`（可写入 `simulation/.env`，`run_demo` 不会覆盖这两个键）。
- 验证思路：把 `*.aop.lan` 解析到本机 LAN IP（测试机 hosts、浏览器 `--host-resolver-rules` 或本地 DNS 均可），依次确认：登录 → `/api/v1/workspace` 返回 `alice.aop.lan:3181` → `/api/v1/workspace/launch` 票据 → 网关 303 并设置 `dsh-auth-*` Cookie → DSH Web 首页 200。
- 常见 401 原因：用控制台裸 IP 地址登录，而工作区是 `alice.aop.lan:3181`，两者不同站，303 跳转后 `SameSite=Strict` Cookie 不会带上（日志出现 `gateway.auth.rejected has_cookie=false`）。**请统一用 `http://aop.lan:8765/web/` 打开控制台**；需要零 DNS 的裸 IP 访问时改用上面的端口直连模式。
- 一键启动：直接双击 `simulation\lan_demo.cmd`（若设置了环境变量 `AOP_RAG_PYTHON` 指向 RAG 环境的 Python，会另开最小化窗口启动 RAG 服务），随后以 `--lan aop.lan --no-browser` 启动演示并把输出写到 `.runtime\logs\lan_demo.log`；保持窗口打开即可，关闭窗口即停止。
- 跨机排查字段：访问日志每条带 `host`（浏览器访问用的 Host）；网关上游返回 401/403 时另写一条 `gateway.auth.rejected`（`host`/`path`/`status`/`has_cookie`/`cookie_headers`，只记是否带了 Cookie，不记值）。`has_cookie=false` 表示浏览器没把 DSH 会话 Cookie 带回来（没存下或被 SameSite/隐私策略拦下），`true` 表示带了但被 DSH 拒绝（旧 Cookie/令牌不匹配）。
- 仅限家庭/实验网络明文 HTTP，不要暴露到公网；Cookie 未加 `Secure`，生产形态仍以 `docs/ubuntu-server.md` 的域名 + TLS 为准。
- DSH 前端会保持一条 `GET /plugins/events`（`text/event-stream`）长连接：网关对 SSE 走流式转发、不缓冲且不设读超时（`x-accel-buffering: no`）；修复前该请求 30 秒后被缓冲超时切成 502，DSH 的插件热更新事件流会报错重连。

## 9. 手机在外网/旅行时访问中枢与派发任务（组网建议，2026-12-24）

### 9.1 手机端能做什么、前提是什么

- 手机只需浏览器访问控制台 `/web/`（不需要在手机装 DSH 或插件）。登录后进入「自动化任务」页：选择目标设备（须在线且具备 `dsh.run` 能力、属于自己或为共享节点）、填写任务内容、点「派发 dsh.run」→ `POST /api/v1/tasks`（带 `Idempotency-Key`）。任务进中枢 SQLite 后由设备连接器下发到对应 DSH 执行；手机端可查看任务列表/详情/结果/错误、取消排队或执行中任务、在右上角「通知」铃铛查看完成/失败消息卡片。
- 任务执行在设备侧而非手机侧：关掉手机浏览器任务仍会继续，但控制台登录态保存在 `sessionStorage`，关闭标签页后回来需重新登录。若所有目标设备都离线/休眠，任务只会保持 `queued`，直到中枢超时回收标记失败（`hub/task_timeout.py`）。
- 移动端实测（2026-12-24，Playwright 390×844 手机视口 + 移动 UA）：登录 → 进入「自动化任务」→ 选择演示共享节点 → 填写内容 → 派发成功（toast「任务已派发」、列表新增任务），首页与任务页横向溢出均为 `0px`、无 `pageerror`/控制台错误；1280×800 桌面视口复核正常。同期修复移动端布局：限制 `.app-shell`/`.view` 网格列宽、导航条容器内横滚、表格容器内横滚并设最小宽度。

### 9.2 网络路径怎么选（按中枢部署位置）

| 中枢位置 | 手机在外如何访问 | 说明 |
| --- | --- | --- |
| 已备案公网云主机（生产形态） | 直接访问 `https://hub.<你的域名>/web/` | 最省心、原生支持 HTTPS + `Secure` Cookie，适合长期远程使用；若部署在中国大陆云主机，未完成 ICP 备案时 80/443 会被拦截，**备案通过并启用 HTTPS 后才可用** |
| 家里/办公室主机（无公网、无域名） | 个人组网 VPN 连回主机（优先 Tailscale / WireGuard / ZeroTier） | 见 9.3；首选端口直连模式（零 DNS 配置），把手机当成“回到局域网”的一台设备使用 |
| 有公网 IP 自建入口（非云主机） | 自制反代 + 泛域名解析 + 证书 | 家宽常无公网 IPv4 或 80/443 入站受限、IP 会变；国内绑定域名公网提供 80/443 需 ICP 备案；不熟悉网络时优先选云主机或组网 |

### 9.3 无公网条件下的组网建议

**Cookie 同站要求与两种入口形态**：DSH 会话 Cookie 为 `SameSite=Strict`，控制台与工作区必须同站。
- **端口直连模式（`--lan <组网IP>` / `HUB_WORKSPACE_PORT_BASE>0`）**：控制台 `http://100.x.y.z:8765/web/`，用户工作区 `http://100.x.y.z:4100/`…，同主机不同端口，天然同站；手机端把该 IP 当普通 HTTP 地址打开即可，**不需要任何 DNS/hosts**。
- **子域名模式（`--lan <域名>` / 默认）**：控制台 `http://aop.lan:8765/web/`，工作区 `http://alice.aop.lan:3181/`，必须满足 `aop.lan` 与 `alice.aop.lan` 等**所有子域**都解析到主机内网/组网 IP，且控制台必须用父域地址打开；此模式下不能直接敲裸 IP，否则跳转工作区跨站丢 Cookie，DSH 会报 `authentication required`。

推荐做法（按省心程度排序）：

1. **个人组网 + 端口直连模式（推荐，零客户端配置）**
   - 主机和手机各装 Tailscale（或 WireGuard/ZeroTier）登录同一网络，确认手机能直连主机组网 IP 的 `8765` 与工作区端口段（默认 `4100` 起，按用户数递增；`HUB_WORKSPACE_PORT_SPAN` 默认 200）。
   - 主机以裸 IP 启动：`run_demo.py --lan <主机组网IP> --no-browser`（如 `--lan 100.64.0.10`）；生产式启动则设 `HUB_WORKSPACE_PUBLIC_BASE_URL=http://<组网IP>:3181` 与 `HUB_WORKSPACE_PORT_BASE=4100`。
   - 手机浏览器直接打开 `http://<组网IP>:8765/web/`；新用户自动获得 `http://<组网IP>:4100/` 等独立端口入口，控制台与工作区同站（Cookie 正常），**不需要 hosts、不需要 split DNS、不依赖外网 DNS**。
   - 链路已被 Tailscale 的 WireGuard 加密，明文 HTTP 仅在加密隧道内传输；代价是每个用户占一个端口，防火墙需放行该端口段。
2. **Tailscale 个人组网 + 自建 DNS / split DNS（需要域名/HTTPS 时）**
   - 主机和手机各装 Tailscale 登录同一 tailnet（或 WireGuard/ZeroTier 组网），确认手机能直接访问主机组网 IP 的 `8765`、`3181` 端口。
   - 主机跑一个轻量 DNS（如 `dnsmasq`/CoreDNS，监听组网 IP），配置 `address=/aop.lan/<主机组网IP>`（即 `*.aop.lan` 均解析到该 IP）。
   - 在 Tailscale Admin → DNS → Nameservers 添加该 DNS 并启用 Split DNS（域名填 `aop.lan`，指向主机组网 IP）；开启/允许 MagicDNS 或本地 DNS 生效。Android/iOS 的 Tailscale 客户端会自动使用该解析。
   - 主机保持 `run_demo.py --lan aop.lan --no-browser`（或等价的生产式启动），防火墙放行组网接口上的 TCP `8765,3181`（仅 tailnet/组网网段，不建议对公网网卡开放）。
   - 手机浏览器打开 `http://aop.lan:8765/web/` 登录即可派发任务。链路本身已被 Tailscale 的 WireGuard 加密，明文 HTTP 仅在加密隧道内传输；若想再加一层 HTTPS，可在主机用 Caddy `tls internal`/`mkcert` 给 `*.aop.lan` 签内部证书，并在手机安装/信任根证书（iOS 需在“设置→通用→关于本机→证书信任设置”开启完全信任），工作区改为 `https://alice.aop.lan:3181/`。
3. **公共通配解析（无需自建 DNS，但依赖外网 DNS）**
   - 例如用 `sslip.io`/`nip.io` 把组网或内网 IP 编进域名：`--lan 100.x.y.z.sslip.io`，工作区变为 `http://alice.100.x.y.z.sslip.io:3181/`。手机能正常解析该域名且能直达主机 IP 时可用；缺点是把域名与 IP 暴露给公共 DNS，离线 DNS 不可用。
4. **iPhone 注意**：iOS 不支持修改 `hosts` 文件，因此不要给 iPhone 方案写“改 hosts”；组网场景优先用端口直连模式，需域名时用组网自带的 DNS/split DNS 或公共通配解析（Android 可改 hosts，但同样推荐端口直连或 DNS 方式统一管理）。
5. **不推荐直接把主机端口映射到公网**：家庭宽带常见无公网 IPv4 或 80/443 入站封锁、IP 会变；明文 HTTP 暴露控制台会被窃听密码/Token，且控制台没有 MFA。若要公网提供，至少需要备案域名 + HTTPS 反代（Caddy/Cloudflare Tunnel 等），并将来源限制为可信网络。
6. **内网穿透类工具（frp / ngrok / Cloudflare Tunnel）**：免费/随机单域名通常无法满足“每用户子域 + 同父域 Cookie”，如确需使用须自有域名、泛域名解析（如 `*.aop.lan.example.com` 对应各用户子域）和 TLS；Cloudflare Tunnel 可配通配子域，frp 需 `subdomain_host`/泛解析配合证书。配置不当会把管理面暴露给全网，非熟练用户优先选 1。

### 9.4 旅行远程使用安全清单

- 外网/公共 WiFi 下必须走 HTTPS（公网云主机）或组网加密封装（Tailscale/WireGuard）；不要在公共 WiFi 用裸 HTTP 登录控制台。
- 控制台当前只有密码登录（无 MFA、无设备白名单，有登录/找回/launch 滑动窗口限流）：管理员与成员都使用强密码，不与他人共享账号；重要环境建议只让手机经 VPN/组网访问，不把控制台直接暴露公网。
- 任务 `payload.prompt` 与结果会明文存中枢 SQLite（有应用层备份加密，但运行期数据库内不加密）：不要向任务写入密码、私钥、API Key 等敏感信息；导出/注销等敏感操作同样需登录后操作。
- 手机丢失：尽快在电脑上修改密码/由管理员处理账号与设备（撤销设备、轮换设备 Key），并检查审计日志；不要在公共设备上勾选/长期保留登录状态。
- 设备在线是任务能执行的前提：出门前确认家里/办公室执行主机已禁用睡眠或保持常开（`caffeinate` / 电源设置），连接器正常运行且在任务超时窗口内。
