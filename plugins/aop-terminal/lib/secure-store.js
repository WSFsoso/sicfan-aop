import fs from "node:fs";
import path from "node:path";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";

const SECRET_NAME = "aop-terminal.secret";
let activeBackend = null;

function macosHelper() {
  const candidates = [
    process.env.AOP_KEYCHAIN_HELPER,
    path.join(path.dirname(fileURLToPath(import.meta.url)), "native", "aop-keychain"),
    path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "native", "aop-keychain"),
  ].filter(Boolean);
  return candidates.find((candidate) => {
    try { return fs.statSync(candidate).isFile(); } catch { return false; }
  }) || null;
}

function secretPath(home) {
  return path.join(home, SECRET_NAME);
}

async function ensureHome(home) {
  await fs.promises.mkdir(home, { recursive: true, mode: 0o700 });
}

function runWithInput(command, args, input) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, {
      windowsHide: true,
      stdio: ["pipe", "pipe", "pipe"],
      env: { ...process.env, NODE_OPTIONS: "" },
    });
    let stdout = "";
    let stderr = "";
    child.stdout.setEncoding("utf8");
    child.stderr.setEncoding("utf8");
    child.stdout.on("data", (chunk) => { stdout += chunk; });
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    child.on("error", reject);
    child.on("close", (code) => {
      if (code === 0) resolve(stdout);
      else reject(new Error(`${command} exited ${code}: ${stderr.slice(0, 200)}`));
    });
    child.stdin.end(input);
  });
}

function powershell(script, input) {
  const encoded = Buffer.from(script, "utf16le").toString("base64");
  return runWithInput(
    "powershell.exe",
    ["-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
    input,
  );
}

async function protectWindows(home, secret) {
  const script = [
    "Add-Type -AssemblyName System.Security",
    "$raw = [Console]::In.ReadToEnd()",
    "$bytes = [Text.Encoding]::UTF8.GetBytes($raw)",
    "$encrypted = [Security.Cryptography.ProtectedData]::Protect($bytes, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)",
    "[Convert]::ToBase64String($encrypted)",
  ].join("; ");
  const encoded = (await powershell(script, secret)).trim();
  await ensureHome(home);
  const file = secretPath(home);
  await fs.promises.writeFile(file, encoded, { mode: 0o600 });
  try { await fs.promises.chmod(file, 0o600); } catch {}
  activeBackend = "Windows DPAPI";
  return "dpapi";
}

async function unprotectWindows(home) {
  const encoded = await fs.promises.readFile(secretPath(home), "utf8");
  const script = [
    "Add-Type -AssemblyName System.Security",
    "$raw = [Console]::In.ReadToEnd()",
    "$bytes = [Convert]::FromBase64String($raw)",
    "$plain = [Security.Cryptography.ProtectedData]::Unprotect($bytes, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)",
    "[Text.Encoding]::UTF8.GetString($plain)",
  ].join("; ");
  return powershell(script, encoded);
}

async function storeSecretTool(home, deviceId, secret) {  await runWithInput(
    "secret-tool",
    ["store", "--label=SicFAN terminal", "service", "aop-terminal", "device", deviceId],
    secret,
  );
  activeBackend = "Linux Secret Service";
  return "secret-service";
}

async function loadSecretTool(deviceId) {
  return runWithInput(
    "secret-tool",
    ["lookup", "service", "aop-terminal", "device", deviceId],
    "",
  );
}

async function storeMacos(deviceId, secret) {
  const helper = macosHelper();
  if (!helper) throw new Error("macOS Keychain helper is not installed");
  await runWithInput(helper, ["set", deviceId], secret);
  activeBackend = "macOS Keychain";
  return "macos-keychain";
}

async function loadMacos(deviceId) {
  const helper = macosHelper();
  if (!helper) throw new Error("macOS Keychain helper is not installed");
  const secret = (await runWithInput(helper, ["get", deviceId], "")).trim();
  activeBackend = "macOS Keychain";
  return secret;
}

async function deleteMacos(deviceId) {
  const helper = macosHelper();
  if (!helper) return;
  try { await runWithInput(helper, ["delete", deviceId], ""); } catch {}
}

async function fallbackStore(home, secret) {
  await ensureHome(home);
  const file = secretPath(home);
  await fs.promises.writeFile(file, Buffer.from(secret, "utf8").toString("base64"), {
    mode: 0o600,
  });
  try { await fs.promises.chmod(file, 0o600); } catch {}
  activeBackend = "0600 文件";
  return "file";
}

async function fallbackLoad(home) {
  return Buffer.from(await fs.promises.readFile(secretPath(home), "utf8"), "base64").toString("utf8");
}

export async function storeDeviceSecret(home, deviceId, secret) {
  if (process.platform === "win32") {
    try { return await protectWindows(home, secret); } catch {}
  }
  if (process.platform === "linux") {
    try { return await storeSecretTool(home, deviceId, secret); } catch {}
  }
  if (process.platform === "darwin") {
    try { return await storeMacos(deviceId, secret); } catch {}
  }
  return fallbackStore(home, secret);
}

export async function loadDeviceSecret(home, deviceId) {
  if (process.platform === "win32") {
    try {
      const secret = (await unprotectWindows(home)).trim();
      activeBackend = "Windows DPAPI";
      return secret;
    } catch {}
  }
  if (process.platform === "linux") {
    try {
      const secret = (await loadSecretTool(deviceId)).trim();
      if (secret) {
        activeBackend = "Linux Secret Service";
        return secret;
      }
    } catch {}
  }
  if (process.platform === "darwin") {
    try {
      const secret = (await loadMacos(deviceId)).trim();
      if (secret) return secret;
    } catch {}
  }
  try {
    const secret = await fallbackLoad(home);
    activeBackend = "0600 文件";
    return secret;
  } catch { return null; }
}

export async function removeDeviceSecret(home, deviceId) {
  try { await fs.promises.unlink(secretPath(home)); } catch {}
  if (process.platform === "linux") {
    try {
      await runWithInput(
        "secret-tool",
        ["clear", "service", "aop-terminal", "device", deviceId],
        "",
      );
    } catch {}
  }
  if (process.platform === "darwin") await deleteMacos(deviceId);
}

export function secureBackend() {
  if (activeBackend) return activeBackend;
  if (process.platform === "win32") return "Windows DPAPI";
  if (process.platform === "linux") return "Linux Secret Service（不可用时 0600 文件）";
  if (process.platform === "darwin") {
    return macosHelper() ? "macOS Keychain" : "0600 文件（Keychain helper 未安装）";
  }
  return "0600 文件";
}
