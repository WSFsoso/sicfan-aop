# SicFAN {{VERSION}} 原生可执行包（{{PLATFORM}}）

构建日期：{{DATE}}

这是包含 Python 运行时与全部依赖的**独立可执行程序**（PyInstaller 打包），目标机器**无需预装 Python**。压缩包/安装包内包含：

- `SicFAN` / `SicFAN.exe`：中枢主程序（FastAPI + Web 控制台 + Alembic 迁移）；Windows 另有免解压的单文件 `SicFAN-{{VERSION}}-windows-x64.exe`
- `_internal/`：内置 Python 运行时与依赖库
- `compat/dsh-matrix.json`：DSH / Node 兼容版本矩阵（Node 24.22.3、DSH 0.2.2-rc.3）
- `plugins/aop-terminal/`、`scripts/plugin_*.py`：第一方终端插件与第三方插件签包/校验工具
- `simulation/setup_dsh_runtime.py`：可选下载 Node 24 + DSH 运行时的脚本
- `README.md`、`LICENSE`

> 未签名说明：这些构建产物没有代码签名/公证，Windows SmartScreen 或 macOS Gatekeeper 首次运行会提示，按下方说明放行即可。
> 每用户 DSH 工作区仍需要 Node.js 24.9+ 与 `@deepseek-ai/dsh@0.2.2-rc.3` 运行时（体积数百 MB，不随主程序打包），可用 `simulation/setup_dsh_runtime.py` 下载或在 `.env` 指定已有路径。

## 首次启动做了什么

1. 以程序所在目录为数据目录（也可用环境变量 `SICFAN_HOME` 指定其他可写目录）。
2. 首次运行自动从内置模板生成 `.env`，写入随机 `HUB_JWT_SECRET`、`HUB_BOOTSTRAP_TOKEN`、`HUB_CREDENTIAL_ENCRYPTION_KEY`、`HUB_BACKUP_ENCRYPTION_KEY`，并设置本地 `data/` 目录；**已存在的 `.env` 不会被覆盖**。
3. 创建 `data/dsh-home`、`data/workspaces`、`data/logs`，并自动执行数据库迁移（`data/hub.db`）。
4. 启动服务并打开浏览器访问 `http://127.0.0.1:8787/web/`（可用 `--no-browser` 或 `SICFAN_NO_BROWSER=1` 关闭自动打开）。
5. 首次进入控制台按向导创建管理员：填写 `.env` 中的 `HUB_BOOTSTRAP_TOKEN`，并按向导填写 SMTP。

常用参数与环境变量：

- `--host <地址>` / `SICFAN_HOST`：监听地址（默认 `127.0.0.1`；局域网访问可设 `0.0.0.0`，并同步修改 `.env` 的 `HUB_PUBLIC_BASE_URL`）
- `--port <端口>` / `SICFAN_PORT`：监听端口（默认 `8787`）
- `SICFAN_HOME`：数据目录（`.env`、`data/`、`.runtime/`）
- `--version`：查看版本

## Windows（x64）

两种用法任选：

**方式 A：单文件可执行程序（推荐，无需解压）**

1. 下载 `SicFAN-{{VERSION}}-windows-x64.exe` 放到任意可写目录（如 `D:\SicFAN\`）并双击运行。
2. 如果 Windows 弹出「已保护你的电脑」：点击「更多信息 → 仍要运行」；如防火墙询问允许访问，按需允许本机端口。
3. 首次运行会在 exe 同目录生成 `.env` 与 `data/`，并自动打开 `http://127.0.0.1:8787/web/`；如未自动打开请手动访问。
4. 首次使用请查看同目录 `.env` 中的 `HUB_BOOTSTRAP_TOKEN`。

**方式 B：解压版（启动更快）**

1. 解压 `SicFAN-{{VERSION}}-windows-x64-native.zip`（路径尽量不要含空格/中文）。
2. 进入目录双击 `Start SicFAN.bat`（或直接运行 `SicFAN.exe`）。
3. 其余步骤同方式 A（浏览器与首次初始化）。

命令行/自定义端口示例（PowerShell）：

```powershell
.\SicFAN-{{VERSION}}-windows-x64.exe --port 8788 --no-browser
```

## Linux（x64）

压缩包方式：

```bash
tar -xzf SicFAN-{{VERSION}}-linux-x64-native.tar.gz
cd SicFAN-{{VERSION}}
./SicFAN                 # 默认监听 127.0.0.1:8787，按 Ctrl+C 停止
./SicFAN --port 8788 --no-browser
```

`.deb` 方式（Debian/Ubuntu）：

```bash
sudo apt install ./sicfan_{{VERSION}}_amd64.deb
sicfan                   # 数据目录默认 ~/.sicfan（SICFAN_HOME 可覆盖）
```

`.deb` 安装到 `/opt/sicfan`，启动脚本 `sicfan` 将 `SICFAN_HOME` 默认设为 `~/.sicfan`；如需以 systemd 常驻，可参考仓库 `deploy/` 与 `docs/ubuntu-server.md` 自行编写单元文件（ExecStart 指向 `sicfan` 或 `/opt/sicfan/SicFAN`）。需要图形/桌面依赖的发行版请确认已安装基础 glibc；构建基于 Ubuntu 22.04（glibc 2.35）。

## macOS（Apple Silicon / Intel 对应架构）

```bash
hdiutil attach SicFAN-{{VERSION}}-macos-*.dmg   # 或解压 tar.gz
cd /Volumes/SicFAN*/SicFAN-{{VERSION}}          # 或解压后的目录
./Start\ SicFAN.command                         # 或直接 ./SicFAN
```

- 首次运行如被 Gatekeeper 拦截：在「系统设置 → 隐私与安全性」点击「仍要打开」，或执行
  `xattr -dr com.apple.quarantine /path/to/SicFAN-{{VERSION}}`（tar.gz 解压时如保留隔离属性）。
- macOS 在项目中主要作为**终端插件**平台；中枢本体以 Linux/Windows 为主，macOS 包用于本地体验与开发。

## 端口与配置

- 控制台：`http://127.0.0.1:8787/web/`
- 工作区内嵌网关：默认 `127.0.0.1:3181`（`HUB_DSH_GATEWAY_PORT`），工作区域名基址 `http://localhost:3181`
- 所有配置均在数据目录的 `.env` 中修改；敏感密钥不要提交到版本库或分享给他人
- 原生包不内置 Node/DSH 运行时。启用每用户工作区时：

```bash
python3 simulation/setup_dsh_runtime.py     # 下载 Node 24 + DSH 到 <数据目录>/.runtime
# 或复制已有 .runtime/ 目录，或在 .env 设置 HUB_DSH_NODE_BIN / HUB_DSH_ENTRY_BIN
```

## 升级与保留数据

- 解压新版到新目录，把旧目录的 `.env`、`data/`（以及 `.runtime/`）复制过去即可；或覆盖程序文件并保留 `.env` 与 `data/`。
- Windows 原生包不写注册表、不创建服务；卸载时直接删除 exe/目录即可。

## 常见问题

- **端口被占用**：`--port 8788` 或 `SICFAN_PORT=8788`。
- **想重置本地实例**：停止进程后删除数据目录中的 `data/`（会清空数据库，请先备份）。
- **首次初始化 SMTP 验证失败**：使用真实 SMTP 服务并确认授权码（QQ 邮箱为 16 位授权码，不是登录密码）与端口/SSL 配置。
- **工作区启动报 Node/DSH 未安装**：见上面「端口与配置」中下载/指定 DSH 运行时的说明；兼容矩阵在 `compat/dsh-matrix.json`。
- **需要可审计的源码安装方式**：使用仓库提供的源码便携包或 `pip install -e server` 方式部署。
