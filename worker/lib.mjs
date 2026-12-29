import { spawn } from "node:child_process";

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

export function runDsh({
  bin,
  profile,
  permissionMode,
  workspace,
  prompt,
  timeoutMs,
  env,
  maxOutputBytes = 16 * 1024 * 1024,
}) {
  return new Promise((resolve, reject) => {
    const child = spawn(bin, buildDshArgs(profile, permissionMode), {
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
