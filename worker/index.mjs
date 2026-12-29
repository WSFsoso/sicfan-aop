import { buildDshChildEnv, runDsh } from "./lib.mjs";

function required(name) {
  const value = process.env[name]?.trim();
  if (!value) throw new Error(`Missing required environment variable: ${name}`);
  return value;
}

const config = {
  baseUrl: required("HUB_BASE_URL").replace(/\/+$/, ""),
  deviceId: required("HUB_DEVICE_ID"),
  deviceKey: required("HUB_DEVICE_KEY"),
  capabilities: new Set(
    (process.env.WORKER_CAPABILITIES ?? "dsh.run")
      .split(",")
      .map((value) => value.trim())
      .filter(Boolean),
  ),
  dshBin: process.env.DSH_BIN ?? "dsh",
  dshHome: required("DSH_HOME"),
  profile: process.env.DSH_PROFILE ?? "headless",
  permissionMode: process.env.DSH_PERMISSION_MODE ?? "workspace-write",
  workspace: process.env.WORKSPACE ?? "/workspace",
  timeoutMs: Number(process.env.DSH_TIMEOUT_SECONDS ?? "900") * 1_000,
  pollMs: Number(process.env.WORKER_POLL_SECONDS ?? "3") * 1_000,
  childEnvAllowlist: (process.env.WORKER_ENV_ALLOWLIST ?? "")
    .split(",")
    .map((value) => value.trim())
    .filter(Boolean),
};

if (!Number.isFinite(config.timeoutMs) || config.timeoutMs < 30_000) {
  throw new Error("DSH_TIMEOUT_SECONDS must be at least 30");
}
if (!Number.isFinite(config.pollMs) || config.pollMs < 1_000) {
  throw new Error("WORKER_POLL_SECONDS must be at least 1");
}

let stopping = false;
let deviceAccessToken = null;
let deviceTokenExpiresAt = 0;

async function refreshDeviceToken() {
  try {
    const response = await fetch(`${config.baseUrl}/api/v1/devices/token`, {
      method: "POST",
      headers: { "X-Device-Key": config.deviceKey },
      signal: AbortSignal.timeout(15_000),
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    deviceAccessToken = data.access_token;
    deviceTokenExpiresAt = Date.now() + Math.max(30, Number(data.expires_in) - 60) * 1_000;
  } catch {
    // Older AOP versions only accept the device key; keep that compatibility path.
    deviceAccessToken = null;
    deviceTokenExpiresAt = 0;
  }
}

async function deviceHeaders() {
  if (!deviceAccessToken || Date.now() >= deviceTokenExpiresAt) await refreshDeviceToken();
  return deviceAccessToken
    ? { Authorization: `Device ${deviceAccessToken}` }
    : { "X-Device-Key": config.deviceKey };
}

process.on("SIGTERM", () => {
  stopping = true;
});
process.on("SIGINT", () => {
  stopping = true;
});

async function hub(path, { method = "GET", body } = {}) {
  const send = async (headers) =>
    fetch(`${config.baseUrl}${path}`, {
      method,
      headers: {
        ...headers,
        ...(body === undefined ? {} : { "Content-Type": "application/json" }),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(30_000),
    });
  let response = await send(await deviceHeaders());
  if (response.status === 401) {
    deviceAccessToken = null;
    deviceTokenExpiresAt = 0;
    response = await send(await deviceHeaders());
  }
  if (!response.ok) {
    const detail = (await response.text()).slice(0, 500);
    throw new Error(`Hub request failed: HTTP ${response.status} ${detail}`);
  }
  if (response.status === 204) return null;
  return response.json();
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function submitResult(taskId, payload, attempts = 5) {
  let lastError;
  for (let attempt = 1; attempt <= attempts; attempt += 1) {
    try {
      return await hub(`/api/v1/device/tasks/${taskId}/result`, {
        method: "POST",
        body: payload,
      });
    } catch (error) {
      lastError = error;
      if (attempt < attempts) await sleep(1_000 * 2 ** (attempt - 1));
    }
  }
  throw lastError;
}

function validPrompt(task) {
  const prompt = task?.payload?.prompt;
  if (typeof prompt !== "string" || prompt.length === 0 || prompt.length > 100_000) {
    throw new Error("Task payload.prompt must contain 1–100000 characters");
  }
  return prompt;
}

async function executeTask(task) {
  await hub(`/api/v1/device/tasks/${task.id}/ack`, { method: "POST" });
  if (!config.capabilities.has(task.kind)) {
    await submitResult(task.id, {
      status: "failed",
      result: { worker: "dsh" },
      error: "Task kind is not enabled on this worker",
    });
    return;
  }

  let prompt;
  try {
    prompt = validPrompt(task);
  } catch (error) {
    await submitResult(task.id, {
      status: "failed",
      result: { worker: "dsh" },
      error: String(error?.message ?? "Invalid task payload").slice(0, 4_000),
    });
    return;
  }
  let output;
  try {
    output = await runDsh({
      bin: config.dshBin,
      profile: config.profile,
      permissionMode: config.permissionMode,
      workspace: config.workspace,
      prompt,
      timeoutMs: config.timeoutMs,
      env: buildDshChildEnv(process.env, config.dshHome, config.childEnvAllowlist),
    });
  } catch (error) {
    await submitResult(task.id, {
      status: "failed",
      result: { worker: "dsh", profile: config.profile },
      error: String(error?.message ?? "DSH execution failed").slice(0, 4_000),
    });
    console.error(`task ${task.id} failed`);
    return;
  }

  if (output.finishReason !== "completed") {
    await submitResult(task.id, {
      status: "failed",
      result: {
        worker: "dsh",
        profile: config.profile,
        dsh_session_id: output.sessionId,
        finish_reason: output.finishReason,
      },
      error: `DSH finished without completion: ${output.finishReason ?? "no reason"}`,
    });
    console.error(`task ${task.id} did not complete`);
    return;
  }

  await submitResult(task.id, {
    status: "succeeded",
    result: {
      worker: "dsh",
      profile: config.profile,
      dsh_session_id: output.sessionId,
      finish_reason: output.finishReason,
    },
    ...(output.text ? { message: output.text } : {}),
  });
  console.log(`task ${task.id} completed`);
}

async function recoverRunning() {
  const tasks = await hub(`/api/v1/devices/${config.deviceId}/tasks`);
  const orphaned = tasks.filter((task) => task.status === "running");
  for (const task of orphaned) {
    await submitResult(task.id, {
      status: "failed",
      result: { worker: "dsh", recovered_after_restart: true },
      error: "Worker restarted before a result was recorded; execution state is unknown",
    });
    console.error(`task ${task.id} marked failed after worker restart`);
  }
}

async function main() {
  await recoverRunning();
  console.log(`dsh worker polling for ${[...config.capabilities].join(", ")}`);
  while (!stopping) {
    try {
      const tasks = await hub(`/api/v1/devices/${config.deviceId}/tasks`);
      for (const task of tasks) {
        if (stopping) break;
        if (task.status !== "queued") continue;
        await executeTask(task);
      }
    } catch (error) {
      console.error(`worker poll failed: ${error?.name ?? "Error"}`);
    }
    if (!stopping) await sleep(config.pollMs);
  }
  console.log("dsh worker stopped");
}

main().catch((error) => {
  console.error(`worker startup failed: ${error?.message ?? "unknown error"}`);
  process.exitCode = 1;
});
