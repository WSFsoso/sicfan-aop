import fs from "node:fs";
import path from "node:path";

import {
  buildDshChildEnv,
  buildShellEnv,
  resolveInsideWorkspace,
  runDsh,
  runShell,
} from "./lib.mjs";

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
    (process.env.WORKER_CAPABILITIES ?? "dsh.run,shell.exec")
      .split(",")
      .map((value) => value.trim())
      .filter(Boolean),
  ),
  dshBin: process.env.DSH_BIN ?? "dsh",
  dshNode: process.env.DSH_NODE_BIN,
  dshEntry: process.env.DSH_ENTRY,
  dshHome: required("DSH_HOME"),
  profile: process.env.DSH_PROFILE ?? "headless",
  permissionMode: process.env.DSH_PERMISSION_MODE ?? "workspace-write",
  workspace: process.env.WORKSPACE ?? "/workspace",
  timeoutMs: Number(process.env.DSH_TIMEOUT_SECONDS ?? "900") * 1_000,
  shellTimeoutMs: Number(process.env.SHELL_TIMEOUT_SECONDS ?? "300") * 1_000,
  shellMaxOutputBytes: Number(process.env.SHELL_MAX_OUTPUT_BYTES ?? String(256 * 1024)),
  artifactMaxBytes: Number(process.env.SHELL_ARTIFACT_MAX_BYTES ?? String(10 * 1024 * 1024)),
  pollMs: Number(process.env.WORKER_POLL_SECONDS ?? "3") * 1_000,
  childEnvAllowlist: (process.env.WORKER_ENV_ALLOWLIST ?? "")
    .split(",")
    .map((value) => value.trim())
    .filter(Boolean),
};

if (!Number.isFinite(config.timeoutMs) || config.timeoutMs < 30_000) {
  throw new Error("DSH_TIMEOUT_SECONDS must be at least 30");
}
if (!Number.isFinite(config.shellTimeoutMs) || config.shellTimeoutMs < 1_000) {
  throw new Error("SHELL_TIMEOUT_SECONDS must be at least 1");
}
if (!Number.isFinite(config.shellMaxOutputBytes) || config.shellMaxOutputBytes < 1_024) {
  throw new Error("SHELL_MAX_OUTPUT_BYTES must be at least 1024");
}
if (!Number.isFinite(config.artifactMaxBytes) || config.artifactMaxBytes < 1_024) {
  throw new Error("SHELL_ARTIFACT_MAX_BYTES must be at least 1024");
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

async function uploadArtifact(taskId, name, data) {
  const send = async (headers) =>
    fetch(
      `${config.baseUrl}/api/v1/device/tasks/${taskId}/artifacts?name=${encodeURIComponent(name)}`,
      {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/octet-stream" },
        body: data,
        signal: AbortSignal.timeout(60_000),
      },
    );
  let response = await send(await deviceHeaders());
  if (response.status === 401) {
    deviceAccessToken = null;
    deviceTokenExpiresAt = 0;
    response = await send(await deviceHeaders());
  }
  if (!response.ok) {
    const detail = (await response.text()).slice(0, 500);
    throw new Error(`Artifact upload failed: HTTP ${response.status} ${detail}`);
  }
  return response.json();
}

async function uploadTaskArtifacts(task, cwdRelative, outputFiles) {
  const artifacts = [];
  const errors = [];
  if (!outputFiles.length) return { artifacts, errors };
  if (!task.project_id) {
    errors.push("Task is not linked to a project; output files were not uploaded");
    return { artifacts, errors };
  }
  for (const relPath of outputFiles) {
    try {
      if (path.isAbsolute(relPath) || /^[A-Za-z]:/.test(relPath)) {
        throw new Error(`${relPath} must be a relative path`);
      }
      const normalized = relPath.replace(/\\/g, "/");
      const targetRel = cwdRelative ? `${cwdRelative}/${normalized}` : normalized;
      const resolved = resolveInsideWorkspace(config.workspace, targetRel, {
        allowRoot: false,
      });
      const stat = fs.statSync(resolved.path);
      if (!stat.isFile()) throw new Error(`${relPath} is not a regular file`);
      if (stat.size > config.artifactMaxBytes) {
        throw new Error(
          `${relPath} exceeds the artifact size limit (${config.artifactMaxBytes} bytes)`,
        );
      }
      const data = await fs.promises.readFile(resolved.path);
      const entry = await uploadArtifact(task.id, path.basename(resolved.path), data);
      artifacts.push({ name: entry.name, path: entry.path, size: entry.size });
    } catch (error) {
      errors.push(`${relPath}: ${String(error?.message ?? "upload failed")}`.slice(0, 1_000));
    }
  }
  return { artifacts, errors };
}

function validShellTask(task) {
  const payload = task?.payload;
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new Error("Task payload must be an object");
  }
  const command = payload.command;
  if (typeof command !== "string" || !command.trim() || command.length > 20_000) {
    throw new Error("Task payload.command must contain 1–20000 characters");
  }
  if (payload.cwd !== undefined && typeof payload.cwd !== "string") {
    throw new Error("Task payload.cwd must be a string");
  }
  const cwd = typeof payload.cwd === "string" ? payload.cwd.trim() : "";
  let timeoutSeconds = config.shellTimeoutMs / 1_000;
  if (payload.timeout_seconds !== undefined) {
    const value = Number(payload.timeout_seconds);
    if (!Number.isFinite(value) || value <= 0) {
      throw new Error("Task payload.timeout_seconds must be a positive number");
    }
    timeoutSeconds = Math.min(value, config.shellTimeoutMs / 1_000);
  }
  let outputFiles = [];
  if (payload.output_files !== undefined) {
    if (
      !Array.isArray(payload.output_files) ||
      payload.output_files.length > 20 ||
      payload.output_files.some(
        (item) => typeof item !== "string" || !item.trim() || item.length > 512,
      )
    ) {
      throw new Error("Task payload.output_files must contain at most 20 relative paths");
    }
    outputFiles = payload.output_files.map((item) => item.trim());
  }
  return {
    command,
    cwd,
    timeoutMs: Math.max(1_000, Math.round(timeoutSeconds * 1_000)),
    outputFiles,
  };
}

function shellResultBase(cwdRelative, shell = null) {
  return {
    worker: "shell",
    platform: process.platform,
    ...(shell ? { shell } : {}),
    cwd: cwdRelative || ".",
  };
}

async function executeShellTask(task) {
  let input;
  try {
    input = validShellTask(task);
  } catch (error) {
    await submitResult(task.id, {
      status: "failed",
      result: { worker: "shell" },
      error: String(error?.message ?? "Invalid task payload").slice(0, 4_000),
    });
    return;
  }
  let cwd;
  try {
    cwd = resolveInsideWorkspace(config.workspace, input.cwd);
    if (!fs.statSync(cwd.path).isDirectory()) throw new Error("Task cwd is not a directory");
  } catch (error) {
    await submitResult(task.id, {
      status: "failed",
      result: { worker: "shell" },
      error: String(error?.message ?? "Invalid task cwd").slice(0, 4_000),
    });
    return;
  }
  let run;
  try {
    const workspaceRoot = fs.realpathSync(config.workspace);
    run = await runShell({
      command: input.command,
      cwd: cwd.path,
      timeoutMs: input.timeoutMs,
      env: buildShellEnv(process.env, workspaceRoot, {
        SICFAN_TASK_ID: task.id,
        SICFAN_PROJECT_ID: task.project_id || "",
      }),
      maxStdoutBytes: config.shellMaxOutputBytes,
      maxStderrBytes: Math.min(128 * 1024, config.shellMaxOutputBytes),
    });
  } catch (error) {
    await submitResult(task.id, {
      status: "failed",
      result: shellResultBase(cwd.relative),
      error: String(error?.message ?? "Shell execution failed").slice(0, 4_000),
    });
    console.error(`task ${task.id} shell failed to start`);
    return;
  }
  const { artifacts, errors: artifactErrors } = await uploadTaskArtifacts(
    task,
    cwd.relative,
    input.outputFiles,
  );
  const failed = run.timedOut || run.exitCode !== 0;
  const error = run.timedOut
    ? `Command timed out after ${Math.round(input.timeoutMs / 1_000)}s`
    : run.exitCode !== 0
      ? `Command exited with code ${run.exitCode ?? "unknown"}${run.signal ? ` (${run.signal})` : ""}`
      : null;
  const result = {
    ...shellResultBase(cwd.relative, run.shell),
    exit_code: run.exitCode,
    timed_out: run.timedOut,
    duration_ms: run.durationMs,
    stdout: run.stdout.slice(0, 200_000),
    stderr: run.stderr.slice(0, 100_000),
    stdout_truncated: run.stdoutTruncated || run.stdout.length > 200_000,
    stderr_truncated: run.stderrTruncated || run.stderr.length > 100_000,
    artifacts,
    ...(artifactErrors.length ? { artifact_errors: artifactErrors } : {}),
  };
  await submitResult(
    task.id,
    failed ? { status: "failed", result, error } : { status: "succeeded", result },
  );
  console.log(`task ${task.id} shell ${failed ? "failed" : "completed"} (exit ${run.exitCode ?? "none"})`);
}

async function executeDshTask(task) {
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
      node: config.dshNode,
      entry: config.dshEntry,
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
      output: output.text ? output.text.slice(0, 20_000) : null,
    },
    ...(output.text ? { message: output.text } : {}),
  });
  console.log(`task ${task.id} completed`);
}

async function executeTask(task) {
  await hub(`/api/v1/device/tasks/${task.id}/ack`, { method: "POST" });
  if (!config.capabilities.has(task.kind)) {
    await submitResult(task.id, {
      status: "failed",
      result: { worker: task.kind === "shell.exec" ? "shell" : "dsh" },
      error: "Task kind is not enabled on this worker",
    });
    return;
  }
  if (task.kind === "shell.exec") {
    await executeShellTask(task);
    return;
  }
  await executeDshTask(task);
}

async function recoverRunning() {
  const tasks = await hub(`/api/v1/devices/${config.deviceId}/tasks`);
  const orphaned = tasks.filter((task) => task.status === "running");
  for (const task of orphaned) {
    await submitResult(task.id, {
      status: "failed",
      result: {
        worker: task.kind === "shell.exec" ? "shell" : "dsh",
        recovered_after_restart: true,
      },
      error: "Worker restarted before a result was recorded; execution state is unknown",
    });
    console.error(`task ${task.id} marked failed after worker restart`);
  }
}

async function main() {
  await recoverRunning();
  console.log(`terminal worker polling for ${[...config.capabilities].join(", ")}`);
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
  console.log("terminal worker stopped");
}

main().catch((error) => {
  console.error(`worker startup failed: ${error?.message ?? "unknown error"}`);
  process.exitCode = 1;
});
