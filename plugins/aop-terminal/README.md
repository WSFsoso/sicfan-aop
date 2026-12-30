# SicFAN DSH Terminal

DSH 终端插件（包名 `aop-dsh-terminal`），用于把当前 DSH 实例连接到 SicFAN（内部技术代号 AOP），作为设备侧终端领取并执行 `dsh.run` / `shell.exec` 任务。

本仓库已标记 GitHub topic [`dsh-plugin`](https://github.com/topics/dsh-plugin)。DSH 当前没有官方插件市场，topic 是官方推荐的发现方式。

## 安装

### 前置条件

- DSH `0.2.2-rc.3`（或兼容的 `0.2.x`）与可用的 `dsh` CLI
- Node.js `24+`
- `pnpm`（`dsh plugin` 会把参数转发给 pnpm）
- 从 GitHub 安装时需要 `git` 与可访问 `github.com` 的网络

### 方式一：从 GitHub 仓库安装（推荐）

本插件位于仓库的 `plugins/aop-terminal` 子目录，安装 spec 必须带上 `path:` 参数指向该目录（仓库根目录本身不是 DSH 插件包）：

```bash
dsh plugin --profile web add "github:WSFsoso/sicfan-aop#main&path:/plugins/aop-terminal"
```

生产或需要可复现安装时，把 `main` 换成完整提交 SHA：

```bash
dsh plugin --profile web add "github:WSFsoso/sicfan-aop#<40位提交SHA>&path:/plugins/aop-terminal"
```

> `--profile web` 是 DSH Web 使用的 profile 名称；如果你的 profile 不同，请替换成实际名称。

### 方式二：克隆仓库后从本地目录安装

```bash
git clone https://github.com/WSFsoso/sicfan-aop.git
cd sicfan-aop
dsh plugin --profile web add "link:$(pwd)/plugins/aop-terminal"
```

Windows PowerShell 示例：

```powershell
git clone https://github.com/WSFsoso/sicfan-aop.git
cd sicfan-aop
dsh plugin --profile web add "link:$((Get-Location).Path)\plugins\aop-terminal"
```

`link:` 方式直接引用克隆目录，适合本地开发；修改插件文件后重启 DSH 即生效。

### 启用与验证

1. 打开 DSH Web → **Plugins**，确认 `aop-dsh-terminal` 已安装并点击启用（安装完成后默认可能是禁用状态）。
2. 在 DSH 中新建会话，运行 `/aop-status`；插件正常加载时应返回状态而不是「未知命令」。
3. 可选：校验依赖与运行插件测试：

```bash
dsh plugin --profile web why aop-dsh-terminal
cd plugins/aop-terminal && node --test test.mjs connector/lib.test.mjs
```

### 配对并连接到 SicFAN

1. 在 SicFAN 控制台生成一次性设备绑定码。
2. 在 DSH 会话中执行：

```text
/aop-pair <server-url> <pairing-code> [device-name]
```

例如：`/aop-pair https://sicfan.example.com ABCD-1234 office-pc`。

3. 配对成功后运行 `/aop-status` 查看连接器状态，或运行 `/aop-connect` 启动连接器。设备 Key 的存储方式见下文。

### 更新与卸载

- **更新（Git 安装）**：用新的提交 SHA 重新执行安装命令覆盖升级：

```bash
dsh plugin --profile web add "github:WSFsoso/sicfan-aop#<新提交SHA>&path:/plugins/aop-terminal"
```

- **更新（本地 link 安装）**：在克隆目录执行 `git pull` 后重启 DSH。
- **卸载**：

```bash
dsh plugin --profile web remove aop-dsh-terminal
```

### 常见问题

- **安装报错找不到 bundle / 不是插件包**：Git 安装 spec 漏了 `&path:/plugins/aop-terminal`，pnpm 实际取的是仓库根目录。
- **插件已安装但斜杠命令不可用**：确认在 DSH Web 的 Plugins 页面已启用 `aop-dsh-terminal`，并重启 DSH；确认 profile 与安装时一致（通常是 `web`）。
- **macOS 无法定位 DSH CLI（`dsh-entry` 报错）**：首次执行 `/aop-config dsh-entry /absolute/path/to/dsh` 指定一次 CLI 入口。
- **macOS Keychain 不可用**：先执行 `./scripts/build-macos-keychain.sh`；未构建 helper 时插件会回退到权限 0600 的文件保存设备 Key。

## 功能

- `/aop-pair <server-url> <pairing-code> [device-name]`：用 SicFAN 生成的一次性绑定码配对（声明 `dsh.run` 与 `shell.exec` 能力）。
- `/aop-status`：查看服务器、设备 ID、连接器状态，不显示设备 Key。
- `/aop-config dsh-entry <absolute-path>`：macOS 从 Finder/应用启动、`process.argv[1]` 不可靠时显式指定 DSH CLI 入口。
- `/aop-rotate`：轮换当前设备 Key，旧 Key 和旧 Device JWT 立即失效，并重启连接器。
- `/aop-connect`：启动本机任务连接器。
- `/aop-disconnect`：停止本机任务连接器。
- `/aop-cards [all]`：查看本账号跨端同步的消息卡片（任务完成/失败/取消、导出就绪等系统事件卡片；默认只显示未确认 `acked` 的卡片，加 `all` 显示全部）。卡片只含状态、任务类型与内部跳转信息，不含 prompt/result 敏感正文。
- `/aop-card-ack <序号|完整ID前缀|all>`：确认消费卡片（序号对应 `/aop-cards` 未确认列表的 1-based 序号，也支持卡片 ID 前缀或 `all`），确认后其他端默认列表不再显示。

配对后设备 Key 不再写入 JSON 主配置：

- Windows：DPAPI（当前用户）加密保存到 `aop-terminal.secret`。
- Linux：优先 `secret-tool` Secret Service；不可用时回退 0600 文件。
- macOS：需要先构建 Keychain helper；未构建时回退 0600 文件。

macOS 构建：

```bash
./scripts/build-macos-keychain.sh
```

一键验收：

```bash
./scripts/macos-smoke.sh
```

helper 使用 Security framework，从 stdin 读取秘密，避免把设备 Key 放进 argv/进程列表。也可以在 `AOP_KEYCHAIN_HELPER` 指定已签名 helper 的路径。

连接器启动时用设备 Key 换取 15 分钟 Device JWT，任务轮询、ACK、结果和 WebSocket 使用短时令牌；设备 Key 不再出现在每个请求中。

连接器日志：`$DSH_HOME/aop-terminal.log`。

## 安全边界

- 插件只持有 SicFAN 设备 Key，不持有用户 JWT、管理员 JWT 或模型 Key。
- 插件不能创建角色、不能创建第二个角色 Runtime、不能调用角色 CRUD。
- 连接器环境不会把 `HUB_DEVICE_KEY`、SicFAN 用户令牌或模型 Key 传给 DSH 子进程；`shell.exec` 子进程同样只继承 PATH/HOME/代理等安全环境变量，不继承 `HUB_*` 与模型 Key。
- 任务执行会启动本机 DSH headless 进程；它不是角色创建流程，但会消耗本机模型/工具权限。
- `shell.exec` 任务在连接器工作目录（`WORKSPACE`，插件默认是当前 DSH 进程 cwd）内以非交互 shell 执行命令：`cwd` 与 `output_files` 只允许相对路径且不能越出工作目录，超时由 `SHELL_TIMEOUT_SECONDS`（默认 300 秒）封顶，stdout/stderr 有单任务输出上限，默认不继承交互输入。产出文件在命令结束后上传到关联项目的 `artifacts/<任务ID>/`；命令以非零退出码结束或超时时任务标记为失败，但 stdout/stderr/退出码仍记录在结果中。该能力等同于在终端本机运行脚本，请只绑定可信设备。
- 角色使用终端只能通过后续 role-scoped 任务令牌；当前插件连接器使用设备任务协议。
- 设备 Key 已使用 Windows DPAPI/Linux Secret Service/macOS Keychain helper；macOS helper 未构建时回退 0600 文件。
- 设备 Key 轮换（`/aop-rotate`）已实现，旧 Key 立即失效；DPoP 请求签名未实现。
- macOS 自动化冒烟已在 VMware macOS 15.8.2 客户机通过（见 `docs/macos-verification.md`）；本插件在 macOS 定位仅为设备侧终端（不作中枢），macOS 真机全量验收不作为阻塞项。App Nap/合盖仅在把 Mac 当 24h 后台 worker 时需用 `caffeinate`/`pmset` 运维防睡眠（合盖睡眠断网后由中枢超时回收任务）；Finder 启动如遇 `dsh-entry` 报错用 `/aop-config dsh-entry` 手动指定一次即可。

## 当前限制

- 没有图形化配对窗口，只有 DSH 命令。
- 钥匙串访问在 Linux 无 `secret-tool`、macOS 未编译 helper 或 Keychain 读写失败时自动回退 0600 文件；macOS 真机首次授权弹窗为可选顺手确认项，不影响可用性。
- 跨端消息卡片在 DSH 内以斜杠命令文本形式查看与确认；富交互卡片按钮依赖 DSH 前端能力，未做。
- 独立 Role Session 代码已加入，但尚未完成 DSH 客户端会话映射和实机工具验收。
- 不提供交互式远程 Shell；任务只接受 SicFAN 的 `dsh.run`（DSH headless 任务）与 `shell.exec`（非交互脚本任务，结果/产出文件回传中枢）。
