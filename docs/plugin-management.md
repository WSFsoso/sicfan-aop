# 插件管理与供应链评估

> 状态：**第一方插件锁定 + 管理员第三方插件治理（P2：Ed25519 签名、精确白名单、权限上限、安装/升级/回滚/撤销、审计）已实现。**
> 边界：本文不改变「AOP 不代理插件商店、DSH Web 是唯一工作区 UI」的架构约定。P2 治理只做离线制品包校验、落盘与用户 DSH profile manifest 同步，AOP 中枢自身**不 import、不执行**任何插件代码；也不代理公网插件商店。

## 1. 结论

| 能力 | 状态 | 证据 / 缺口 |
| --- | --- | --- |
| 自研插件 `aop-dsh-terminal@0.1.0` 在真实 DSH 运行 | 已验证（Windows / Ubuntu 生产，DSH `0.2.2-rc.3` + Node `24.22.3`） | `/aop-pair`、`/aop-status`、连接器任务闭环；`node --test` 4 项通过 |
| 第一方插件文件完整性锁定 | **已实现** | `scripts/plugin_lock.py generate/verify`，清单 `plugins/plugin-lock.json`（13 个文件 + tree sha256） |
| 兼容矩阵 | 仅第一方插件已验证组合 | 第三方插件仅本地打包/回滚/撤销自动化测试覆盖，未逐个真机兼容验证 |
| 第三方插件安装 / 升级 / 回滚 / 撤销（P2） | **已实现（仅管理员）** | `server/hub/plugins_admin.py`（`/api/v1/admin/plugins/*`）+ 控制台「插件治理」页；普通成员/角色均 403/不可见 |
| 供应链签名 / 来源白名单 / 权限上限 | **已实现（Ed25519 + 精确白名单）** | 信任公钥（`key_id=sha256(pub)[:32]`）、白名单精确匹配 `(name, version, tree_sha256)` 且声明权限 ⊆ 白名单权限上限；制品仓库/在线商店未做 |
| AOP 是否向用户或角色暴露插件管理工具 | **否** | 角色工具策略只包含 AOP 自有工具（`aop_dispatch_task`、`aop_task_status` 等），无 shell/fs/插件管理 |

## 2. 威胁模型

DSH 插件以 Node 进程内代码运行，权限等同 DSH 进程本身（宿主用户的 `DSH_HOME`、workspace、模型 Key、本机网络）。因此：

- **插件安装 = 代码执行**，不能作为普通用户自助功能开放；在 AOP 中归入 P2「受信任项目操作员」或管理员离线操作。
- AOP 的 Role Policy（`files: read/write`、`terminal` 与 `files=write` 绑定）只约束模型可调用的 AOP 工具，**不约束插件自身代码**；插件一旦被加载，策略无法降权。
- 插件供应链风险来自：来源不可信、版本漂移、静默升级、读用户 Key/数据、外联。应用层加密备份（`HUB_BACKUP_ENCRYPTION_KEY`）不防运行期插件读取。

## 3. 第一方插件供应链锁定（当前唯一落地部分）

```bash
python scripts/plugin_lock.py generate   # 重新生成 plugins/plugin-lock.json
python scripts/plugin_lock.py verify     # 校验文件哈希/版本；失配退出码 1
```

清单字段：`name`、`version`、`directory`、`verified_dsh_version`（当前固定 `0.2.2-rc.3`）、`file_count`、`tree_sha256`、逐文件 `path/bytes/sha256`。排除 `node_modules/`、`.git/`、`__pycache__/`、`*.pyc`、`.DS_Store`。

使用约定：

- 改动 `plugins/aop-terminal/` 任何文件后必须重新 `generate` 并提交清单，`verify` 输出 `PLUGIN_LOCK_OK`。
- 升级 DSH 版本时必须改 `VERIFIED_DSH_VERSION` 并在真实验收后再 `generate`，清单里的版本即"最后验证组合"。
- 清单按文件原始字节哈希，不归一换行；跨平台拷贝（CRLF/LF 变化）可能失配，此时应在验收机重新 `generate` 后再比较，或在 Windows 工作区校验。
- 这是**完整性锁定**（防静默改动/版本漂移），不是密码学签名，不证明来源。

## 4. 第三方插件管理（P2）

实现于 `server/hub/plugins_admin.py`、`scripts/plugin_sign.py` 与控制台「插件治理」页（仅管理员可见，所有接口 `Depends(get_admin)`）。

### 4.1 信任链与验签流程

1. **离线密钥与打包**（`scripts/plugin_sign.py`）：
   - `keygen --out-dir <dir> --name <label>` 生成 Ed25519 密钥对；私钥为 32 字节原始二进制文件（0600），stdout 只输出路径与公钥/`key_id`，不打印私钥内容。
   - `pack --dir <插件目录> --key <私钥文件> --permissions perm1,perm2 --out bundle.json` 计算目录 `tree_sha256`（与 `plugin_lock.py` 同规则，排除 `node_modules`/`.git`/`__pycache__` 等），对 canonical JSON `{"name","permissions":sorted(set(...)),"tree_sha256","version"}` 签名，输出含 `files`（base64 映射）、`signature`、`key_id` 的安装 bundle。
2. **可信公钥**（表 `plugin_trust_keys`）：管理员添加 base64 原始 32 字节公钥（自动计算 `key_id`），可吊销（`revoked=True`，软保留记录）；吊销后该 key 签名的包一律拒绝安装/升级。
3. **精确白名单**（表 `plugin_allowlist`）：管理员按 `(name, version, tree_sha256)` 精确添加白名单并指定 `allowed_permissions`（权限上限）。`tree_sha256` 不匹配、版本不一致、包名不在启用白名单中均返回 403。
4. **权限与路径校验**：
   - 包声明权限集合必须是白名单 `allowed_permissions` 的子集，否则 403。
   - 包内必须含 `package.json` 且 `name`/`version` 与请求一致；路径拒绝绝对路径、反斜杠、盘符 `:`、`.`/`..` 段、空段、`node_modules`/`.git`/`__pycache__` 与 `.pyc`/`.DS_Store`。
   - 单包文件数 ≤500、解压总字节 ≤20MB（接口请求体上限单独放宽到 28MB）。
5. **落盘与 profile 同步**：
   - `write_package_atomic` 先写 staging 临时目录再原子替换到托管存储根（优先 `HUB_PLUGIN_STORE_DIR` / `plugin_store_dir`；未配置时回退为 `dsh_home_root` 同级目录 `managed-plugins`，再退 `data/managed-plugins`）下的 `packages/<slug>/<version>/`，并写非包内元数据 `.aop-package-meta.json`（目录摘要排除该文件）。
   - `sync_profiles` 只管理 `plugin_installations` 表中出现过的包名：先从所有用户 `profiles/*/package.json` 的 `dependencies` 与 `dsh.profile.bundles` 移除这些受管包名，再把 `status == "installed"` 的插件以 `file:<绝对路径>` 写入 `dependencies`，若包声明 `dsh.bundle.patch` 则加入 `bundles`（保留原有 bundle 顺序），最后原子写回。
   - 安装/升级/回滚/撤销后遍历 `WorkspaceInstance.status == "running"` 调 `supervisor.restart_instance(user_id, manual=False)` 滚动重启；单个实例重启失败只记入响应 `restarts` 明细，不阻塞其他实例。
6. **升级、回滚与撤销**（表 `plugin_installations`）：
   - 同名再次安装记为升级，记录 `previous_version`；旧版本目录保留。
   - 回滚要求 `previous_version` 目录完整（重新计算目录摘要与记录一致）且该 `(name, previous_version, tree_sha256)` 仍在启用白名单内；回滚后 `version`/`previous_version` 对调，可来回切换。
   - 撤销将 `status` 置 `revoked`，同步从所有 profile manifest 移除并重启实例。

### 4.2 API、审计与测试

- 端点（前缀 `/api/v1/admin/plugins`）：
  - `GET ""`（overview：trust_keys、allowlist、installations）
  - `POST /trust-keys`、`DELETE /trust-keys/{key_id}`（吊销）
  - `POST /allowlist`、`DELETE /allowlist/{entry_id}`（移除/停用）
  - `POST /install`（安装或升级；接受可选 `source_url`、`auto_update`）、`POST /preview-url`（按 http/https 直链由服务端下载并预检，不落盘/不写审计）、`POST /check-updates`（手动检查全部或有 `source_url` 的已安装插件，`{name}` 可指定单个）、`POST /{name}/settings`（设置来源链接/自动更新开关）、`POST /{name}/apply-update`（对记录到的候选版本立即检查并升级，需人工确认时 409 返回原因）、`POST /{name}/revoke`、`POST /{name}/rollback`
- **从链接安装（2026-12-29）**：管理员在控制台「插件治理 → 已安装插件」粘贴 http/https 直链后由中枢服务端下载并解析（浏览器 CSP `connect-src 'self'` 不允许前端直连外站）。SSRF 防护：仅 `http/https`、URL 不含凭据且 ≤2048 字符、解析主机全部地址并拒绝回环/私网/链路本地/组播/保留/未指定/CGNAT 与 `localhost`/`.local`/`.internal`/`.home.arpa`/元数据主机名、重定向最多 5 跳并逐跳校验目标、连接后二次核对实际对端 IP、超时 20s/连接 5s、不继承环境代理、不发送认证头/Cookie、`Content-Length` 与流式读取双重 28MB 上限、仅接受 JSON 对象。预检复用 `/install` 的 `_validate_package_payload` 校验，返回摘要、公钥状态（`trusted`/`unknown`/`revoked`）、验签结果、白名单命中/缺失/权限超出与可直接提交 `/install` 的 bundle；仅当未知公钥在包内提供且验签有效时允许确认后自动添加信任公钥，已吊销公钥、验签失败或权限超出白名单一律阻断。确认卡一次点击依次调用现有 `/trust-keys`、`/allowlist`、`/install` 完成“自动补齐并安装”，写操作仍走各自原有校验与审计。
- **自动更新（2026-12-29）**：从链接安装的插件默认启用自动更新（`plugin_installations.source_url`/`auto_update`，alembic `f4b5c6d7e8f9` 新增 `source_url`、`auto_update`、`last_checked_at`/`last_check_status`/`last_check_error`、`available_version`/`available_tree_sha256`/`available_permissions` 8 列）。后台线程 `server/hub/plugin_update_worker.py`（`HUB_PLUGIN_UPDATE_CHECK_ENABLED` 默认开、`HUB_PLUGIN_UPDATE_CHECK_SECONDS` 默认 86400 即每天一次，测试环境关闭）周期调用 `process_due_plugin_updates()`，对 `auto_update=True` 且已到期的插件复用 `preview-url` 的 SSRF 防护下载与 `_validate_package_payload`/`_preview_bundle` 校验。**自动升级仅当同时满足**：包名一致、版本高于当前（拒绝降级与同版本改内容）、候选包由与当前安装**同一把已信任未吊销公钥**签名、且声明权限 ⊆ 该插件全部启用白名单条目的权限并集；此时若需更新白名单则新建精确白名单（`created_by=None`，备注 `自动更新：<host>`）并写入 `plugin.auto_upgrade`（`actor_type=system`）与 `plugin.allowlist.add`（`metadata.auto=True`）审计，失败整笔回滚并记录 `error` 不破坏已安装版本。其余情况（权限扩大、换公钥、公钥吊销、降级、同版本内容变化、验签失败、包名不一致）一律 `blocked` 并写入候选版本/权限与中文原因，等待管理员在页面「去确认」（复用链接安装预检确认卡）或人工加白名单后安装；下载/网络/解析失败记为 `error` 并保留已安装版本。`/{name}/settings` 改变 `source_url` 时清空候选与最近检查状态，审计只记 `source_host` 不记完整 URL/签名；控制台「已安装插件」表新增「来源 / 自动更新」（来源截断显示 + 自动更新复选框）与「更新检查」列（未检查/已是最新/发现新版本/需人工确认/已自动更新/检查失败 + 最近检查时间与错误 + 立即更新/去确认按钮）及「检查全部更新」按钮。
- 审计写入 `LifecycleAudit`（`record_workspace_audit`）：`plugin.trust.add`/`revoke`、`plugin.allowlist.add`/`remove`、`plugin.install`/`upgrade`、`plugin.revoke`、`plugin.rollback`、`plugin.settings.update`、`plugin.auto_upgrade`（后台自动升级，`actor_type=system`）。metadata 只记名称、版本、`tree_sha256`、`key_id`、权限列表、来源主机等，**绝不记录源码、签名原文或完整来源 URL**。
- 自动化测试 `server/tests/test_plugins_admin.py` 13 项通过：非管理员 403（含 `preview-url`、`check-updates`、`settings`、`apply-update`）、未信任 key / 未入白名单 / 伪造签名 / 文件篡改 / 路径穿越 / 权限超上限拒绝、profile manifest 写入与滚动重启调用、审计无源码与签名、升级→回滚→磁盘篡改 409→白名单移除 403、撤销清理 manifest、吊销信任 key 拒绝，`plugin_sign.py` CLI 端到端打包安装，以及 `preview-url` 6 项（SSRF/非法 URL、本地 HTTP 服务完整预览→信任→白名单→安装流程与只读性、重定向边界、错误响应与声明/流式体积上限、未知公钥/公钥不匹配/坏签名/吊销/权限超上限、篡改文件/路径穿越/package.json 身份）。自动更新 3 项：链接安装记录 `source_url`/`auto_update` 与设置校验（无来源开启 422、原样清除、审计不出现 URL token）、后台到期检查与自动升级（0.2.0 自动升级含系统审计/白名单/落盘的幂等，`process_due_plugin_updates` 到期判定，关闭自动更新后不跑，手动 `check-updates` 记录候选 `available_version`，`apply-update` 升级）、阻止路径（权限扩大、换公钥、公钥吊销、降级、同版本改 tree、坏签名、包名不一致、HTML 响应错误均 `blocked`/`error` 且 `apply-update` 409 带原因，人工补齐后可安装）。浏览器 E2E 在插件治理页实测链接安装（确认卡、一次确认自动补齐并安装、坏签名阻断）与自动更新列（来源截断/自动更新复选框切换持久化/检查全部更新的失败状态与「去确认」回填）、手动公钥→白名单→安装→撤销通过；全量 pytest 通过。
- **仍未做（有意边界）**：在线插件商店/制品仓库自动发现与版本清单查询（已支持管理员粘贴 http/https 直链由服务端下载预检并一键安装，且后台按来源链接定时检查并自动升级同签名不扩权的新版本；但不集成具体仓库 API，未知新来源、新公钥或扩权版本始终需人工确认；回环/私网/元数据地址始终拒绝）、OS 级沙箱（独立 Unix 用户 / mount namespace / 出网限制）、插件权限在运行期的强制隔离。每用户独立 DSH 进程 + 独立 `DSH_HOME` 仍是唯一运行时隔离边界，插件代码仍以该用户 DSH 进程权限运行。

## 5. macOS 终端插件验证

> 定位（2026-12-24 明确）：macOS 端**不作为中枢，仅以 DSH 插件（设备侧终端）形式存在**——不跑 Hub、不开入站端口，只由本机连接器主动出站轮询任务并 spawn 本地 `dsh` 执行。因此 macOS 真机全量验收**不是功能验收的阻塞项**；自动冒烟结果见 `plugins/aop-terminal/docs/macos-verification.md`。

| 项 | 状态 | 定位与处理口径 |
| --- | --- | --- |
| Keychain Swift helper 编译 | **VM 已通过**（真机未编译） | macOS 15.8.2 VM（x86_64）+ CLT 16.4（Swift 6.1.2）编译 `native/macos-keychain.swift` 成功 |
| `./scripts/macos-smoke.sh` | **VM 已通过**（3/3 测试） | 当次执行时 `test.mjs` 为 3 项；随后新增跨端消息卡片测试后 Windows `node --test` 4/4 通过，VM 未重跑第 4 项 |
| Finder 启动 / `/aop-config dsh-entry` | **非阻塞（配置兜底项）** | 终端执行 `dsh web` 启动时 `process.argv[1]` 可自动识别；只有用 Finder/Dock `.app` 启动且跑远程 `dsh.run` 任务报错时，按提示手动执行一次 `/aop-config dsh-entry <路径>` 即可 |
| App Nap / 合盖唤醒 | **非阻塞（特定运维场景）** | 人在正常用机时 App Nap 不影响 DSH 对话；合盖睡眠断网属物理预期，中枢已有任务超时回收，插件上报有重试退避。仅当要把 Mac 当 24h 无人值守 worker 时，用 `caffeinate -dims` / `pmset` 防睡眠即可，不属于代码验收缺陷 |
| Keychain 首次授权弹窗读取 | **可选手顺手确认项** | `secure-store.js` 写/读 Keychain 失败会 `try/catch` 静默回退 `$DSH_HOME/aop-terminal.secret`（0600 文件），不会崩溃。有真机时可在配对后重启连接器看 `/aop-status` 后端是 `macOS Keychain` 还是 `0600 文件`（两者均可用），1 分钟即可；不用 Keychain helper 则完全无需此项 |

结论：VM 自动化冒烟（Keychain set/get/delete 往返、`Automated macOS checks passed.`）与跨平台共享的纯 Node 测试（Windows 4/4）已覆盖“macOS 作为终端插件”的支持范围；真机场景可按需补测。
