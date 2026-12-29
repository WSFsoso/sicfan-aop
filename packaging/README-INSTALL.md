# SicFAN {{VERSION}} 便携安装包（{{PLATFORM}}）

构建日期：{{DATE}}

这是一个**源码 + 一键安装/启动脚本**的便携安装包，包含：

- `server/`：SicFAN 中枢（FastAPI）、Alembic 迁移与 Web 控制台
- `plugins/aop-terminal/`：第一方 DSH 终端插件（设备连接器）
- `compat/dsh-matrix.json`：DSH / Node 兼容版本矩阵（Node 24.22.3、DSH 0.2.2-rc.3）
- `deploy/`、`docs/`：Linux 服务化部署示例与使用文档
- `simulation/setup_dsh_runtime.py`：可选下载 Node 24 + DSH 运行时的脚本
- `scripts/plugin_sign.py`、`scripts/plugin_lock.py`：第三方插件打包签名与第一方插件完整性校验工具

## 环境要求

- **Python 3.12+**（已在 3.13 验证）
- **Node.js 24+**（仅在启用每用户 DSH 工作区时需要；版本要求 Node `24.9+`，建议 `24.22.3`）
- DSH 运行时：`@deepseek-ai/dsh@0.2.2-rc.3`（可用 `--with-dsh` / `-WithDsh` 自动下载，或已有 DSH 环境时设置 `HUB_DSH_NODE_BIN` / `HUB_DSH_ENTRY_BIN`）
- 面向 4–6 人可信小团队，推荐在受信任内网/本机使用；公网暴露请按 `docs/ubuntu-server.md` 配置 HTTPS 反向代理与防火墙

## Windows 安装与启动

1. 解压 `SicFAN-{{VERSION}}-windows-x64.zip` 到任意目录（路径尽量不要含空格/中文）。
2. 安装 Python 3.12 或 3.13（勾选 Add to PATH 或保留 `py` 启动器）。
3. 双击 `install.bat`，或在 PowerShell 中执行：
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   # 可选：同时下载 Node 24 + DSH 运行时（约数百 MB）
   powershell -ExecutionPolicy Bypass -File .\install.ps1 -WithDsh
   # 如 Python 不在 PATH：指定 python.exe
   powershell -ExecutionPolicy Bypass -File .\install.ps1 -Python "C:\Python313\python.exe"
   ```
4. 双击 `start.bat` 或执行 `.\start.ps1`，浏览器打开 `http://127.0.0.1:8787/web/`。
5. 首次打开控制台按向导创建管理员：填写 `.env` 中的 `HUB_BOOTSTRAP_TOKEN`，并按向导填写 SMTP（首次管理员初始化会验证 SMTP 连接）。

## Linux 安装与启动

```bash
tar -xzf SicFAN-{{VERSION}}-linux-x64.tar.gz
cd SicFAN-{{VERSION}}
./install.sh            # 可选: ./install.sh --with-dsh
./start.sh              # 默认监听 http://127.0.0.1:8787
```

后台/服务器常驻可参考 `deploy/` 下 systemd 单元与 `docs/ubuntu-server.md`；也可使用 `SICFAN_HOST=0.0.0.0 SICFAN_PORT=8787 ./start.sh` 临时监听局域网（需同步修改 `.env` 中的 `HUB_PUBLIC_BASE_URL`）。

## macOS 安装与启动

```bash
tar -xzf SicFAN-{{VERSION}}-macos-universal.tar.gz
cd SicFAN-{{VERSION}}
./install.sh            # 可选: ./install.sh --with-dsh
./start.sh
```

- 需要 Python 3.12+（`brew install python@3.13`）与 Node 24（可选，`brew install node@24`）。
- 定位说明：macOS 在项目中主要作为**终端插件**平台（`aop-terminal`，仅连接器、不跑中枢）；中枢本体以 Linux/Windows 为主，macOS 便携包用于本地体验与开发，未做公证签名，如遇 Gatekeeper 提示请在「系统设置 → 隐私与安全性」放行或从终端运行。
- macOS Keychain helper 构建：`cd plugins/aop-terminal && ./scripts/build-macos-keychain.sh`（不构建会自动回退到 0600 文件存储设备 Key）。

## 安装脚本做了什么

- 在包目录创建 `.venv` 并以可编辑模式安装 `./server`（生产同款布局，`compat/`、`server/web` 与 `.runtime` 相对路径保持有效）。
- 从 `server/.env.example` 生成根目录 `.env`，自动写入随机 `HUB_JWT_SECRET`、`HUB_BOOTSTRAP_TOKEN`、`HUB_CREDENTIAL_ENCRYPTION_KEY`、`HUB_BACKUP_ENCRYPTION_KEY`，并设置本地默认数据目录 `data/`。
- 创建 `data/dsh-home`、`data/workspaces`、`data/logs`，执行 `alembic upgrade head` 初始化 `data/hub.db`。
- 不会覆盖已存在的 `.env`；升级时解压新包并保留 `.env`、`data/` 即可。

## 端口与配置

- 控制台：`http://127.0.0.1:8787/web/`（`start.sh` / `start.ps1` 可按参数或 `SICFAN_HOST`、`SICFAN_PORT` 修改绑定地址与端口）
- 工作区内嵌网关：默认 `127.0.0.1:3181`（`HUB_DSH_GATEWAY_PORT`），工作区域名基址 `http://localhost:3181`（`HUB_WORKSPACE_PUBLIC_BASE_URL`）
- 配置修改均在根目录 `.env`；敏感密钥不要提交到版本库或分享给他人
- 如需局域网/组网访问，可改用端口直连模式：`HUB_WORKSPACE_PORT_BASE=4100`（详见 `docs/local-simulation.md`）

## 终端插件（设备连接器）说明

- 管理员在控制台「插件治理 → 已安装插件」通过可信公钥 + 来源白名单安装，或粘贴 http/https 直链一键安装；也可用 `scripts/plugin_sign.py pack` 离线打包第三方插件。
- 终端侧 DSH 通过 `dsh plugin --profile web add link:<绝对路径>/plugins/aop-terminal` 安装第一方插件后，使用 `/aop-pair`、`/aop-status`、`/aop-connect` 等斜杠命令。
- 详见 `docs/plugin-management.md` 与 `plugins/aop-terminal/README.md`。

## 常见问题

- **pip 安装慢/失败**：检查网络或配置镜像（`pip config set global.index-url https://pypi.tuna.tsinghua.edu.cn/simple`）。
- **首次初始化 SMTP 验证失败**：使用真实 SMTP 服务并确认授权码（QQ 邮箱为 16 位授权码，不是登录密码）与端口/SSL 配置。
- **工作区启动报 Node/DSH 未安装**：运行 `install.sh --with-dsh` / `install.ps1 -WithDsh`，或在 `.env` 配置已有 Node 24 与 DSH 入口；兼容矩阵在 `compat/dsh-matrix.json`。
- **端口被占用**：`SICFAN_PORT=8788 ./start.sh` 或 `.\start.ps1 -Port 8788`。
