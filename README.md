# SicFAN

SicFAN（技术代号 AOP）—— 面向自托管多用户终端 AI 助手的身份、权限、工作区入口、任务与编排中枢。

> 本项目为独立第三方开源项目，与 DeepSeek 官方无关。SicFAN 通过进程边界集成 DeepSeek Harness（DSH），不包含其源码；DSH 遵循其自身许可证与条款。

SicFAN 围绕 **DeepSeek Harness（DSH）** 构建，默认兼容版本 `0.2.2-rc.3`（Node `24.22.3`）。版本清单见 [`compat/dsh-matrix.json`](compat/dsh-matrix.json)，契约面与升级流程见 [`docs/dsh-compat.md`](docs/dsh-compat.md)。

## 核心架构原则

- **DSH Web 是唯一对话与工作区 UI**：SicFAN 不提供第二套聊天界面，也不复制 DSH 会话数据。跨端消息卡片仅用于同步任务/导出等系统事件状态。
- **Python 中枢只管编排与治理**：负责身份认证、RBAC/角色策略、工作区入口票据与反向代理网关、任务派发、配额、审计、备份与插件供应链准入；终端工作由 DSH 进程执行。
- **每用户独立运行时**：每个用户拥有独立的 DSH Web 进程、独立 `DSH_HOME` 与独立 workspace，不共享单用户令牌。
- **密钥最小留存**：个人模型 API Key 由用户配置后写入其独立 `DSH_HOME/.credentials.yaml`（DSH 热加载），SicFAN 数据库不存个人模型 Key；管理员默认 Key 使用派生密钥加密存储。

```text
浏览器 ──HTTPS──> Caddy / Nginx ──> SicFAN Hub (FastAPI, :8787 或回环端口)
                                      │  ├─ 认证 / 邀请 / 注销与导出 / 角色策略
                                      │  ├─ /aop-launch 一次性票据 SSO + 内嵌工作区网关 (:3080)
                                      │  ├─ 任务队列 / 设备协议 / 跨端消息卡片
                                      │  └─ 插件供应链治理（签名/白名单，中枢不执行插件）
                                      └──> Supervisor ──> 每用户独立 DSH Web + DSH_HOME
设备连接器 (aop-dsh-terminal 插件) ──X-Device-Key / Device JWT──> 领取并执行 dsh.run / shell.exec 任务
```

## 功能概览

| 模块 | 说明 |
| --- | --- |
| 身份与初始化 | 首次启动 `setup_required` 引导、邀请码注册、邮箱找回密码（可选 SMTP，未配置只记 `skipped` 日志）、JWT + 刷新令牌轮换 |
| 工作区入口与网关 | 管理员绑定用户工作区 URL，一次性 launch ticket（默认 45s）换取 DSH HttpOnly/Strict Cookie；内嵌反向代理支持 SSE 流式转发；非 HTTPS 绑定与跨站 Cookie 有严格约束 |
| 角色与工具策略 | Character Card V2 元数据、单活角色运行时、角色工具白名单（`terminal=true` 强制要求 `files=write`）、角色用量与审计面板 |
| 模型凭据与用量 | 个人 Key > 管理员默认 Key > 环境变量；月度 token 配额与成本阈值告警；管理员模型默认方案滚动重启实例 |
| 知识库与两档检索 | 每用户配额隔离；支持 TXT/MD/CSV/DOCX 段落/PDF 文本层上传与分块读取；`HUB_KNOWLEDGE_RAG_MODE=keyword\|hybrid\|full`（keyword=内置 BM25；hybrid/full 委托外部 RAG 服务并回退 BM25） |
| 设备与任务 | 一次性配对码换设备 Key（支持 DPAPI / Secret Service / macOS Keychain 存储）、`/aop-rotate` 轮换、15 分钟 Device JWT、任务超时回收与取消 |
| 跨端消息卡片 | 任务终态与导出完成自动幂等发卡；控制台右上角铃铛抽屉与 DSH 插件 `/aop-cards`、`/aop-card-ack` 双端查看与确认 |
| 数据生命周期 | 后台加密导出任务（AES-GCM 落盘、一次性下载、重放 410）、成员主动注销（72h 冷静期 + 立即冻结，管理员不显示该入口） |
| 插件管理 | 第一方插件哈希锁定（`scripts/plugin_lock.py`）；管理员第三方插件治理（Ed25519 签名、精确白名单与权限上限、安装/升级/回滚/撤销、滚动重启与审计）；支持粘贴 http/https 直链预检后一键安装，以及后台按来源链接每天检查、同签名不扩权时自动升级 |
| 运维与备份 | Prometheus `/metrics`（Bearer token）、JSON 访问日志与 `X-Request-ID`、登录/找回/launch 滑动窗口限流、应用健康检查 timer + webhook、AES-GCM 加密全量备份、每周恢复演练 timer、异地 SFTP 只读拉取脚本 |

## 仓库结构

```text
server/            FastAPI 中枢（hub/）、Alembic 迁移、控制台静态页（web/）与 pytest
plugins/           DSH 终端插件 aop-terminal（纯 Node stdlib）与 plugin-lock.json
worker/            独立 worker / 容器入口与测试
deploy/            systemd service/timer、备份/恢复演练/健康检查脚本、Caddy/Nginx 示例
scripts/           发布部署（ubuntu_release.py）、上线预检（prod_preflight.py）、兼容冒烟（compat_smoke.py）、插件签名/锁定、异地备份拉取
simulation/        本地模拟演示（mock DSH 或真实 DSH 运行时）与局域网演示脚本
lab/rag/           本地 RAG 实验与基准脚本（模型、向量库、解析缓存与评测结果不入库）
docs/              架构、部署、DSH 兼容矩阵、数据生命周期与插件治理文档
```

上游 DSH 仓库（若本地放在 `deepseek-harness/`）、`.runtime/` 便携运行时、本地工具缓存目录、各 Python 虚拟环境、`simulation/data/` 演示数据库与所有 `.env` 文件均已被 `.gitignore` 排除，不会入库。

## 快速开始（本地开发）

要求：Python `3.12+`（开发验证环境为 3.13）、Node.js `24+`。

### 1. 安装与单元测试

```bash
python -m venv server/.venv
# Windows: server/.venv/Scripts/python -m pip install -e "./server[dev]"
server/.venv/Scripts/python.exe -m pip install -e "./server[dev]"

cd server
./.venv/Scripts/python.exe -m pytest -o addopts="" -q
# 当前基线：182 passed

cd ../plugins/aop-terminal && node --test test.mjs connector/lib.test.mjs   # 9 passed
cd ../../worker && node --test lib.test.mjs           # 4 passed
python scripts/plugin_lock.py verify                  # PLUGIN_LOCK_OK
```

### 2. 本地模拟运行

无需真实模型 Key 的 mock 演示（自动建库并执行 `alembic upgrade head`）：

```bash
server/.venv/Scripts/python.exe simulation/run_demo.py --mock --reset
# 浏览器打开 http://127.0.0.1:8765/web/
# 默认演示账号 admin / alice / bob，密码 demo-password-123（仅本地模拟）
```

连接真实 DSH（需先准备便携 Node + DSH 运行时并配置路径）可参考 `docs/local-simulation.md`。**注意**：本地跨机/域名演示中，浏览器访问控制台的地址必须与跳转回来的站点一致，否则 SameSite=Strict Cookie 不发送会导致 DSH 报 `authentication required`（请用 `http://aop.lan:8765/web/` 而非裸 IP）。

## DSH 终端插件（aop-dsh-terminal）

第一方终端插件位于 [`plugins/aop-terminal`](plugins/aop-terminal/README.md)，把本机 DSH 实例作为设备侧终端连接到 SicFAN，领取并执行 `dsh.run` / `shell.exec` 任务。仓库已标记 GitHub topic [`dsh-plugin`](https://github.com/topics/dsh-plugin)；DSH 当前没有官方插件市场，topic 是官方推荐的发现方式。

前置条件：DSH `0.2.2-rc.3`（或兼容的 `0.2.x`）、Node.js `24+`、可用 `dsh` CLI 与 `pnpm`。

**从 GitHub 直接安装**（插件在仓库子目录，spec 必须带 `path:`）：

```bash
dsh plugin --profile web add "github:WSFsoso/sicfan-aop#main&path:/plugins/aop-terminal"
```

生产使用建议把 `main` 换成完整提交 SHA；也可以克隆仓库后从本地目录安装：

```bash
git clone https://github.com/WSFsoso/sicfan-aop.git
dsh plugin --profile web add "link:$(pwd)/sicfan-aop/plugins/aop-terminal"
```

安装后在 DSH Web → **Plugins** 启用 `aop-dsh-terminal`，然后在 DSH 会话执行 `/aop-pair <server-url> <pairing-code> [device-name]` 配对、`/aop-status` 查看状态。完整步骤（Windows 命令、更新/卸载、常见问题、安全边界与 macOS Keychain）见 [`plugins/aop-terminal/README.md`](plugins/aop-terminal/README.md)。

## 便携安装包（Windows / Linux / macOS）

```bash
server/.venv/Scripts/python.exe scripts/build_portable_packages.py
# 输出到 dist/：
#   SicFAN-0.1.0-windows-x64.zip
#   SicFAN-0.1.0-linux-x64.tar.gz
#   SicFAN-0.1.0-macos-universal.tar.gz
#   SHA256SUMS.txt
```

安装包内含中枢源码、Web 控制台、Alembic 迁移、第一方插件 `plugins/aop-terminal`、部署示例以及一键 `install`/`start` 脚本。目标机需自备 Python 3.12+；启用 DSH 工作区还需 Node.js 24+ 与 DSH `0.2.2-rc.3`（可用 `--with-dsh` / `-WithDsh` 自动下载到 `.runtime/`）。包内 `README-INSTALL.md` 提供三平台逐步说明。构建脚本为 `scripts/build_portable_packages.py`，模板位于 `packaging/`。

## 原生可执行安装包（Windows / Linux / macOS）

```bash
server/.venv/Scripts/python.exe -m pip install -e "server[build]"   # 安装 PyInstaller
server/.venv/Scripts/python.exe scripts/build_native_packages.py
server/.venv/Scripts/python.exe scripts/smoke_native.py
# 输出到 dist/native/：
#   Windows: SicFAN-0.1.0-windows-x64-native.zip（onedir）与 SicFAN-0.1.0-windows-x64.exe（单文件免解压）
#   Linux:   SicFAN-0.1.0-linux-x64-native.tar.gz 与 sicfan_0.1.0_amd64.deb（在 Linux 上构建）
#   macOS:   SicFAN-0.1.0-macos-<arch>-native.tar.gz 与 SicFAN-0.1.0-macos-<arch>.dmg（在 macOS 上构建）
```

原生包内嵌 Python 运行时、中枢代码、Web 控制台、Alembic 迁移与 DSH 兼容矩阵，目标机**无需预装 Python**；首次启动会在数据目录（`SICFAN_HOME` 或程序所在目录）自动生成带随机密钥的 `.env`、创建 `data/` 并执行数据库迁移，随后打开 `http://127.0.0.1:8787/web/`。每用户 DSH 工作区仍需 Node.js 24.9+ 与 DSH `0.2.2-rc.3`（可用包内 `simulation/setup_dsh_runtime.py` 下载，或在 `.env` 指定 `HUB_DSH_NODE_BIN` / `HUB_DSH_ENTRY_BIN`）。构建脚本 `scripts/build_native_packages.py`、PyInstaller 配置 `packaging/native/sicfan.spec`、启动器 `packaging/native/launcher.py`、说明模板 `packaging/native/README-NATIVE.md`；`scripts/smoke_native.py` 会解压/复制产物、首启并校验 `/readyz`、`/web/`、`.env` 与迁移版本。`.github/workflows/release.yml` 在推送 `v*` 标签或手动触发时于 Windows / Ubuntu 22.04 / macOS runner 构建并冒烟，标签构建自动上传至 GitHub Release 并生成 `SHA256SUMS-native.txt`。原生产物未做代码签名/公证，首次运行需按 README 放行（Windows SmartScreen / macOS Gatekeeper）。

## 知识库检索与轻量 RAG

- **低配生产档（默认）**：`HUB_KNOWLEDGE_RAG_MODE=keyword`，纯 SQLite + 内置 BM25，零 GPU/外部模型依赖，适合 2C2G 云主机。
- **GPU / 外部检索档**：`HUB_KNOWLEDGE_RAG_MODE=hybrid` 对接 `lab/rag/service.py`。默认已切换为轻量单模型方案：
  - `pypdf` 解析 → 1200/120 切块 → **EmbeddingGemma-300M（bf16, 768 维）** → 本地 Qdrant → **关闭重排**；
  - 13 题自建集实测：hybrid Hit@1 **0.9231** / Hit@3 **1.0** / MRR **0.9487**，平均延迟约 **48.9 ms**，服务态显存约 **600.2 MB**（原 Qwen3 双模型方案 Hit@1 相同但需约 2479 MB 显存与 365 ms）。
  - 嵌入服务不可达或结果为空时自动回退 BM25，并在响应 `mode` 字段标明实际模式。
  - Docling 版式/表格解析已在独立 venv 实现并实测（表格保真更好，但现有固定滑窗下 Hit@1 降到 0.7692），保留为可选解析器，默认仍为 pypdf。详见 `lab/rag/README.md`。

## 第三方插件治理（P2，仅管理员）

在控制台「插件治理」页（`/api/v1/admin/plugins`）管理：

1. **可信公钥**：添加 Ed25519 公钥（`scripts/plugin_sign.py keygen` 生成），吊销后立即拒绝对应签名。
2. **精确白名单**：按 `(name, version, tree_sha256)` 与白名单权限上限放行。
3. **打包与安装**：开发者用 `scripts/plugin_sign.py pack` 离线生成签名 `bundle.json`；管理员在页面粘贴或经 API 提交。中枢校验签名、目录哈希、路径安全与权限子集后原子落盘到托管目录，同步到各用户 DSH profile manifest 并滚动重启运行实例。
4. **从链接安装**：管理员在「已安装插件」粘贴任意 http/https 直链，由中枢服务端下载并做 SSRF 防护与完整预检；确认卡一次点击自动补齐信任公钥、来源白名单并安装。
5. **自动更新**：从链接安装的插件默认开启自动更新，后台线程按来源链接每天检查一次（`HUB_PLUGIN_UPDATE_CHECK_SECONDS` 默认 86400）；仅当新版本由同一把已信任未吊销公钥签名且权限不超出该插件现有白名单权限并集时自动升级，权限扩大、换公钥、吊销、降级或签名异常一律标记为需人工确认或失败，不自动放宽权限。
6. **回滚与撤销**：支持一键回滚到 `previous_version`（校验目录完整且仍在白名单）或撤销插件。

**边界**：签名与白名单是供应链准入控制，不是运行时沙箱。插件加载后仍以所属用户 DSH 进程的权限运行；SicFAN 中枢自身从不 import/执行插件代码，也不代理公网插件商店。详见 `docs/plugin-management.md`。

## 生产部署与安全运维

- 部署指南与 Caddy 配置：`docs/ubuntu-server.md`、`deploy/Caddyfile.example`、`server/compose.prod.yaml`。
- 环境变量模板：`server/.env.example`（`HUB_JWT_SECRET`、`HUB_BOOTSTRAP_TOKEN`、`HUB_CREDENTIAL_ENCRYPTION_KEY`、`HUB_BACKUP_ENCRYPTION_KEY` 必须设置为至少 32 随机字符的独立密钥）。
- 发布脚本：`python scripts/ubuntu_release.py deploy`（原子 release 目录 + 发布前自动备份 + 自动迁移 + 健康检查 + 失败自动回滚）。
- 公网验收预检：`scripts/prod_preflight.py`（TLS/证书有效期/HTTP 跳转/HSTS/launch ticket/Cookie 属性/WSS 等）。
- 异地加密备份拉取：`scripts/pull_remote_backups.py`（配合仅 SFTP 的只读账号，参数与示例见脚本头部说明，服务端备份配置见 `docs/ubuntu-server.md` 第 6 节）。
- 安全漏洞报告：请勿在公开 Issue 中披露未修复漏洞的细节，报告方式见 [SECURITY.md](SECURITY.md)。

## 当前验证状态与已知边界

- **已完成**：后端 `pytest` 182 项、终端插件 Node 测试 9 项（`test.mjs` 4 + `connector/lib.test.mjs` 5）、worker 测试 4 项通过；`scripts/plugin_lock.py verify` 通过（14 个文件）；本地 mock 环境 Playwright 浏览器回归（登录、卡片抽屉、知识库、角色用量、任务详情、导出一次性下载与重放 410、注销二次确认取消、插件治理安装与撤销）全通过；跨机局域网真实浏览器工作区访问已通过；**手机视口（390×844）实测可登录控制台并派发 `dsh.run` 任务**，移动端布局溢出已修复。
- **手机在外网/旅行访问中枢**：功能可用，取决于网络路径——公网云主机备案通过后 HTTPS 直连；无公网条件下推荐 Tailscale/WireGuard 个人组网并用端口直连模式（`--lan <组网IP>` / `HUB_WORKSPACE_PORT_BASE=4100`），手机直接打开 `http://<组网IP>:8765/web/`，不需要 hosts 或 DNS；需要域名/HTTPS 时再配 split DNS 让 `aop.lan` 与各用户子域解析到主机；详见 `docs/local-simulation.md` §9。
- **ICP 备案与公网验收**：文档中涉及公网 IP/域名处均以 RFC 5737 文档地址（`203.0.113.10`）与 `example.com` 占位。若部署在中国大陆云主机，未备案域名 80/443 会被接入商拦截，备案通过前不能宣称公网验收通过。
- **macOS（定位仅为终端插件，不作中枢）**：macOS 端只跑 DSH + `aop-terminal` 设备侧插件，不跑中枢、不开入站端口。Keychain helper 编译与 `macos-smoke.sh` 已在 macOS 虚拟机内通过，真机全量验收**不是功能验收的阻塞项**。App Nap/合盖只在“当 24h 后台 worker”场景用 `caffeinate` 等运维手段处理（合盖睡眠断网属预期，中枢有任务超时回收）；Finder 启动导致的 `dsh-entry` 问题仅作报错后手动配置兜底；Keychain 首次授权弹窗读取失败会自动回退 0600 文件，有真机时可顺手确认一次，不测不阻塞。详见 `plugins/aop-terminal/docs/macos-verification.md`。

## 许可证与第三方条款

- 本仓库代码采用 **MIT License**（见 [LICENSE](LICENSE)）。
- 第三方组件各自遵循其许可证/条款：
  - DeepSeek Harness（`@deepseek-ai/dsh`）及其插件机制遵循其上游仓库许可证；本仓库不包含其源码副本。
  - **EmbeddingGemma** 模型权重适用 Google 的 **Gemma Terms of Use**（非 OSI 开源许可证，商用/再分发前请自行核对）。
  - Qwen3-Embedding / Reranker（备选方案）为 Apache-2.0；Docling 为 MIT；pypdf 为 BSD-3-Clause。
