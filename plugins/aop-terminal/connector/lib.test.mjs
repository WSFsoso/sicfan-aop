import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import {
  buildDshArgs,
  buildShellCommand,
  buildShellEnv,
  resolveInsideWorkspace,
  runShell,
} from "./lib.mjs";

function tempWorkspace() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "aop-shell-test-"));
  fs.mkdirSync(path.join(root, "sub"));
  fs.writeFileSync(path.join(root, "note.txt"), "hello");
  return root;
}

test("buildShellCommand selects a non-interactive shell per platform", () => {
  const posix = buildShellCommand("echo hi", { platform: "linux", env: { SICFAN_SHELL_BIN: "/bin/sh" } });
  assert.equal(posix.command, "/bin/sh");
  assert.deepEqual(posix.args, ["-c", "echo hi"]);
  assert.equal(posix.label, "sh");
  const windows = buildShellCommand("Write-Output hi", { platform: "win32", env: {} });
  assert.equal(windows.command, "powershell.exe");
  assert.ok(windows.args.includes("-NonInteractive"));
  assert.ok(windows.args.at(-1).includes("Write-Output hi"));
  assert.ok(windows.args.at(-1).includes("exit $LASTEXITCODE"));
});

test("buildShellEnv keeps safe variables and strips hub secrets", () => {
  const env = buildShellEnv(
    {
      PATH: "/usr/bin",
      HOME: "/home/user",
      HUB_DEVICE_KEY: "secret-device-key",
      DEEPSEEK_API_KEY: "secret-model-key",
    },
    "/workspace",
    { SICFAN_TASK_ID: "task-1" },
  );
  assert.equal(env.PATH, "/usr/bin");
  assert.equal(env.HOME, "/home/user");
  assert.equal(env.SICFAN_WORKSPACE, "/workspace");
  assert.equal(env.SICFAN_TASK_ID, "task-1");
  assert.equal(env.HUB_DEVICE_KEY, undefined);
  assert.equal(env.DEEPSEEK_API_KEY, undefined);
});

test("resolveInsideWorkspace rejects traversal, absolute paths and symlink escapes", () => {
  const workspace = tempWorkspace();
  try {
    assert.equal(resolveInsideWorkspace(workspace, "sub").relative, "sub");
    assert.equal(resolveInsideWorkspace(workspace, "").relative, "");
    assert.throws(() => resolveInsideWorkspace(workspace, "../"), /escapes|relative/i);
    assert.throws(() => resolveInsideWorkspace(workspace, "/etc"), /relative/i);
    assert.throws(() => resolveInsideWorkspace(workspace, "missing"), /does not exist/i);
    assert.throws(
      () => resolveInsideWorkspace(workspace, "", { allowRoot: false }),
      /workspace root/i,
    );
    if (process.platform !== "win32") {
      fs.symlinkSync(os.tmpdir(), path.join(workspace, "escape"));
      assert.throws(() => resolveInsideWorkspace(workspace, "escape"), /escapes/i);
    }
  } finally {
    fs.rmSync(workspace, { recursive: true, force: true });
  }
});

test("runShell captures stdout, stderr and exit codes", async () => {
  const workspace = tempWorkspace();
  try {
    const env = buildShellEnv(process.env, workspace);
    const ok = await runShell({
      command: `node -e "process.stdout.write('out-ok'); process.stderr.write('err-ok')"`,
      cwd: workspace,
      timeoutMs: 15_000,
      env,
    });
    assert.equal(ok.timedOut, false);
    assert.equal(ok.exitCode, 0);
    assert.equal(ok.stdout, "out-ok");
    assert.equal(ok.stderr, "err-ok");
    const failed = await runShell({
      command: `node -e "process.exit(3)"`,
      cwd: workspace,
      timeoutMs: 15_000,
      env,
    });
    assert.equal(failed.timedOut, false);
    assert.equal(failed.exitCode, 3);
    assert.ok(failed.durationMs >= 0);
  } finally {
    fs.rmSync(workspace, { recursive: true, force: true });
  }
});

test("runShell truncates oversized output and enforces timeouts", async () => {
  const workspace = tempWorkspace();
  try {
    const env = buildShellEnv(process.env, workspace);
    const truncated = await runShell({
      command: `node -e "process.stdout.write('abcdefghij')"`,
      cwd: workspace,
      timeoutMs: 15_000,
      env,
      maxStdoutBytes: 4,
    });
    assert.equal(truncated.stdout, "abcd");
    assert.equal(truncated.stdoutTruncated, true);
    const timedOut = await runShell({
      command: `node -e "setTimeout(() => {}, 10000)"`,
      cwd: workspace,
      timeoutMs: 700,
      env,
    });
    assert.equal(timedOut.timedOut, true);
    assert.ok(timedOut.durationMs < 8_000);
  } finally {
    fs.rmSync(workspace, { recursive: true, force: true });
  }
});
