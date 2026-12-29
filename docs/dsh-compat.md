# DSH 上游兼容矩阵

SicFAN 围绕 DeepSeek Harness（DSH，npm 包 `@deepseek-ai/dsh`）构建，DSH 仍处于
developer preview，CLI、profile 格式与插件接口都可能出现破坏性变更。本文定义
“适配哪个版本、依赖哪些契约、怎么验证、怎么升级”的唯一规则。

## 单一事实源

版本清单在 [`compat/dsh-matrix.json`](../compat/dsh-matrix.json)：

```json
{
  "schema": 1,
  "node": { "verified": "24.22.3", "min": "24.9.0" },
  "dsh": {
    "pinned": "0.2.2-rc.3",
    "supported": ["0.2.2-rc.3"],
    "verified": { "0.2.2-rc.3": ["ubuntu-24.04", "windows-11"] },
    "blocked": {}
  }
}
```

- `pinned`：生产锁定版本，精确匹配；`supported` 是允许启动的全部精确版本。
- `verified`：已有真机/真实验收证据的版本 → 平台列表。
- `blocked`：已知不兼容版本 → 症状/最早断点（只做记录，不得留在 `supported`）。
- 以下位置必须与 `pinned`/`node.verified` 一致，由
  `server/tests/test_dsh_compat.py::test_packaging_files_match_matrix` 断言：
  `server/Dockerfile.dsh`、`worker/Dockerfile`、`worker/Dockerfile.web`、
  `plugins/plugin-lock.json`。`simulation/setup_dsh_runtime.py` 与
  `scripts/plugin_lock.py` 直接读取矩阵。

## 契约面（矩阵要守住的 8 个接触点）

| # | 接触点 | 代码位置 | 断言 |
|---|---|---|---|
| 1 | 版本与 CLI 参数 | `server/hub/dsh_compat.py`、`supervisor.py` | `--version` 精确等于 `supported` 之一；`web --no-open --host --port --public-url --trusted-host` 可用 |
| 2 | 启动就绪信号 | `supervisor.py` `DSH_WEB_LINE` | stdout 出现 `dsh web: <url>?token=<token>` |
| 3 | Web 认证 | `workspace_gateway.py` | `GET /?token=` 返回 3xx 且 `Set-Cookie: dsh-auth-*; HttpOnly; SameSite=Strict`；认证后 `GET /` 200；未认证被拒 |
| 4 | WebSocket | `workspace_gateway.py` | `/api/remote.mux` 握手 101 |
| 5 | 子进程环境 | `supervisor.py` `_child_env` | `DSH_HOME/HOME/XDG_*/DEEPSEEK_API_KEY/DEEPSEEK_BASE_URL` 生效；不继承 `NODE_OPTIONS` 与 `HUB_*` |
| 6 | 文件格式 | `model_credentials.py`、`plugins_admin.py` | `$DSH_HOME/.credentials.yaml` 为 `version: 1` + `refs`；`profiles/*/package.json` 的 `dsh.profile.bundles` 可改写并生效；`cordis.patch.yml` 的 `insert` 格式 |
| 7 | 插件 API | `plugins/aop-terminal` | `export const name`、`inject = [commands, tools, agents, agentPresets, agentDefaultModel, workspaceRegistry]`、`apply(ctx)`、`package.json#dsh.bundle.patch` |
| 8 | Headless 协议 | `worker/lib.mjs` | `--profile headless --json --permission-mode <mode> --approval-policy never -`，NDJSON 事件 `session` / `final` / `error` |

## 运行时强制校验

`hub.supervisor.start_instance` 在每次启动受管 DSH 之前调用
`hub.dsh_compat.check_runtime(node_bin, entry)`：

1. 执行 `node --version` 与 `node <entry> --version`（不继承 `NODE_OPTIONS`）。
2. 版本不在 `supported` 或 Node 低于 `node.min` → 抛出 `DshCompatError`，实例标记
   `error`，`last_error` 记录“期望 vs 实际”，不会带着未知版本静默启动。
3. 通过后把 `dsh_version` / `node_version` 写入 `workspace_instances`（Alembic
   `c1d2e3f4a5b6`），并随 `GET /api/v1/admin/dsh/instances` 返回。
4. 应急放行：`HUB_DSH_COMPAT_ENFORCE=0`（仍探测并记录版本，仅跳过拒启）。

## 验证分层

| 层 | 内容 | 触发 |
|---|---|---|
| L0 | 矩阵格式、Dockerfile/插件锁一致性、pytest 单元 | 每个 PR（`ci.yml`） |
| L1 | `scripts/compat_smoke.py`：真实 DSH 进程（回环端口、临时 DSH_HOME），验证第 2–4、8 项契约，不调模型 | `.github/workflows/dsh-compat.yml`（PR 改动相关路径、每周定时、手动） |
| L2 | supervisor + 网关 + 真实 DSH 全链路、启动/停止/重启/崩溃恢复 | 升级前手动（完整链路分离部署 E2E） |
| L3 | Ubuntu 24.04 + Windows 真机验收，结果回填 `verified` | 发版前人工 |

本地运行冒烟（需已安装 DSH 与 `websockets`）：

```bash
server/.venv/Scripts/python.exe scripts/compat_smoke.py --dsh 0.2.2-rc.3 --json
# Linux 服务器
python3 scripts/compat_smoke.py --dsh 0.2.2-rc.3 --timeout 240 --json
```

## 升级 SOP

1. **发现**：每周检查 `npm view @deepseek-ai/dsh versions --json` 与上游
   `docs/upgrade-guide/` 是否新增 `v<版本>/` 目录；两者任一变化就开升级任务。
2. **归类**：阅读 `v<当前 pinned 版本>/` 升级指南，把条目按上表 8 个接触点打标，
   列出受影响的代码与文档。
3. **并存安装**：把候选版本安装到独立前缀（如
   `.runtime/dsh-<version>/`，或 CI 的全局安装），不覆盖 `pinned`。用
   `HUB_DSH_NODE_BIN` / `HUB_DSH_ENTRY_BIN` 指向候选组合，跑 L1 与 L2。
4. **准入**：矩阵 `supported` 增加候选版本、补 `verified` 平台；执行
   `python scripts/plugin_lock.py generate` 重锁插件清单；将
   `server/Dockerfile.dsh` / `worker/Dockerfile*` 与矩阵同步。
5. **灰度**：单个用户把 `HUB_DSH_ENTRY_BIN` 指到候选目录并重启实例验证，再全量；
   确认后把 `pinned` 前移到新版本、旧版留在 `supported`。
6. **回滚**：把 `HUB_DSH_ENTRY_BIN` 指回旧版本目录并重启实例（不改数据库）；
   服务级回滚沿用 `scripts/ubuntu_release.py` 的自动回滚与 `ROLLBACK_OK`。
7. **记录**：在 `compat/dsh-matrix.json` 的 `updated_at` 与 `verified` 记录日期与
   平台；不兼容版本写入 `blocked` 并注明症状。
