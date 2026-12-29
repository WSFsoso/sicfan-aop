# macOS 终端插件验收清单

> 目标：验证 `aop-dsh-terminal` 在 macOS 上的 Keychain、DSH 入口、配对和连接器行为。
> **定位口径（2026-12-24）**：macOS 端仅作为 DSH 设备侧终端插件，不作为中枢。本清单中 Keychain helper 编译、`macos-smoke.sh` 与插件纯 Node 测试已在 VMware macOS 15.8.2 客户机通过；下列手动项为**有 macOS 真机时的可选/按需参考步骤，均不是交付或发布阻塞项**（App Nap/合盖按 24h worker 运维场景处理，Finder/`dsh-entry` 按需配置，Keychain 弹窗失败自动回退 0600 文件）。

## 前置条件

- macOS 13+
- Xcode Command Line Tools：`xcode-select --install`
- Node.js 24+
- DSH `0.2.2-rc.3` 或兼容版本
- SicFAN 服务可访问，用户已登录并可生成终端绑定码

## 一键自动检查

在 `plugins/aop-terminal` 目录执行：

```bash
./scripts/macos-smoke.sh
```

脚本会：

1. 编译 `native/macos-keychain.swift`
2. 做 Keychain set/get/delete 往返
3. 用真实 macOS Keychain 后端运行插件测试
4. 检测 `dsh` 入口
5. 清理测试 Keychain 项

预期最后输出：

```text
Automated macOS checks passed.
```

如果 Keychain 弹窗出现，请允许当前用户访问 `aop-terminal` 项。

## 手动检查

### 1. DSH 插件加载

- 在 DSH 插件管理安装/启用 `aop-dsh-terminal`
- 打开斜杠命令菜单
- 预期看到：

```text
/aop-pair
/aop-status
/aop-config
/aop-rotate
/aop-connect
/aop-disconnect
```

### 2. Finder 启动入口

从 Finder 启动 DSH 后执行：

```text
/aop-config dsh-entry /absolute/path/to/dsh/lib/bin.js
/aop-status
```

- 预期 DSH 入口显示实际路径
- 路径包含空格时必须仍能启动连接器

### 3. 配对

```text
/aop-pair https://<aop-host> <8位绑定码> my-mac
```

预期：

```text
连接器：运行中
凭据存储：macOS Keychain
```

检查 Keychain 访问控制：

```bash
security find-generic-password -s aop-terminal -a <device-id>
```

设备 Key 不应出现在 `aop-terminal.json`。

### 4. 轮换

```text
/aop-rotate
```

预期：

- 返回“设备 Key 已轮换”
- 旧 Key 立即失效
- 连接器自动重启
- `/aop-status` 仍显示 Keychain

### 5. 关闭重开与 App Nap

- 关闭 DSH 后重新打开
- 等待 5 分钟，确认 `/aop-status` 和任务轮询仍工作
- 合盖/唤醒后检查连接器是否恢复
- 若 App Nap 导致长时间停顿，记录时间与日志

### 6. 日志

```bash
tail -f "$DSH_HOME/aop-terminal.log"
```

不应出现设备 Key、用户 JWT 或模型 Key。

## 需要回报的结果

请提供：

- `macOS` 版本与 CPU 架构（Intel/Apple Silicon）
- Node 版本
- `./scripts/macos-smoke.sh` 完整输出
- `/aop-status` 输出
- Keychain 是否弹出授权
- Finder 启动时 `dsh-entry` 是否必要
- App Nap/合盖后的行为

如果失败，附上命令、输出和 `aop-terminal.log` 最后 50 行，不要发送设备 Key。

## 已完成的 macOS 虚拟机自动验证（2026-12-24，VM ≠ 真机）

> 环境：Windows 宿主机上的 VMware Workstation macOS 15.8.2 (24H232) VM，Intel x86_64（4 vCPU / 8GB RAM），Xcode Command Line Tools 16.4（Swift 6.1.2），Node.js v24.0.0（npmmirror darwin-x64 包安装于用户目录）。
> 性质：**macOS 虚拟机内自动化冒烟通过**。按 2026-12-24 定位口径（macOS 仅作终端插件），App Nap/合盖/电源管理、Finder 图形会话 `dsh-entry`、Keychain 首次访问弹窗交互**不再作为必须补测的真机阻塞项**，仅在实际使用到对应场景时按需参考上文手动步骤确认。

实际执行结果（全部通过）：

- `swiftc` 编译 `native/macos-keychain.swift` → `lib/native/aop-keychain` 成功。
- Keychain 真实 set/get/delete 往返校验（账户名 `aop-smoke-<pid>`）输出 `Keychain round trip: OK`，测试项由脚本 trap 清理。
- `DSH_HOME=<临时目录> AOP_KEYCHAIN_HELPER=<helper>` 执行 `node --test test.mjs`：**3 passed / 0 failed**（`registers the terminal commands`、`pairs with a one-time code and persists credentials`、`rejects non-local plain HTTP servers`）。
- `./scripts/macos-smoke.sh` 完整输出末尾为 `Automated macOS checks passed.`。
- 环境准备过程中 SSH 默认关闭，已用 `launchctl enable system/com.openssh.sshd` + `kickstart` 开启（`systemsetup -setremotelogin on` 因 Terminal 无 Full Disk Access 被 macOS 拒绝）；纯 Node 测试与 Keychain 测试均无需 keychain 解锁弹窗（提前执行 `security unlock-keychain`）。

仍未验证（需真机或额外安装 DSH）：

- `dsh` CLI 入口探测（VM 内未安装 DSH，脚本输出 `dsh not on PATH`）。
- DSH 内安装/启用 bundle、Finder 启动 `dsh-entry`、真实 `/aop-pair` 后 `/aop-status` 显示 Keychain、关闭重开与 `/aop-rotate`。
- App Nap / 合盖唤醒、访达权限弹窗与长时间运行稳定性。
