# SicFAN DSH Terminal

DSH 终端插件，用于把当前 DSH 实例连接到 SicFAN（内部技术代号 AOP）。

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

## 安装

优先使用 DSH 的插件管理器安装本目录，使其作为 bundle 启用：

```bash
dsh plugin --profile web add link:/absolute/path/to/plugins/aop-terminal
```

安装后在 DSH 插件页面启用 `aop-dsh-terminal`。开发环境也可以把包目录作为 `link:` 来源。

依赖：

- DSH `0.2.2-rc.3` 或兼容的 `0.2.x`
- Node.js 24+
- 本机可执行的 DSH CLI（通过 `DSH_ENTRY` 或当前 DSH 进程确定）

## 安全边界

- 插件只持有 SicFAN 设备 Key，不持有用户 JWT、管理员 JWT 或模型 Key。
- 插件不能创建角色、不能创建第二个角色 Runtime、不能调用角色 CRUD。
- 连接器环境不会把 `HUB_DEVICE_KEY`、SicFAN 用户令牌或模型 Key 传给 DSH 子进程；`shell.exec` 子进程同样只继承 PATH/HOME/代理等安全环境变量，不继承 `HUB_*` 与模型 Key。
- 任务执行会启动本机 DSH headless 进程；它不是角色创建流程，但会消耗本机模型/工具权限。
- `shell.exec` 任务在连接器工作目录（`WORKSPACE`，插件默认是当前 DSH 进程 cwd）内以非交互 shell 执行命令：`cwd` 与 `output_files` 只允许相对路径且不能越出工作目录，超时由 `SHELL_TIMEOUT_SECONDS`（默认 300 秒）封顶，stdout/stderr 有单任务输出上限，默认不继承交互输入。产出文件在命令结束后上传到关联项目的 `artifacts/<任务ID>/`；命令以非零退出码结束或超时时任务标记为失败，但 stdout/stderr/退出码仍记录在结果中。该能力等同于在终端本机运行脚本，请只绑定可信设备。
- 角色使用终端只能通过后续 role-scoped 任务令牌；当前插件连接器使用设备任务协议。
- 任务执行会启动本机 DSH headless 进程；它不是角色创建流程，但会消耗本机模型/工具权限。
- 设备 Key 已使用 Windows DPAPI/Linux Secret Service/macOS Keychain helper；macOS helper 未构建时回退 0600 文件。
- 设备 Key 轮换（`/aop-rotate`）已实现，旧 Key 立即失效；DPoP 请求签名未实现。
- macOS 自动化冒烟已在 VMware macOS 15.8.2 客户机通过；本插件在 macOS 定位仅为设备侧终端（不作中枢），macOS 真机全量验收不作为阻塞项。App Nap/合盖仅在把 Mac 当 24h 后台 worker 时需用 `caffeinate`/`pmset` 运维防睡眠（合盖睡眠断网后由中枢超时回收任务）；Finder 启动如遇 `dsh-entry` 报错用 `/aop-config dsh-entry` 手动指定一次即可。

## 当前限制

- 没有图形化配对窗口，只有 DSH 命令。
- 钥匙串访问在 Linux 无 `secret-tool`、macOS 未编译 helper 或 Keychain 读写失败时自动回退 0600 文件；macOS 真机首次授权弹窗为可选顺手确认项，不影响可用性。
- 跨端消息卡片在 DSH 内以斜杠命令文本形式查看与确认；富交互卡片按钮依赖 DSH 前端能力，未做。
- 独立 Role Session 代码已加入，但尚未完成 DSH 客户端会话映射和实机工具验收。
- 不提供交互式远程 Shell；任务只接受 SicFAN 的 `dsh.run`（DSH headless 任务）与 `shell.exec`（非交互脚本任务，结果/产出文件回传中枢）。
