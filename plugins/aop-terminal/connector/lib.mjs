import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

export function buildDshArgs(profile, permissionMode) {
  return [
    "--profile",
    profile,
    "--json",
    "--permission-mode",
    permissionMode,
    "--approval-policy",
    "never",
    "-",
  ];
}

const SAFE_INHERITED_ENV = [
  "PATH",
  "LANG",
  "LANGUAGE",
  "LC_ALL",
  "TZ",
  "TERM",
  "DEEPSEEK_API_KEY",
  "DEEPSEEK_BASE_URL",
  "DSH_MODEL",
  "DSH_SYSTEM_PROMPT",
  "HTTP_PROXY",
  "HTTPS_PROXY",
  "NO_PROXY",
  "NODE_EXTRA_CA_CERTS",
  "SSL_CERT_FILE",
];

export function buildDshChildEnv(source, dshHome, extraNames = []) {
  const env = {
    PATH: source.PATH ?? "/usr/local/bin:/usr/bin:/bin",
    HOME: dshHome,
    DSH_HOME: dshHome,
    XDG_CACHE_HOME: `${dshHome}/.cache`,
    TMPDIR: "/tmp",
  };
  for (const name of [...SAFE_INHERITED_ENV, ...extraNames]) {
    if (source[name] !== undefined) env[name] = source[name];
  }
  return env;
}

export function parseDshStream(text) {
  let sessionId = null;
  let final = null;
  let streamError = null;
  for (const line of text.split(/\r?\n/)) {
    if (!line.trim()) continue;
    let event;
    try {
      event = JSON.parse(line);
    } catch {
      continue;
    }
    if (event?.type === "session" && typeof event.sessionId === "string") {
      sessionId = event.sessionId;
    } else if (event?.type === "final") {
      final = event;
    } else if (event?.type === "error") {
      streamError = typeof event.message === "string" ? event.message : "DSH stream error";
    }
  }
  return { sessionId, final, streamError };
}

export function buildDshCommand(bin, node, entry) {
  if (entry) {
    return { command: node || process.execPath, args: [entry] };
  }
  return { command: bin, args: [] };
}

export function runDsh({
  bin,
  node,
  entry,
  profile,
  permissionMode,
  workspace,
  prompt,
  timeoutMs,
  env,
  maxOutputBytes = 16 * 1024 * 1024,
}) {
  return new Promise((resolve, reject) => {
    const resolved = buildDshCommand(bin, node, entry);
    const child = spawn(resolved.command, [...resolved.args, ...buildDshArgs(profile, permissionMode)], {
      cwd: workspace,
      env,
      stdio: ["pipe", "pipe", "pipe"],
    });
    const stdout = [];
    let stdoutBytes = 0;
    let timedOut = false;
    let overflowed = false;
    let settled = false;

    const timer = setTimeout(() => {
      timedOut = true;
      child.kill("SIGTERM");
      setTimeout(() => child.kill("SIGKILL"), 5_000).unref();
    }, timeoutMs);
    timer.unref();

    child.stdout.on("data", (chunk) => {
      stdoutBytes += chunk.length;
      if (stdoutBytes > maxOutputBytes) {
        overflowed = true;
        child.kill("SIGKILL");
        return;
      }
      stdout.push(chunk);
    });
    child.stderr.resume();
    child.stdin.on("error", () => {});
    child.stdin.end(prompt);

    child.on("error", (error) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      reject(new Error(`Unable to start DSH: ${error.message}`));
    });

    child.on("close", (code, signal) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if (timedOut) {
        reject(new Error("DSH execution timed out"));
        return;
      }
      if (overflowed) {
        reject(new Error("DSH output exceeded the worker limit"));
        return;
      }
      const parsed = parseDshStream(Buffer.concat(stdout).toString("utf8"));
      if (code !== 0) {
        reject(
          new Error(
            parsed.streamError ?? `DSH exited with code ${code ?? "unknown"}${signal ? ` (${signal})` : ""}`,
          ),
        );
        return;
      }
      if (parsed.final === null) {
        reject(new Error(parsed.streamError ?? "DSH produced no final event"));
        return;
      }
      resolve({
        text: typeof parsed.final.text === "string" ? parsed.final.text : "",
        sessionId:
          typeof parsed.final.sessionId === "string" ? parsed.final.sessionId : parsed.sessionId,
        finishReason: parsed.final.reason?.kind ?? null,
      });
    });
  });
}

const SHELL_SAFE_ENV = [
  "PATH",
  "HOME",
  "USERPROFILE",
  "LANG",
  "LANGUAGE",
  "LC_ALL",
  "TZ",
  "TERM",
  "HTTP_PROXY",
  "HTTPS_PROXY",
  "NO_PROXY",
  "NODE_EXTRA_CA_CERTS",
  "SSL_CERT_FILE",
  "SystemRoot",
  "SYSTEMROOT",
  "windir",
  "ComSpec",
  "COMSPEC",
  "PATHEXT",
  "APPDATA",
  "LOCALAPPDATA",
  "ProgramFiles",
  "ProgramFiles(x86)",
  "ProgramData",
  "TEMP",
  "TMP",
  "TMPDIR",
  "NUMBER_OF_PROCESSORS",
  "USERNAME",
  "USER",
];

export function buildShellEnv(source, workspace, extra = {}) {
  const env = { ...extra };
  for (const name of SHELL_SAFE_ENV) {
    if (source[name] !== undefined) env[name] = source[name];
  }
  if (env.PATH === undefined) env.PATH = "/usr/local/bin:/usr/bin:/bin";
  if (env.HOME === undefined && env.USERPROFILE === undefined) env.HOME = workspace;
  env.SICFAN_WORKSPACE = workspace;
  return env;
}

export function resolveInsideWorkspace(workspace, relative = "", { allowRoot = true } = {}) {
  const base = fs.realpathSync(workspace);
  const raw = typeof relative === "string" ? relative.trim() : "";
  if (raw.includes("\x00")) throw new Error("Path contains invalid characters");
  if (path.isAbsolute(raw) || /^[A-Za-z]:/.test(raw) || raw.startsWith("\\\\")) {
    throw new Error("Path must be relative to the workspace");
  }
  const candidate = path.resolve(base, raw || ".");
  const lexical = path.relative(base, candidate);
  if (lexical.startsWith("..") || path.isAbsolute(lexical)) {
    throw new Error("Path escapes the workspace");
  }
  if (!fs.existsSync(candidate)) throw new Error("Path does not exist");
  const real = fs.realpathSync(candidate);
  const rel = path.relative(base, real);
  if (rel.startsWith("..") || path.isAbsolute(rel)) {
    throw new Error("Path escapes the workspace");
  }
  if (!allowRoot && rel === "") throw new Error("Path must not be the workspace root");
  return { path: real, relative: rel ? rel.split(path.sep).join("/") : "" };
}

export function buildShellCommand(command, { platform = process.platform, env = process.env } = {}) {
  if (platform === "win32") {
    const bin = env.SICFAN_SHELL_BIN?.trim() || "powershell.exe";
    // Windows PowerShell 5.1 returns 0 for a native command unless the
    // script exits with $LASTEXITCODE; preserve the command's exit status.
    const script = [
      command,
      "if ($null -ne $LASTEXITCODE) { exit $LASTEXITCODE }",
      "elseif (-not $?) { exit 1 }",
    ].join("\n");
    return {
      command: bin,
      args: ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
      label: path.basename(bin).replace(/\.exe$/i, ""),
    };
  }
  const configured = env.SICFAN_SHELL_BIN?.trim();
  const bin = configured || (fs.existsSync("/bin/bash") ? "/bin/bash" : "/bin/sh");
  const args = [...(path.basename(bin).startsWith("bash") ? ["--noprofile", "--norc"] : []), "-c", command];
  return { command: bin, args, label: path.basename(bin) };
}

function killShellTree(child, signal = "SIGTERM") {
  if (!child.pid) return;
  if (process.platform === "win32") {
    try {
      spawn("taskkill", ["/pid", String(child.pid), "/T", "/F"], {
        stdio: "ignore",
        windowsHide: true,
      });
    } catch {
      try {
        child.kill();
      } catch {}
    }
    return;
  }
  try {
    process.kill(-child.pid, signal);
  } catch {
    try {
      child.kill(signal);
    } catch {}
  }
}

function appendLimited(chunks, state, chunk, limit) {
  state.total += chunk.length;
  if (state.size >= limit) {
    state.truncated = true;
    return;
  }
  const remaining = limit - state.size;
  const piece = chunk.length > remaining ? chunk.subarray(0, remaining) : chunk;
  chunks.push(piece);
  state.size += piece.length;
  if (piece.length < chunk.length) state.truncated = true;
}

export function runShell({
  command,
  cwd,
  timeoutMs,
  env,
  platform = process.platform,
  maxStdoutBytes = 256 * 1024,
  maxStderrBytes = 128 * 1024,
}) {
  return new Promise((resolve, reject) => {
    const resolved = buildShellCommand(command, { platform, env });
    const startedAt = Date.now();
    const child = spawn(resolved.command, resolved.args, {
      cwd,
      env,
      stdio: ["ignore", "pipe", "pipe"],
      windowsHide: true,
      detached: platform !== "win32",
    });
    const stdoutChunks = [];
    const stderrChunks = [];
    const stdoutState = { total: 0, size: 0, truncated: false };
    const stderrState = { total: 0, size: 0, truncated: false };
    let timedOut = false;
    let settled = false;

    const timer = setTimeout(() => {
      timedOut = true;
      killShellTree(child, "SIGTERM");
      setTimeout(() => killShellTree(child, "SIGKILL"), 3_000).unref();
    }, timeoutMs);
    timer.unref();

    child.stdout.on("data", (chunk) => {
      appendLimited(stdoutChunks, stdoutState, chunk, maxStdoutBytes);
    });
    child.stderr.on("data", (chunk) => {
      appendLimited(stderrChunks, stderrState, chunk, maxStderrBytes);
    });
    child.on("error", (error) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      reject(new Error(`Unable to start shell: ${error.message}`));
    });
    child.on("close", (code, signal) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      resolve({
        exitCode: code,
        signal: signal ?? null,
        timedOut,
        stdout: Buffer.concat(stdoutChunks).toString("utf8"),
        stderr: Buffer.concat(stderrChunks).toString("utf8"),
        stdoutTruncated: stdoutState.truncated,
        stderrTruncated: stderrState.truncated,
        durationMs: Date.now() - startedAt,
        shell: resolved.label,
      });
    });
  });
}
