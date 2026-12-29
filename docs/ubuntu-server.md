# SicFAN：Ubuntu Server 部署与 Linux 一体化评估

## 1. 是否应把整体整合进服务器 Linux

### 有必要整合的部分

| 部分 | 必要性 | 原因 |
|---|---|---|
| 协调中枢 API | 必须 | 提供独立于个人 PC 的统一入口 |
| 数据库与迁移 | 必须 | 会话、任务、权限需要持久化和可升级结构 |
| HTTPS/私有接入 | 必须 | 保护令牌与交流内容 |
| 自动启动、日志、健康检查 | 必须 | 长期运行的基本运维能力 |
| 备份与恢复演练 | 必须 | 十年使用不能依赖单块硬盘 |
| DeepSeek 服务端适配器 | 建议 | 避免每个终端保存 API 密钥，便于限额和审计 |
| 可选 DSH 扩展 worker | 按需 | 需要服务器侧原生插件、定时任务或批处理时增设备份隔离容器 |

### 没有必要整合的部分

| 部分 | 结论 | 原因 |
|---|---|---|
| DSH 执行器 | 不应并入中枢进程 | 需要时作为独立 worker 容器运行，不能共享中枢数据库或执行接口 |
| 手机/电脑的本地文件工具 | 不可能完全集中 | 实际数据与操作权限在终端 |
| 本地模型推理 | 不需要 | 已明确使用外部 API，无 GPU 需求 |
| PostgreSQL、Redis、Kubernetes | 当前不需要 | 4–6 人单节点没有相应规模需求 |

**总体判断：技术上可行，服务器端整合是必要的；但“把 DSH 和所有执行能力塞进中枢进程”不符合目标。** 最优边界是 Linux 服务化中枢，加上按需启用、隔离运行的 DSH worker；个人数据和终端自动化仍留在终端。

## 2. 推荐部署形态

- Ubuntu Server LTS，N150 或 N305，32GB 内存对本项目非常充足。
- Docker Compose 运行一个中枢容器；扩展 worker 使用独立容器、独立 volume。
- SQLite 数据放在独立 Docker volume，数据库不直接暴露网络端口。
- 中枢只监听主机回环地址 `127.0.0.1:8000`。
- 远程访问优先选择私有组网或受控 HTTPS 反向代理，不直接暴露 FastAPI。
- N150/N305 均有足够冗余；CPU 通常不是瓶颈，家庭上行、断电、磁盘和备份更值得关注。

### 2.1 可选服务器扩展 worker

只有在确有服务器插件需求时才启用：

1. 管理员通过 `POST /api/v1/devices` 创建 `shared: true`、`capabilities: ["dsh.run"]` 的工作节点，保存只显示一次的 `device_key`。
2. 在独立容器中固定 DSH 版本并安装 Node.js 24+；不要把它装进中枢镜像。
3. 为 worker 准备独立 `DSH_HOME`、独立 workspace 和专用 DeepSeek API Key。
4. 只安装已审核插件，并逐 profile 执行 `dsh plugin --profile headless add <来源>`；固定版本与来源。
5. worker 领取任务、ACK，再以 `dsh --profile headless --json` 执行；将最终回答写回任务结果。
6. 限制并发为 1–2，限制 CPU/内存，禁止挂载 Docker socket、中枢数据库或宿主机根目录。
7. 先在一次性 workspace 验证插件行为；不要默认允许任意 Shell、私有文件或不可信插件。

适用：文档处理、搜索、定时任务、Webhook、低风险 API/MCP 连接器。  
不适用：访问个人电脑文件、桌面自动化、需要浏览器交互、仅提供 UI 而必须公开 DSH Web 的插件。

项目已提供 `worker/`：固定 DSH `0.2.2-rc.3`、Node.js 24、以 `headless` profile 执行，不预装任何第三方插件。插件由管理员在持久化 `DSH_HOME` 中显式安装。

### 2.2 启用步骤

先完成中枢首次部署和管理员登录。用管理员访问令牌登记共享节点：

```bash
curl -sS -X POST http://127.0.0.1:8000/api/v1/devices \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"name":"Server DSH","platform":"linux","capabilities":["dsh.run"],"shared":true}'
```

响应中的 `id` 和 `device_key` 只用于 worker。复制配置：

```bash
cd /opt/dsh-hub/server
cp ../worker/.env.example ../worker/.env
chmod 600 ../worker/.env
```

填写 `HUB_DEVICE_ID`、`HUB_DEVICE_KEY` 和专用的 `DEEPSEEK_API_KEY`。worker 通过 Compose 内部网络访问 `http://hub:8000`，不需要向宿主机暴露新端口。

```bash
sudo docker compose -f compose.yaml -f compose.worker.yaml \
  --profile server-worker build dsh-worker
sudo docker compose -f compose.yaml -f compose.worker.yaml \
  --profile server-worker run --rm dsh-worker sh -lc 'dsh --profile headless --dump-default-config >/dev/null'
```

初始化完成后安装已审核插件，必须固定版本。以下示例只展示格式，不推荐任何具体插件：

```bash
sudo docker compose -f compose.yaml -f compose.worker.yaml \
  --profile server-worker run --rm \
  -e HUB_DEVICE_KEY= -e DEEPSEEK_API_KEY= \
  dsh-worker sh -lc \
  'dsh plugin --profile headless add @example/dsh-plugin@1.2.3'
```

启动：

```bash
sudo docker compose -f compose.yaml -f compose.worker.yaml \
  --profile server-worker up -d --wait
sudo docker compose -f compose.yaml -f compose.worker.yaml logs --tail=100 dsh-worker
```

派发带插件能力的任务，并关联一个会话：

```bash
curl -sS -X POST http://127.0.0.1:8000/api/v1/tasks \
  -H "Authorization: Bearer $MEMBER_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"device_id":"DEVICE_ID","conversation_id":"CONVERSATION_ID","kind":"dsh.run","payload":{"prompt":"处理这份工作区文档"}}'
```

成功结果会以 `assistant` 消息写回该会话。注意：

- 只支持 `headless` 能加载的插件；纯 UI 插件没有可见界面。
- 一个共享节点只运行一个 worker 副本，当前恢复策略会把重启前遗留的 `running` 任务判为失败，避免重复副作用。
- 首次上线应使用一次性 workspace，并验证文件访问、网络、Shell 和插件凭据边界。
- worker 只向 DSH 子进程传递模型变量和显式 `WORKER_ENV_ALLOWLIST`，不会传递 `HUB_DEVICE_KEY`；但插件仍能读取模型 Key 和白名单中的凭据。同一容器、同一 UID 的恶意进程理论上还能检查 `/proc`，因此这里依赖“可信插件”前提；更高安全要求应把 DSH 执行面再拆到独立容器或不同 UID。
- 安装插件可能执行 npm/Git 包的安装脚本。示例命令显式清空中枢设备密钥和模型 Key，但仍必须审查插件来源并固定版本。
- `/api/v1/conversations/{id}/reply` 仍直接调用 DeepSeek，不经过 DSH；需要插件时使用关联会话的 `dsh.run` 任务。

### 2.3 统一 Web 控制台

中枢部署完成后，浏览器访问 `http://<服务器>:8000/` 会跳转到 `/web/`。管理员和成员使用各自账号登录：

- 管理员：查看服务器统计、创建用户、登记共享节点、管理任务，并在“用户与工作区”中给每个用户绑定独立 DSH Web 地址。
- 成员：只能看到自己的工作区入口、自己的会话、设备和任务。
- 用户之间不能读取彼此的 DSH Web 地址；管理员维护入口（只填不含令牌的公开地址），DSH Web 本身由受控网关按一次性票据写入会话 Cookie。

### 2.4 每用户 DSH Web 与插件商店

部署目标：每位用户一个独立主机名，独立 `DSH_HOME`、独立 workspace，由中枢内的 supervisor 按需拉起该用户的 DSH Web 子进程：

```text
hub.example.com      -> 中枢 /web/ 控制台与 API（127.0.0.1:8000）
alice.example.com    -> 受控工作区网关（127.0.0.1:3080 -> Alice 的 DSH）
bob.example.com      -> 受控工作区网关（127.0.0.1:3080 -> Bob 的 DSH）
```

管理员在“用户与工作区”中只填写**公开入口 URL（不含令牌）**，例如 `https://alice.example.com/`。若粘贴旧格式 `https://…/?token=…`，系统会把令牌拆出并加密保存到 `workspace_instances.token_encrypted`，用户与管理员界面都不再展示原令牌。

用户在中枢控制台点击“打开工作区”：
1. 后端 `POST /api/v1/workspace/launch` 生成 30–60 秒、一次性、绑定用户/工作区/Host 的 `dsh_launch_*` 票据（库中只存 SHA-256）。
2. 浏览器打开 `https://alice.example.com/aop-launch?ticket=...`；网关原子消费票据，并按需启动该用户的 DSH 子进程（`supervisor` 动态分配仅监听 `127.0.0.1` 的本地端口）。
3. 服务器侧用启动令牌向内部 DSH 换取会话 Cookie，网关以 `303 /` 跳转并只在用户子域写入 DSH 会话 Cookie；地址栏、响应体、Location、日志和审计都不出现长期启动令牌。直接访问 `?token=` 返回 400。

运维要点：
- `HUB_DSH_HOME_ROOT`（如 `/dsh/home`）、`HUB_WORKSPACE_ROOT`（如 `/dsh/workspaces`）、`HUB_DSH_LOG_DIR`（如 `/dsh/logs`）必须持久化；每个用户使用 `<root>/<username>` 独立目录。
- 子进程环境只继承白名单变量，不传递 `HUB_*`、`NODE_OPTIONS`、`SSH_*`；只注入管理员默认模型或用户个人 Key/Base URL。
- 配置版本变化时逐个滚动重启过期实例；升级失败的实例自动用已应用配置快照回滚并暂停本轮后续升级，修复后由 `POST /api/v1/admin/dsh/rollout/resume` 继续；`GET /api/v1/admin/dsh/instances` 查看实例状态。
- 日志中 `token=` 会自动脱敏为 `token=***`，并按大小轮转（默认 5 MiB × 3）。
- 公开入口为 `https://` 时，网关给 DSH 会话 Cookie 追加 `Secure` 并返回 `Strict-Transport-Security`，同时向上游转发 `X-Forwarded-Proto: https`；本地 `http://<user>.localhost:3181/` 演示不加 `Secure`。
- 浏览器 Cookie 不按端口隔离：多个 DSH 实例若共用同一主机名、仅端口不同，会在同一浏览器中互相覆盖登录 Cookie；**必须使用独立主机名**。
- 每个实例仅通过反向代理或私有组网提供入站访问，不直接向公网暴露 DSH 监听端口；实例需要出站 HTTPS 访问 npm、Git 托管和用户添加的插件索引。
- 项目工作区由中枢在 `<HUB_WORKSPACE_ROOT>/<username>/projects/` 下自动分配；中枢侧的真实 Shell 与受控项目终端已移除，不再需要 `bubblewrap`/`deploy/bwrap.apparmor` 或 `HUB_TERMINAL_*` 配置。脚本与分析任务改由配对绑定的终端设备通过 `shell.exec` 任务在本机执行，stdout / stderr、退出码与产出文件回传中枢（项目 `artifacts/<任务ID>/`），中枢只做校验、排队与记录。

**插件商店的实际情况：** DSH 当前并不内置一个固定“官方商店”索引；插件页原生支持添加 HTTP(S) 索引源，并安装索引中的 npm 或 Git 插件；插件安装在各自实例的 profile 中，升级 DSH 前先在小号实例验证兼容性。中枢不代理索引或插件下载，出站网络必须由 DSH 实例直接可达。纯 UI 插件只在 `web` profile 中有意义，这和直接运行 DSH 完全一致。

`worker/Dockerfile.web` 仍保留为“每个用户一个独立 DSH Web 容器”的试验/备用基础镜像（`DSH_HOME=/dsh-home`、`DSH_PUBLIC_URL`、`DSH_PUBLIC_HOST` 环境变量，`dsh web --host <容器IP> --port 3080`）；它当前不受中枢 supervisor 调度，也不会被一次性票据自动拉起，使用前需要自行接好入口与认证，不能把容器日志里的带令牌地址直接绑定给受管网关。

### 2.5 反向代理 HTTPS 与 Compose 生产编排

仓库提供以下生产配置（Nginx 模板已用 Nginx 1.26.3 + 自签证书在标准 443 实测；Caddy 模板见下；Docker Compose 单机编排已在本机 Docker Desktop 实测，见下文）：

- `deploy/Caddyfile.example`：自动申请证书；`hub.example.com -> 127.0.0.1:8000`，每个用户一个站点块 `alice.example.com -> 127.0.0.1:3080`；保留 `Host`、传递 `X-Forwarded-Proto/Host`、支持 WebSocket、返回 HSTS。同构配置已用 Caddy 2.6.2（Ubuntu 24.04 包）+ `tls internal` 在验收机实测：HTTP→HTTPS 308、Hub `/readyz` 200 + HSTS + 隐藏 `Server`、工作区 303 + `Secure` Cookie、根页 200、重放 401、`?token=` 400、真实 Chrome 页面级 `wss://` 101（`BROWSER_CADDY_TLS_WS_OK`）；**真实公网域名 + ACME 证书签发仍未实机验证**。
- `deploy/nginx-aop.conf.example`：等价的 Nginx 配置（`map $http_upgrade $connection_upgrade`、`proxy_http_version 1.1`、`Host $host`、`X-Forwarded-Proto $scheme`、长连接超时）；已按同构配置实机验证 303 + `Secure` Cookie + HSTS + 根页 200 + 重放 401 + `?token=` 400 + 真实 Chrome `wss://` 101（本地验证）。
- `server/Dockerfile.dsh` + `server/compose.prod.yaml`：单容器运行 Hub API、内嵌受控网关与每用户 DSH supervisor；镜像基于单个 `python:3.13-slim-bookworm`，Node.js `24.22.3` 从 nodejs.org 官方 tarball 下载并校验 `SHASUMS256.txt`，再全局安装 `@deepseek-ai/dsh@0.2.2-rc.3` 与 `pnpm@11.28.5`；`hub_data`、`dsh_home`、`dsh_workspace`、`dsh_logs` 各自独立 volume；`8000` 与 `3080` 只发布到宿主机 `127.0.0.1`；容器 `read_only: true`、`cap_drop: ALL`、`no-new-privileges`、非 root UID `10001`；`server/.dockerignore` 排除 `.env`、`.venv` 等（镜像内不含 `.env`）。

Compose 生产部署示例：

```bash
cd /opt/dsh-hub/server
cp .env.example .env
# 必填：HUB_JWT_SECRET、HUB_CREDENTIAL_ENCRYPTION_KEY、HUB_BACKUP_ENCRYPTION_KEY、
#       HUB_BOOTSTRAP_TOKEN、HUB_PUBLIC_BASE_URL=https://hub.example.com、SMTP（可选）
chmod 600 .env
sudo docker compose -f compose.prod.yaml build
sudo docker compose -f compose.prod.yaml up -d --wait
sudo docker compose -f compose.prod.yaml ps
```

反向代理（以 Caddy 为例）：

```bash
sudo cp deploy/Caddyfile.example /etc/caddy/Caddyfile   # 按实际域名/邮箱/用户主机名修改
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

部署后：
1. DNS 把 `hub.example.com` 与每个 `alice.example.com` 指向服务器，防火墙只放行 80/443（以及实际 SSH 端口）。
2. 首次初始化管理员后，在“用户与工作区”为每个用户绑定 `https://<username>.example.com/`（不含令牌）。
3. 用浏览器打开控制台，点击“打开工作区”验证 303 跳转、DSH 页面加载、刷新后仍保持登录，并验证 WebSocket 功能。
4. 不要把 `3080` 直接发布到 `0.0.0.0` 或写入 UFW 放行规则；若反向代理也运行在 Compose 内，可共用内部网络访问 `hub:3080`，但同样不得向公网发布。

部署注意事项（Compose 实测发现）：

1. **镜像构建网络**：需要能访问 `nodejs.org` 与 `registry.npmjs.org`（或配置 npm registry 镜像）。若 Docker Hub 直连超时，可先从可达镜像站拉取 `python:3.13-slim-bookworm` 并 `docker tag` 为官方名，再执行 `build`；镜像目前按 `linux/amd64` 构建（Node tarball 为 `linux-x64`）。
2. **`/tmp` 必须可执行**：DSH 的原生插件加载器会把 `.node` 文件物化到 `TMPDIR`（默认 `/tmp`）后 `dlopen`。Docker 的 tmpfs 默认带 `noexec`，会报 `failed to map segment from shared object` 并导致 `/aop-launch` 返回 503。`compose.prod.yaml` 已显式设置 `/tmp:rw,exec,nosuid,nodev,size=512m,mode=1777`（仍有 `no-new-privileges` + `cap_drop: ALL` 兜底）。
3. **持久化与重启**：`docker compose -f compose.prod.yaml down` 后再 `up -d --wait`（不带 `-v`）会保留用户、绑定、模型配置与 `DSH_HOME`/workspace；`desired_state=running` 的实例在容器启动时由 supervisor 自动恢复并健康检查，`token_version` 会随重启递增。
4. 本地/验证用 `.env` 含随机密钥，权限应为 `600` 且不得提交到仓库或复制进镜像。

实测记录（2026-12-21，Windows 11 + Docker Desktop 4.103.0 / Engine 29.10.2，linux/amd64）：`build` 成功（`server-hub:latest`，Node `v24.22.3`、npm `11.19.1`、UID `10001`）；`up -d --wait` 容器 `Up (healthy)`；全新栈 bootstrap → 创建用户 alice → 设置假模型 Key → 绑定 `http://alice.localhost:3080/` → launch 200 → `/aop-launch` 303（首次冷启动约 2.8s）+ `dsh-auth-...; HttpOnly; SameSite=Strict`（HTTP 无 `Secure`）→ 根页 200（41,184B）→ 重放 401 → `?token=` 400 → 实例 running/healthy → 日志 `token=***` → 真实 DSH WebSocket `/api/remote.mux` 经网关握手 HTTP 101 → 管理 API stop 200 → 清除假 Key；`down`/`up` 保留 volume 后数据保留、实例自动恢复、再次 launch/根页/WS 通过；测试栈已 `down -v` 清理。

说明：Compose 单机编排与上述全链路已在本机 Docker Desktop（HTTP + Host 头）实测通过；**Nginx 反代同构模板已用 Nginx 1.26.3 + 自签证书在 443 实测通过**（Secure Cookie、HSTS、真实 Chrome 页面级 `wss://` 101）；**真实公网域名 + 受信任 CA 证书（Let's Encrypt 等）与 Caddy 实机反代仍未验证**，也未在真实公网服务器上做 Compose 验收。


### 2.6 邀请注册与密码找回

系统不开放匿名注册。完整链路是：

1. 管理员在 Web 控制台“用户管理 → 邀请注册”填写邮箱、角色和有效期。
2. 首次创建管理员时必须填写并验证 SMTP 授权（主机/端口/账号/授权码/发件人），并可选填公网域名；公网域名会通过服务器回源 `https://<域名>/api/v1/bootstrap/status` 校验，通过后所有邀请/恢复链接以它为基础，未填则后续在控制台按组网候选基址生成链接自行转发。
3. 邀请链接一次性使用并绑定该邮箱；SMTP 就绪后自动发送，否则只显示一次，由管理员通过可信渠道交付。
4. 用户打开链接，自行设置用户名、显示名称和至少 12 位密码，成功后自动登录。
5. 忘记密码时，用户可在登录页提交绑定邮箱；SMTP 正常时收到 30 分钟一次性链接。
6. 没有 SMTP 或用户未收到邮件时，管理员在用户表中生成一次性恢复链接，安全转交用户。
7. 密码重置成功后，该账号全部刷新令牌被撤销，旧访问 JWT 也因版本递增立即失效。

SMTP 配置示例：

```dotenv
HUB_PUBLIC_BASE_URL=https://hub.example.com
# 可选：新用户自动绑定 https://<username>.example.com/ 真实工作区
HUB_WORKSPACE_PUBLIC_BASE_URL=https://example.com
HUB_SMTP_HOST=smtp.example.com
HUB_SMTP_PORT=587
HUB_SMTP_USERNAME=hub@example.com
HUB_SMTP_PASSWORD=replace-with-smtp-password
HUB_SMTP_FROM="AOP Hub <hub@example.com>"
HUB_SMTP_STARTTLS=true
HUB_SMTP_SSL=false
```

- 使用 465 端口时通常设 `HUB_SMTP_SSL=true`、`HUB_SMTP_STARTTLS=false`。
- `HUB_PUBLIC_BASE_URL` 必须是用户浏览器实际访问的 HTTPS 根；反代后依赖请求 Host 可能生成错误链接。
- 服务器需要能出站访问 SMTP 端口；家庭网络若封禁 25/587，应使用邮件服务商允许的提交端口。
- 首次配置后，用自己的邮箱创建一条邀请做投递测试，再开放给成员。
- 邮件发送是同步的，超时上限 15 秒。4–6 人规模可以接受；未来大项目应改为后台队列。
- SMTP 密码、邀请令牌和恢复链接都不能出现在日志、监控或公开文档中。

管理员默认模型 Key 需要额外配置稳定的加密密钥：

```dotenv
HUB_JWT_SECRET=replace-with-at-least-32-random-characters
HUB_BOOTSTRAP_TOKEN=replace-with-at-least-32-random-bootstrap-characters
HUB_CREDENTIAL_ENCRYPTION_KEY=replace-with-at-least-32-random-encryption-characters
HUB_DSH_HOME_ROOT=/dsh-homes
HUB_WORKSPACE_ROOT=/workspaces
HUB_LIFECYCLE_WORKER_ENABLED=true
```

`HUB_CREDENTIAL_ENCRYPTION_KEY` 丢失后，数据库中已保存的默认模型 Key 无法解密，只能由管理员重新录入。`HUB_DSH_HOME_ROOT` 必须挂载为 AOP 可写、并与对应用户 DSH 实例共享的目录；跨主机部署应通过工作区代理写入，不能假设 AOP 能访问远端文件。

管理员直接创建用户后，务必补绑邮箱，否则用户只能依赖管理员生成恢复链接。管理员修改邮箱会标记为已验证；邀请注册同样以“管理员授权邮箱”作为注册验证。

## 3. 首次部署

以下命令在服务器项目目录执行。Docker Engine 与 Compose 插件应先按 Docker 的 Ubuntu 官方文档安装。

```bash
cd /opt/dsh-hub/server
cp .env.example .env
openssl rand -base64 48
```

把生成的随机值填入 `.env` 的 `HUB_JWT_SECRET`，至少 32 个字符；按需填写 `HUB_DEEPSEEK_API_KEY`。不要将 `.env` 提交到 Git。

```bash
chmod 600 .env
sudo docker compose build
sudo docker compose up -d --wait
sudo docker compose ps
sudo docker compose logs --tail=100 hub
```

服务启动时会先执行 Alembic 数据库迁移。首次部署必须先配置一次性初始化令牌：

```dotenv
HUB_BOOTSTRAP_TOKEN=replace-with-a-separate-long-random-value
```

浏览器打开 `http://<服务器>:8000/`，系统会进入首次初始化向导。用该令牌创建唯一管理员，随后可选择邀请第一位用户或跳过。初始化令牌只在首次创建管理员时使用；创建成功后，即使令牌仍留在环境变量中，第二个管理员也会被数据库和 API 拒绝。

没有浏览器时仍可使用兼容 CLI：

```bash
sudo docker compose exec hub aop create-admin \
  --username admin \
  --display-name "管理员"
```

旧命令 `dsh-hub` 作为兼容别名保留。管理员登录后通过 `POST /api/v1/users` 创建其他成员，或生成邀请让成员自行注册，不开放匿名注册。

如果唯一管理员丢失密码，只能在服务器本机执行离线恢复，不能通过公网接口提升权限：

```bash
sudo docker compose exec hub aop recover-admin --username admin
```

命令会交互式读取新密码，撤销该管理员全部刷新令牌并递增 `token_version`，旧访问令牌立即失效。

本机验证：

```bash
curl -fsS http://127.0.0.1:8000/readyz
curl -fsS http://127.0.0.1:8000/openapi.json > /dev/null
```

浏览器打开 `http://<服务器>:8000/`，会进入 `/web/` 登录页。管理员登录后可创建成员、登记节点并维护每人的独立 DSH Web 入口；成员只看到自己的工作区入口、会话、设备和任务。

## 4. UFW 配置顺序

在远程服务器上，错误配置可能立即切断 SSH。应先放行实际使用的 SSH 端口，再启用防火墙：

```bash
sudo ufw allow OpenSSH
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw enable
sudo ufw status verbose
```

由于 Compose 将端口绑定到 `127.0.0.1`，无需执行 `ufw allow 8000`。如果使用公网反向代理，只开放明确的 80/443；如果全部通过私有组网访问，则根据组网接口和管理需求设置更严格规则。

## 5. 对外接入顺序

1. 先只在服务器本机完成健康检查和 API 测试。
2. 再在局域网或私有组网内验证一个客户端。
3. 最后开启远程接入，并确认 TLS、访问控制和日志中没有秘密。
4. 不要一开始就进行公网端口映射。

Tailscale 等私有组网能减少公网暴露，但 4–6 人使用前应核对其当时的账号、设备和 ACL 条款；若条款不合适，可选择自建 WireGuard 或有域名与 HTTPS 的反向代理。任何方案都不能替代备份与系统更新。

## 6. 备份与静态加密

### 6.1 加密全量备份（推荐）

生产使用 `aop backup --full --encrypt`：先通过 SQLite 在线 backup API 生成一致性快照，再把 `DSH_HOME`、每用户 workspace、`HUB_*` 环境变量快照和部署 `.env` 打包为 tar.gz，并用 AES-256-GCM 分块加密（密钥派生自专用 `HUB_BACKUP_ENCRYPTION_KEY`，与凭据加密密钥分离）。输出文件不含明文；需要将 `HUB_BACKUP_ENCRYPTION_KEY` 的离线副本与备份分开保管，否则无法恢复。

```bash
cd /opt/dsh-hub/server
# .env 需已设置 HUB_BACKUP_ENCRYPTION_KEY（至少 32 字符），并备份密钥离线副本
sudo docker compose exec hub aop backup --full --encrypt \
  --output /data/backups/aop-full-$(date -u +%F).tar.gz.enc
```

本地/宿主机运行时可用 `--env-file /path/to/.env` 把部署文件一并加密进备份（容器内 `.env` 由 Compose 注入为环境变量，已进入 `config/environment.json` 快照）。

检查与隔离恢复（恢复到空目录，不直接覆盖线上数据）：

```bash
sudo docker compose exec hub aop inspect-backup \
  --input /data/backups/aop-full-2026-12-21.tar.gz.enc --encrypted
sudo docker compose exec hub aop restore-backup \
  --input /data/backups/aop-full-2026-12-21.tar.gz.enc \
  --target-dir /data/restore-check --encrypted
```

恢复包内容：`db/hub.db`、`dsh_home/`、`workspace/`、`config/environment.json`、可选 `config/aop.env` 与 `manifest.json`；恢复时校验 manifest 中的数据库 SHA-256、文件数与字节数。按 §20.3 的顺序先恢复配置与密钥，再启动服务并抽查登录、工作区与任务。

### 6.2 仅数据库备份（兼容命令）

```bash
cd /opt/dsh-hub/server
sudo docker compose exec hub aop backup \
  --output /data/backups/hub-manual.db
# 或加密单库备份：
sudo docker compose exec hub aop backup --encrypt \
  --output /data/backups/hub-manual.db.enc
```

加密单库可用 `aop decrypt-backup --input ... --output ...` 解密；需要 `HUB_BACKUP_ENCRYPTION_KEY`。

备份文件位于 `hub_data` volume 的 `/data/backups/`。还必须将备份复制到另一物理位置；同一块硬盘上的备份不能防磁盘损坏或误删。

### 6.3 每日加密全量备份（systemd 主机部署）

`deploy/aop-backup-full.sh` 是 systemd 主机部署（非 Compose）的每日加密全量备份脚本：从 `/etc/aop.env` 读取密钥（要求 `HUB_BACKUP_ENCRYPTION_KEY` 已设置），执行 `aop backup --full --encrypt --env-file /etc/aop.env`，再用 `aop inspect-backup --encrypted` 校验归档可打开，可选通过 `AOP_BACKUP_REMOTE`（rsync/scp 目标，如 `backup@host:/srv/aop-backups`）复制到异地，最后按 `AOP_BACKUP_KEEP_DAYS`（默认 14 天）清理旧归档。Compose 部署可在容器内执行同一命令并同样用 `inspect-backup` 校验。仓库提供 `deploy/aop-backup-full.service` 与 `deploy/aop-backup-full.timer`（每日 03:45 UTC，`Persistent=true`，`RandomizedDelaySec=5min`），服务以 root 运行以便读取 `0600` 的 `/etc/aop.env`；可选 drop-in `/etc/aop-backup-full.env` 覆盖 `AOP_BACKUP_*`。

`deploy/aop-pre-release-backup.sh` 是发布前自动备份脚本：`scripts/ubuntu_release.py deploy` 会在改动任何 release/数据库之前自动上传并安装到 `/usr/local/bin/aop-pre-release-backup` 后以 root 执行——先触发一次 `aop-backup-full.service` 并确认产出新归档，再以 `aop` 用户（`runuser --preserve-environment`）执行 `aop backup --output` 生成 `/var/backups/aop/hub-pre-alembic-<UTC>.db`，用 `mode=ro&immutable=1` 只读校验 `integrity_check=ok` 并打印 `PRE_RELEASE_BACKUP_OK snapshot=... archive=... alembic=... integrity=ok users=...`；任一步失败都会以非零退出，发布在 `pip install`/`alembic` 之前中止，不改动线上任何内容。默认保留最近 10 份快照（`AOP_PRE_RELEASE_KEEP`）；`--skip-backup` 仅作应急。手动补做：`sudo /usr/local/bin/aop-pre-release-backup`（或 `sudo bash deploy/aop-pre-release-backup.sh`）。备份成功后若发布任一步失败，`ubuntu_release.py` 会自动回滚：需要时停服务并用该快照覆盖 `/var/lib/aop/hub.db`（失败库及 `-wal/-shm` 保留为 `hub.db.failed-<UTC>`、校验 `alembic_version`/`integrity_check`/用户数）、重装上一版 editable 包、切回旧 `current`、重启并校验 `/readyz` 与 `systemctl is-active`，成功输出 `ROLLBACK_OK previous=... restored=db`（恢复快照会丢失快照之后的写入）；无法完整回滚（或 `--skip-backup` 无快照）时输出 `ROLLBACK_INCOMPLETE` 并列出失败原因，按第 7 节回滚步骤人工处理。

```bash
sudo install -m 0755 deploy/aop-backup-full.sh /usr/local/bin/aop-backup-full
sudo install -m 0644 deploy/aop-backup-full.service deploy/aop-backup-full.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now aop-backup-full.timer
sudo systemctl start aop-backup-full.service && sudo journalctl -u aop-backup-full.service -n 20 --no-pager
systemctl list-timers --all | grep aop-backup
sudo ls -l /var/backups/aop/aop-full-*.tar.gz.enc
```

测试环境实测（2026-12-21）：安装并启用 timer（下次触发 03:47 UTC），`systemctl start aop-backup-full.service` 成功（`Result=success`、`ExecMainStatus=0`），产出 `/var/backups/aop/aop-full-20261221T145153Z.tar.gz.enc`（96,539B、`0600 root:root`）；`AOP_BACKUP_REMOTE=/tmp/aop-remote` 本地目录模拟异地副本成功（两端各一份 96,540B 归档）。

异地副本落地建议：云对象存储用 `rclone copy` 包装，或另一台机器用 `AOP_BACKUP_REMOTE=backup@host:/srv/aop-backups`（预先配置 SSH key 免密、目标目录已存在）；离线副本建议定期 `rsync` 到移动硬盘并断开保存。

### 6.4 备份密钥离线托管与轮换

`HUB_BACKUP_ENCRYPTION_KEY` 是恢复加密备份的唯一凭据：**丢失即无法恢复**，与备份文件放在同一台服务器上也失去加密意义。要求：

1. 用 `openssl rand -base64 48` 生成，只放入 `/etc/aop.env`（权限 `600`）或 Compose `.env`，不进入仓库与镜像。
2. 在离线介质 / 密码管理器保存至少两份副本（与服务器分离），记录创建日期与对应备份文件名前缀。
3. 轮换步骤（不产生明文临时文件）：
   ```bash
   # 1) 备份 /etc/aop.env；把旧密钥暂存为 HUB_BACKUP_ENCRYPTION_KEY_OLD，新密钥写入 HUB_BACKUP_ENCRYPTION_KEY
   # 2) 逐个把旧归档重加密到新文件（输出 *.new.enc，旧文件保留到验证通过）
   sudo -u aop env $(grep -v '^#' /etc/aop.env | xargs) \
     /opt/aop/venv/bin/aop rotate-backup-key \
     --input /var/backups/aop/aop-full-<old>.tar.gz.enc \
     --output /var/backups/aop/aop-full-<old>.new.enc
   # 3) 用新密钥验证：inspect-backup / restore-backup 通过后才删除旧归档与旧密钥
   sudo -u aop env $(grep -v '^#' /etc/aop.env | xargs) \
     /opt/aop/venv/bin/aop inspect-backup --encrypted --input /var/backups/aop/aop-full-<old>.new.enc
   # 4) 从 /etc/aop.env 移除 HUB_BACKUP_ENCRYPTION_KEY_OLD，重启 aop 并对新归档做一次隔离恢复演练
   ```
   `rotate-backup-key` 以流式方式用旧密钥解密、新密钥重新加密（新 salt、保留分块大小），旧密钥错误或归档被篡改时不会写出输出文件；`-OLD` 为空字符串按未配置处理。空密钥、旧密钥等于新密钥会拒绝执行。
4. 轮换完成后，把新密钥副本更新到离线介质；旧密钥在旧归档删除并过期后再销毁。

### 6.5 磁盘/卷级静态加密

应用层加密只保护备份与凭据字段；**SQLite 主库、`DSH_HOME` 与 workspace 明文落盘，服务器 root / 物理磁盘持有者仍可读取**。因此生产主机还需要部署层静态加密：

- 首选：LUKS/dm-crypt 加密数据盘或独立分区（`/var/lib/aop`、`/var/backups/aop`），用密码短语或 TPM 解锁，挂载点写入 `/etc/fstab`；`/etc/aop.env` 同样位于加密盘或权限 `600`。
- 云主机：启用云盘加密（KMS）并确认快照同样加密。
- 校验：`deploy/check-disk-encryption.sh` 是只读预检，输出各数据路径的挂载源与是否 dm-crypt/LUKS；在测试环境（单一根分区 `ext4`，无 LUKS 设备）结果为 `encrypted=unknown`，即**未做磁盘加密**。脚本对云盘加密可能无法识别，应结合云控制台确认。
- 注意：磁盘加密不替代备份加密与离线副本；解锁密钥丢失同样会造成数据不可恢复。

### 6.6 保留策略与演练

- 备份已做应用层加密；**磁盘/卷级静态加密仍需部署层完成**（例如 LUKS/dm-crypt 加密数据盘或云盘加密），AOP 应用不会加密 SQLite 主库与 `DSH_HOME` 文件本身；服务器 root 仍可读取运行中的数据。
- 建议至少：每日自动在线备份（并加密）；每周复制到另一台设备；定期保留离线副本；每季度在隔离目录做恢复演练；升级前先备份，再执行迁移。
- 保留周期应与用户数据删除政策一致（备份中的用户数据同样需要过期清理）。

## 7. 更新与回滚

> systemd 单机部署（`/opt/aop`）的发布前自动备份（`deploy/aop-pre-release-backup.sh`，已接入 `ubuntu_release.py deploy`）、Alembic 升级、迁移后校验与失败回滚由 `scripts/ubuntu_release.py` 串联执行；备份与密钥托管见第 6 节。

```bash
cd /opt/dsh-hub/server
sudo docker compose exec hub aop backup --output /data/backups/pre-upgrade.db
sudo docker compose build
sudo docker compose up -d --wait
sudo docker compose ps
```

数据库回滚不能仅靠恢复旧容器镜像：若新版已经迁移数据结构，应同时恢复与旧版本匹配的数据库备份。因此备份应记录应用版本和迁移版本。

## 8. 资源与可用性重点

- 使用 SSD，并监控 SMART 与剩余空间。
- 迷你主机和路由器可配小型 UPS，设置安全关机。
- 若家庭宽带无公网地址，优先私有组网或受控隧道，不随意暴露端口。
- 家庭自建仍会有停电、断网和硬件故障；它满足“不依赖个人 PC”，但不等同于高可用云服务。
- 对十年预算而言，备用 SSD/电源、硬盘更换、电费和可靠备份应纳入成本，不能只计算主机购买价。

## 9. 上线日检查清单（租到服务器后）

适用：单台云服务器（2C4G 起，Ubuntu 24.04 LTS），面向 4–6 人使用。按顺序执行，每步可回退。

1. **基础准备**
   - 记录公网 IP；配置 SSH 密钥登录、禁用密码登录；`ufw allow OpenSSH` → `default deny incoming` → `ufw allow 80,443/tcp` → `ufw enable`。
   - 创建 `aop` 用户（`sudo` 权限）并把项目放到 `/opt/dsh-hub`（Compose 路径）或 `/opt/aop`（systemd 路径）。
   - 生成密钥（全部 ≥32 字符，单独保存离线副本）：`HUB_JWT_SECRET`、`HUB_CREDENTIAL_ENCRYPTION_KEY`、`HUB_BACKUP_ENCRYPTION_KEY`、`HUB_BOOTSTRAP_TOKEN`；写入 `.env` 或 `/etc/aop.env`，`chmod 600`。
   - 时区/时间同步：`timedatectl set-timezone Asia/Shanghai`，确认 NTP 正常（票据 30–60 秒过期，时钟漂移会导致 303 失败）。
2. **域名与证书**
   - 为 `hub.example.com` 与每个用户 `alice.example.com` 添加 A/AAAA 记录指向服务器公网 IP（泛解析 `*.example.com` 更省事）。
   - 国内主机：先在云厂商完成 **ICP 备案**（域名实名 + 服务器备案服务号），否则 80/443 会被拦截；香港/新加坡节点无需备案。
   - 反代：`sudo apt-get install -y caddy`，把 `deploy/Caddyfile.example` 改为实际域名/邮箱后放到 `/etc/caddy/Caddyfile`，`sudo caddy validate --config /etc/caddy/Caddyfile` → `sudo systemctl reload caddy`。Caddy 自动签发 Let's Encrypt 证书（每个用户一个子域；用户很多时改用 DNS-01 通配符 `*.example.com`，需 Caddy DNS 插件或 acme.sh）。
3. **部署应用**
   - 优先 Docker Compose：按 §2.5 配置 `server/.env`，`docker compose -f compose.prod.yaml up -d --wait`；镜像可在本地构建后推到镜像仓库，服务器只 pull（2C4G 也够；直接在服务器 build 建议 4C8G）。注意 `compose.prod.yaml` 的 `tmpfs /tmp` 必须带 `exec`。
   - 或 systemd：按 §3 安装 Python 3.12+ venv、Node 24、DSH，依赖见 `server/pyproject.toml`；`alembic upgrade head`；配置 `/etc/aop.env`（含 `HUB_DSH_*`、`HUB_DSH_GATEWAY_ENABLED=true`、`HUB_DSH_GATEWAY_HOST=127.0.0.1`、`HUB_DSH_GATEWAY_PORT=3080`）与 systemd 单元（`ExecStart=uvicorn hub.main:app --host 127.0.0.1 --port 8000`，由 Caddy 反代）。
   - 首次打开 `https://hub.example.com/` 完成初始化向导（`HUB_BOOTSTRAP_TOKEN`），创建管理员与用户；设置 `HUB_WORKSPACE_PUBLIC_BASE_URL=https://example.com` 后，新创建的成员会自动绑定 `https://<user>.example.com/`（仍可在“用户与工作区”手工改绑外部 DSH）；不设置该变量时保持手工绑定。
4. **上线前自检**（在任意能访问域名的机器上，或服务器本机）
   ```bash
   python scripts/prod_preflight.py \
     --hub hub.example.com \
     --workspace alice.example.com --workspace bob.example.com
   ```
   全部 `PASS` 才算就绪；它检查 DNS、80/443、TLS 证书链/到期/SAN、HTTP→HTTPS 重定向、Hub `/readyz`、HSTS、Server 头隐藏、未认证工作区首页不泄露 DSH/令牌、`/aop-launch?token=` 与无票据请求返回 400。可用 `--cacert`/`--resolve` 测内部 CA 或联调环境；`--min-cert-days` 调整到期阈值（默认 14 天）。
5. **浏览器实测**
   - 登录 `https://hub.example.com/` → 点击“打开工作区” → 应跳 `https://<user>.example.com/` 且地址栏无 ticket；刷新仍保持登录；确认页面 WebSocket 正常。
   - 开发者工具确认 `dsh-auth-*` Cookie 为 `Secure; HttpOnly; SameSite=Strict`，`document.cookie` 看不到它。
6. **备份与恢复**
   - 配置 `aop-backup-full.timer`（§6.3）+ `AOP_BACKUP_REMOTE` 异地副本（或定期同步离线副本）；确认 `HUB_BACKUP_ENCRYPTION_KEY` 已在离线介质保存两份。
   - 上线后立刻做一次隔离恢复演练：`aop inspect-backup` + `aop restore-backup --target-dir /tmp/restore-check --encrypted`。
7. **数据保护提醒**
   - 云主机 root 可读磁盘：按 §6.5 启用云盘加密或在租机时选加密卷；至少把备份密钥离线、备份异地、定期恢复演练。
   - 记录 server 基线：`uname -a`、`docker version`、release commit/文件清单，方便回滚。
