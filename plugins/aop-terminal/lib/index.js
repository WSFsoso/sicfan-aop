import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";

import { loadDeviceSecret, secureBackend, storeDeviceSecret } from "./secure-store.js";

export const name = "aop-terminal";
export const inject = ["commands", "tools", "agents", "agentPresets", "agentDefaultModel", "workspaceRegistry"];

const CONFIG_NAME = "aop-terminal.json";
const CONNECTOR = fileURLToPath(new URL("../connector/index.mjs", import.meta.url));
let connectorChild = null;
let connectorLog = null;
let roleInfo = null;
let roleHandle = null;
let rolePreset = null;

function dshHome() {
  return process.env.DSH_HOME?.trim() || path.join(os.homedir(), ".dsh");
}

export function configPath() {
  return path.join(dshHome(), CONFIG_NAME);
}

function normalizeServer(value) {
  let url;
  try {
    url = new URL(value);
  } catch {
    throw new Error("服务器地址必须是 http 或 https URL");
  }
  if (!["http:", "https:"].includes(url.protocol)) {
    throw new Error("服务器地址只支持 http 或 https");
  }
  const local = ["localhost", "127.0.0.1", "::1"].includes(url.hostname);
  if (url.protocol === "http:" && !local) {
    throw new Error("非本机服务器必须使用 HTTPS");
  }
  return url.toString().replace(/\/+$/, "");
}

async function readMetadata() {
  try {
    return JSON.parse(await fs.promises.readFile(configPath(), "utf8"));
  } catch {
    return null;
  }
}

export async function loadConfig() {
  let data = await readMetadata();
  if (!data?.server_url || !data?.device_id) return null;
  if (data.device_key) {
    await storeDeviceSecret(dshHome(), data.device_id, data.device_key);
    delete data.device_key;
    await saveConfig(data);
  }
  const deviceKey = await loadDeviceSecret(dshHome(), data.device_id);
  if (!deviceKey) return null;
  return { ...data, device_key: deviceKey };
}

async function saveConfig(config) {
  const home = dshHome();
  await fs.promises.mkdir(home, { recursive: true, mode: 0o700 });
  const target = configPath();
  const temporary = `${target}.tmp-${process.pid}`;
  const metadata = { ...config };
  delete metadata.device_key;
  await fs.promises.writeFile(temporary, JSON.stringify(metadata, null, 2), { mode: 0o600 });
  await fs.promises.rename(temporary, target);
  try {
    await fs.promises.chmod(target, 0o600);
  } catch {
    // Windows uses ACLs rather than POSIX modes.
  }
}

export async function pairDevice(serverUrl, code, displayName) {
  const server = normalizeServer(serverUrl);
  const response = await fetch(`${server}/api/v1/devices/pair`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      code: code.trim().toUpperCase(),
      name: (displayName || os.hostname()).slice(0, 100),
      platform: process.platform,
      capabilities: ["dsh.run", "shell.exec"],
    }),
    signal: AbortSignal.timeout(30_000),
  });
  let body = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  if (!response.ok) {
    throw new Error(body?.detail || `配对失败（HTTP ${response.status}）`);
  }
  if (!body?.id || !body?.device_key) {
    throw new Error("配对响应缺少设备凭据");
  }
  const previous = await readMetadata();
  const config = {
    server_url: server,
    device_id: body.id,
    device_key: body.device_key,
    device_name: body.name,
    created_at: new Date().toISOString(),
    ...(previous?.dsh_entry ? { dsh_entry: previous.dsh_entry } : {}),
  };
  await storeDeviceSecret(dshHome(), config.device_id, config.device_key);
  await saveConfig(config);
  return config;
}

export async function rotateDeviceKey() {
  const current = await loadConfig();
  if (!current) throw new Error("尚未配对，请先执行 /aop-pair");
  const response = await fetch(`${current.server_url}/api/v1/devices/rotate-key`, {
    method: "POST",
    headers: { "X-Device-Key": current.device_key },
    signal: AbortSignal.timeout(30_000),
  });
  let body = null;
  try { body = await response.json(); } catch {}
  if (!response.ok || !body?.device_key) {
    throw new Error(body?.detail || `轮换失败（HTTP ${response.status}）`);
  }
  stopConnector();
  await storeDeviceSecret(dshHome(), current.device_id, body.device_key);
  await saveConfig(current);
  await startConnector();
  return current;
}

export function statusText(config, running) {
  if (!config) return "尚未配对。请先执行 /aop-pair <服务器URL> <绑定码>。";
  return [
    `服务器：${config.server_url}`,
    `设备：${config.device_name || "terminal"}`,
    `设备 ID：${config.device_id}`,
    `连接器：${running ? "运行中" : "已停止"}`,
    `凭据存储：${secureBackend()}`,
    "设备 Key 已隐藏；角色不能读取或导出该 Key。",
  ].join("\n");
}

function stopConnector() {
  if (connectorChild && connectorChild.exitCode === null) {
    connectorChild.kill("SIGTERM");
  }
  connectorChild = null;
  if (connectorLog) {
    connectorLog.end();
    connectorLog = null;
  }
}

export async function startConnector() {
  if (connectorChild && connectorChild.exitCode === null) return false;
  const config = await loadConfig();
  if (!config) throw new Error("尚未配对，请先执行 /aop-pair");
  const entry = config.dsh_entry?.trim() || process.env.DSH_ENTRY?.trim() || process.argv[1];
  const node = process.env.DSH_NODE_BIN?.trim() || process.execPath;
  if (!entry || !fs.existsSync(entry)) {
    throw new Error("无法确定 DSH CLI 入口，请执行 /aop-config dsh-entry <绝对路径> 或设置 DSH_ENTRY");
  }
  const logPath = path.join(dshHome(), "aop-terminal.log");
  connectorLog = fs.createWriteStream(logPath, { flags: "a", mode: 0o600 });
  connectorChild = spawn(node, [CONNECTOR], {
    cwd: process.cwd(),
    env: {
      ...process.env,
      HUB_BASE_URL: config.server_url,
      HUB_DEVICE_ID: config.device_id,
      HUB_DEVICE_KEY: config.device_key,
      DSH_HOME: dshHome(),
      WORKSPACE: process.cwd(),
      DSH_NODE_BIN: node,
      DSH_ENTRY: entry,
      DSH_PROFILE: process.env.DSH_PROFILE || "headless",
      DSH_PERMISSION_MODE: process.env.DSH_PERMISSION_MODE || "workspace-write",
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  connectorChild.stdout.pipe(connectorLog, { end: false });
  connectorChild.stderr.pipe(connectorLog, { end: false });
  connectorChild.on("exit", () => {
    connectorChild = null;
    if (connectorLog) {
      connectorLog.end();
      connectorLog = null;
    }
  });
  return true;
}

function roleCardText(card) {
  const data = card?.data && typeof card.data === "object" ? card.data : card || {};
  return [
    data.name ? `你的角色是「${data.name}」。` : "",
    data.description || "",
    data.personality ? `性格与风格：${data.personality}` : "",
    data.scenario ? `场景：${data.scenario}` : "",
    data.system_prompt || "",
    data.post_history_instructions || "",
  ].filter(Boolean).join("\n\n");
}

function roleToolNames(ctx) {
  try {
    return ctx.tools?.schemas?.().map((tool) => tool.name) || [];
  } catch {
    return [];
  }
}

function applyRoleToolPolicy(agentCtx, guardCtx, policy) {
  const names = roleToolNames(agentCtx);
  const present = (candidates) => candidates.filter((name) => names.includes(name));
  const fileTools = present([
    "read", "write", "edit", "apply_patch", "str_replace_editor", "read_image", "glob", "grep", "ls",
  ]);
  const terminalTools = present([
    "bash", "pwsh", "terminal_open", "terminal_read", "terminal_send", "terminal_close",
    "terminal_list", "terminal_signal", "user_terminal_list", "user_terminal_read",
  ]);
  const managementTools = present([
    "plugin_manager", "plugin_market", "interrupt_agent", "list_agents", "send_message", "wait_agent",
  ]);
  const deny = [...managementTools];
  if (!policy.terminal) deny.push(...terminalTools);
  if (!policy.allow_subagent) {
    deny.push(...present(["subagent", "subagent_oar", "list_subagent_models", "workflow", "agent_team"]));
  }
  if (policy.files === "none") deny.push(...fileTools);
  if (policy.files === "read") {
    deny.push(...present(["write", "edit", "apply_patch", "str_replace_editor"]));
  }
  const allowed = Array.isArray(policy.allowed_tools) ? policy.allowed_tools : [];
  const allow = allowed.length ? names.filter((name) => allowed.includes(name)) : undefined;
  const filter = {};
  if (allow && allow.length) filter.allow = allow;
  if (deny.length) filter.deny = [...new Set(deny)];
  const disposers = [];
  if (filter.allow || filter.deny) {
    try { disposers.push(agentCtx.tools.restrict(filter)); } catch {}
  }
  const denied = new Set(deny);
  const allowedSet = allow && allow.length ? new Set(allow) : null;
  disposers.push(guardCtx.on("tools/pre-execute", async (exec, next) => {
    if (denied.has(exec.name) || (allowedSet && !allowedSet.has(exec.name))) {
      return { kind: "deny", reason: `Blocked by SicFAN role policy: ${exec.name}` };
    }
    return next();
  }));
  disposers.push(guardCtx.tools.guard((exec) => {
    if (denied.has(exec.name) || (allowedSet && !allowedSet.has(exec.name))) {
      return `Blocked by SicFAN role policy: ${exec.name}`;
    }
    return undefined;
  }));
  return disposers;
}

async function fetchRoleRuntime() {
  const config = await loadConfig();
  if (!config) throw new Error("尚未配对，请先执行 /aop-pair");
  const response = await fetch(`${config.server_url}/api/v1/role/role-runtime`, {
    headers: { "X-Device-Key": config.device_key },
    signal: AbortSignal.timeout(30_000),
  });
  let body = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  if (!response.ok) throw new Error(body?.detail || `读取角色失败（HTTP ${response.status}）`);
  return body;
}

async function fetchRoleToken(config) {
  const response = await fetch(`${config.server_url}/api/v1/role/token`, {
    method: "POST",
    headers: { "X-Device-Key": config.device_key },
    signal: AbortSignal.timeout(30_000),
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) throw new Error(body?.detail || `角色令牌获取失败（HTTP ${response.status}）`);
  return body.access_token;
}

async function fetchRoleProjects(config) {
  const token = await fetchRoleToken(config);
  const response = await fetch(`${config.server_url}/api/v1/role/projects`, {
    headers: { Authorization: `Role ${token}` },
    signal: AbortSignal.timeout(30_000),
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) throw new Error(body?.detail || `角色项目读取失败（HTTP ${response.status}）`);
  return Array.isArray(body) ? body : [];
}

function roleTool(name, description, parameters, execute) {
  return {
    name,
    description,
    parameters,
    output: {
      schema: {
        type: "object",
        properties: { text: { type: "string" } },
        required: ["text"],
        additionalProperties: false,
      },
      render: (_args, value) => [{ type: "text", text: value.text }],
    },
    execute,
  };
}

async function registerRoleTools(agentCtx, serverUrl, deviceKey, projectId) {
  let token = await fetchRoleToken({ server_url: serverUrl, device_key: deviceKey });
  let expiresAt = Date.now() + 14 * 60 * 1000;
  const roleFetch = async (path, options = {}) => {
    if (Date.now() >= expiresAt) {
      token = await fetchRoleToken({ server_url: serverUrl, device_key: deviceKey });
      expiresAt = Date.now() + 14 * 60 * 1000;
    }
    const response = await fetch(`${serverUrl}${path}`, {
      ...options,
      headers: {
        ...(options.headers || {}),
        Authorization: `Role ${token}`,
      },
      signal: AbortSignal.timeout(30_000),
    });
    const body = await response.json().catch(() => null);
    if (!response.ok) throw new Error(body?.detail || `SicFAN 请求失败（HTTP ${response.status}）`);
    return body;
  };
  const textValue = (value) => ({ text: JSON.stringify(value, null, 2) });
  const disposers = [
    agentCtx.tools.register(roleTool(
      "aop_list_projects",
      "List projects bound to this role and their access level.",
      { type: "object", properties: {}, required: [], additionalProperties: false },
      async () => textValue({ projects: await roleFetch("/api/v1/role/projects") }),
    )),
    agentCtx.tools.register(roleTool(
      "aop_list_devices",
      "List the user's authorized terminal devices that can receive dsh.run tasks.",
      { type: "object", properties: {}, required: [], additionalProperties: false },
      async () => textValue({ devices: await roleFetch("/api/v1/role/devices") }),
    )),
    agentCtx.tools.register(roleTool(
      "aop_list_tasks",
      "List this role's terminal tasks and their latest status.",
      { type: "object", properties: {}, required: [], additionalProperties: false },
      async () => textValue({ tasks: await roleFetch("/api/v1/role/tasks") }),
    )),
    agentCtx.tools.register(roleTool(
      "aop_dispatch_task",
      "Dispatch a dsh.run task to one authorized terminal device.",
      {
        type: "object",
        properties: {
          device_id: { type: "string" },
          prompt: { type: "string" },
        },
        required: ["device_id", "prompt"],
        additionalProperties: false,
      },
      async (args) => textValue(await roleFetch("/api/v1/role/tasks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kind: "dsh.run", payload: { prompt: args.prompt }, project_id: projectId || null }),
      })),
    )),
    agentCtx.tools.register(roleTool(
      "aop_task_status",
      "Read one role task's status, result, and error.",
      {
        type: "object",
        properties: { task_id: { type: "string" } },
        required: ["task_id"],
        additionalProperties: false,
      },
      async (args) => textValue(await roleFetch(`/api/v1/role/tasks/${encodeURIComponent(args.task_id)}`)),
    )),
  ];
  return disposers;
}

async function ensureRolePreset(ctx) {
  if (rolePreset) return;
  try {
    rolePreset = await ctx.agentPresets.register({
      id: "aop-role",
      name: "SicFAN Role",
      description: "SicFAN role planner with only task-gateway tools",
      plugins: [],
    });
  } catch (error) {
    if (!String(error?.message || error).includes("Duplicate agent preset")) throw error;
    rolePreset = true;
  }
}

async function startRoleRuntime(ctx, agent) {
  const runtime = await fetchRoleRuntime();
  const config = await loadConfig();
  if (!config) throw new Error("尚未配对，请先执行 /aop-pair");
  await ensureRolePreset(ctx);
  const policy = runtime.policy || {};
  const persona = roleCardText(runtime.card);
  const selection = ctx.agentDefaultModel?.currentSelection?.();
  const projects = await fetchRoleProjects(config);
  const project = projects.find((item) => item.is_default) || projects[0];
  const cwd = project?.workspace_path || agent?.session?.header?.cwd || process.cwd();
  const handle = await ctx.agents.create({
    sessionId: `aop-role-${runtime.role_id}-${Date.now()}`,
    meta: { cwd, agentPreset: "aop-role" },
    agentOptions: selection
      ? {
          provider: selection.provider,
          model: selection.model,
          ...(selection.reasoningEffort ? { reasoningEffort: selection.reasoningEffort } : {}),
        }
      : {},
    setup: async (agentCtx) => {
      await ctx.agentPresets.mount(agentCtx, "aop-role");
      if (persona) {
        agentCtx.systemPrompt.section({
          name: "aop:role-persona",
          order: 200,
          text: persona,
        });
      }
      if (policy.terminal) {
        await registerRoleTools(agentCtx, config.server_url, config.device_key, project?.id);
      }
    },
  });
  const sessionId = handle.agent.session.id;
  try {
    let workspace = ctx.workspaceRegistry.list().find((item) => item.path === cwd);
    if (!workspace) workspace = await ctx.workspaceRegistry.create(cwd, `角色：${runtime.name}`);
    await workspace.attachSession(sessionId);
  } catch {
    // Workspace attachment is best-effort; the Session remains available.
  }
  try {
    if (project) {
      const token = await fetchRoleToken(config);
      await fetch(`${config.server_url}/api/v1/role/sessions`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Role ${token}` },
        body: JSON.stringify({ project_id: project.id, session_id: sessionId, title: `角色：${runtime.name}` }),
        signal: AbortSignal.timeout(30_000),
      });
    }
  } catch {
    // Session registration is best-effort; the DSH Session remains valid.
  }
  try {
    const data = runtime.card?.data && typeof runtime.card.data === "object" ? runtime.card.data : {};
    const greeting = String(data.first_mes || "角色已就绪，等待你的任务。").slice(0, 4000);
    handle.agent.session.append("session/title", {
      title: `角色：${runtime.name}`,
      messageSeqs: [],
      source: { kind: "fallback" },
    });
    handle.agent.session.append("assistant/message", {
      turn: 1,
      step: 1,
      stream: [],
      message: {
        role: "assistant",
        content: [{ type: "text", text: greeting }],
        source: { kind: "aop-role", roleId: runtime.role_id },
        id: sessionId,
      },
    }, { surfaceOp: "append" });
  } catch {
    // A greeting failure must not hide the created Session.
  }
  roleHandle = handle;
  roleInfo = { ...runtime, session_id: sessionId };
  return roleInfo;
}

async function stopRoleRuntime() {
  if (!roleHandle) return false;
  const handle = roleHandle;
  roleHandle = null;
  roleInfo = null;
  await handle.dispose();
  return true;
}

function parsePair(raw) {
  const [server, code, ...rest] = raw.trim().split(/\s+/);
  if (!server || !code) throw new Error("用法：/aop-pair <服务器URL> <绑定码> [设备名]");
  return { server, code, displayName: rest.join(" ") || undefined };
}

function result(text) {
  return { kind: "success", text };
}

function failure(error) {
  return { kind: "error", text: String(error?.message ?? error) };
}

export function cardsText(items, { includeAcked = false } = {}) {
  const visible = (items || []).filter((item) => includeAcked || item.status !== "acked");
  if (!visible.length) return "暂无待处理消息卡片。";
  return visible
    .map((item, index) => {
      const flag = item.status === "acked" ? "已确认" : item.status === "read" ? "已读" : "未读";
      return `[${index + 1}] (${flag}) ${item.title} — ${item.summary || ""}\n    id=${String(item.id).slice(0, 8)}`;
    })
    .join("\n");
}

async function fetchCards(config, includeAcked = false) {
  const query = includeAcked ? "?include_acked=true" : "";
  const response = await fetch(`${config.server_url}/api/v1/device/cards${query}`, {
    headers: { "X-Device-Key": config.device_key },
    signal: AbortSignal.timeout(15_000),
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) throw new Error(body?.detail || `获取消息卡片失败（HTTP ${response.status}）`);
  return body?.items || [];
}

async function ackCardById(config, cardId) {
  const response = await fetch(`${config.server_url}/api/v1/device/cards/${encodeURIComponent(cardId)}/ack`, {
    method: "POST",
    headers: { "X-Device-Key": config.device_key },
    signal: AbortSignal.timeout(15_000),
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) throw new Error(body?.detail || `确认消息卡片失败（HTTP ${response.status}）`);
  return body;
}

export function apply(ctx) {
  ctx.effect(() => () => {
    stopRoleRuntime();
    stopConnector();
  }, "aop-terminal connector lifecycle");
  ctx.commands.register({
    name: "aop-pair",
    description: "使用服务器 URL 和一次性绑定码连接 SicFAN 终端",
    input: { hint: "<server-url> <pairing-code> [device-name]" },
    handler: async ({ rawInput }) => {
      try {
        const parsed = parsePair(rawInput);
        const config = await pairDevice(parsed.server, parsed.code, parsed.displayName);
        await startConnector();
        return result(`终端已绑定 SicFAN：${config.device_name}\n${statusText(config, true)}`);
      } catch (error) {
        return failure(error);
      }
    },
  });
  ctx.commands.register({
    name: "aop-status",
    description: "查看 SicFAN 终端配对与连接状态",
    handler: async () => result(statusText(await loadConfig(), Boolean(connectorChild))),
  });
  ctx.commands.register({
    name: "aop-config",
    description: "配置 DSH CLI 入口路径（macOS/Finder 启动时使用）",
    input: { hint: "dsh-entry <absolute-path>" },
    handler: async ({ rawInput }) => {
      try {
        const input = rawInput.trim();
        if (!input || input === "show") {
          const config = await loadConfig();
          if (!config) return failure(new Error("尚未配对"));
          return result(`DSH 入口：${config.dsh_entry || "未配置"}`);
        }
        const [key, ...rest] = input.split(/\s+/);
        if (key !== "dsh-entry" || !rest.length) {
          return failure(new Error("用法：/aop-config dsh-entry <绝对路径>"));
        }
        const entry = rest.join(" ");
        if (!path.isAbsolute(entry)) return failure(new Error("DSH 入口必须是绝对路径"));
        if (!fs.existsSync(entry) || !fs.statSync(entry).isFile()) {
          return failure(new Error("DSH 入口文件不存在"));
        }
        const config = await loadConfig();
        if (!config) return failure(new Error("尚未配对，请先执行 /aop-pair"));
        config.dsh_entry = entry;
        await saveConfig(config);
        return result(`DSH 入口已更新：${entry}`);
      } catch (error) {
        return failure(error);
      }
    },
  });
  ctx.commands.register({
    name: "aop-rotate",
    description: "轮换当前终端设备 Key，旧 Key 和旧令牌立即失效",
    handler: async () => {
      try {
        await rotateDeviceKey();
        return result("设备 Key 已轮换，旧 Key 和旧令牌已失效");
      } catch (error) {
        return failure(error);
      }
    },
  });
  ctx.commands.register({
    name: "aop-role-start",
    description: "创建独立的 SicFAN 角色 Session",
    handler: async ({ agent }) => {
      try {
        const runtime = await startRoleRuntime(ctx, agent);
        return result(`角色 Session 已启动：${runtime.name}\nSession：${runtime.session_id}\n策略：${JSON.stringify(runtime.policy)}`);
      } catch (error) {
        return failure(error);
      }
    },
  });
  ctx.commands.register({
    name: "aop-role-status",
    description: "查看角色 Runtime 状态",
    handler: async () => result(
      roleHandle ? `角色 Session 运行中：${roleInfo?.name || "unknown"}\nSession：${roleInfo?.session_id || ""}` : "角色 Session 未启动",
    ),
  });
  ctx.commands.register({
    name: "aop-role-stop",
    description: "销毁当前角色 Session",
    handler: async () => {
      try {
        const stopped = await stopRoleRuntime();
        return result(stopped ? "角色 Session 已销毁" : "角色 Session 未运行");
      } catch (error) {
        return failure(error);
      }
    },
  });
  ctx.commands.register({
    name: "aop-connect",
    description: "启动 SicFAN 终端任务连接器",
    handler: async () => {
      try {
        const started = await startConnector();
        return result(started ? "SicFAN 终端连接器已启动" : "SicFAN 终端连接器已在运行");
      } catch (error) {
        return failure(error);
      }
    },
  });
  ctx.commands.register({
    name: "aop-disconnect",
    description: "停止 SicFAN 终端任务连接器",
    handler: async () => {
      stopConnector();
      return result("SicFAN 终端连接器已停止");
    },
  });
  ctx.commands.register({
    name: "aop-cards",
    description: "查看本账号跨端同步的消息卡片（任务/导出/系统状态）",
    input: { hint: "[all]" },
    handler: async ({ rawInput } = { rawInput: "" }) => {
      try {
        const config = await loadConfig();
        if (!config) return failure(new Error("尚未配对，请先执行 /aop-pair"));
        const includeAcked = String(rawInput || "").trim() === "all";
        const items = await fetchCards(config, includeAcked);
        return result(cardsText(items, { includeAcked }));
      } catch (error) {
        return failure(error);
      }
    },
  });
  ctx.commands.register({
    name: "aop-card-ack",
    description: "确认消费消息卡片（序号、完整 ID 或 all）",
    input: { hint: "<序号|card_id|all>" },
    handler: async ({ rawInput }) => {
      try {
        const config = await loadConfig();
        if (!config) return failure(new Error("尚未配对，请先执行 /aop-pair"));
        const target = String(rawInput || "").trim();
        if (!target) return failure(new Error("用法：/aop-card-ack <序号|完整卡片ID|all>"));
        const items = await fetchCards(config, false);
        const targets = [];
        if (target.toLowerCase() === "all") {
          targets.push(...items.filter((item) => item.status !== "acked"));
        } else if (/^\d+$/.test(target)) {
          const picked = items[Number(target) - 1];
          if (!picked) return failure(new Error(`序号超出范围（当前共 ${items.length} 张待确认卡片）`));
          targets.push(picked);
        } else {
          const matches = items.filter((item) => String(item.id).startsWith(target));
          if (!matches.length) return failure(new Error("未找到匹配的卡片 ID"));
          targets.push(...matches);
        }
        for (const item of targets) {
          await ackCardById(config, item.id);
        }
        return result(`已确认 ${targets.length} 张消息卡片。`);
      } catch (error) {
        return failure(error);
      }
    },
  });
}
