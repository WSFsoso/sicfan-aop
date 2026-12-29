import test from "node:test";
import assert from "node:assert/strict";

import { buildDshArgs, buildDshChildEnv, parseDshStream } from "./lib.mjs";

test("builds a one-shot headless command with workspace-write", () => {
  assert.deepEqual(buildDshArgs("headless", "workspace-write"), [
    "--profile",
    "headless",
    "--json",
    "--permission-mode",
    "workspace-write",
    "--approval-policy",
    "never",
    "-",
  ]);
});

test("does not inherit hub device credentials or unrelated secrets into DSH", () => {
  const env = buildDshChildEnv(
    {
      PATH: "/usr/bin",
      HUB_DEVICE_KEY: "dsh_device_secret",
      HUB_DEVICE_ID: "device-id",
      HUB_JWT_SECRET: "hub-secret",
      DEEPSEEK_API_KEY: "model-key",
      PLUGIN_TOKEN: "plugin-token",
    },
    "/dsh-home",
    ["PLUGIN_TOKEN"],
  );
  assert.equal(env.HUB_DEVICE_KEY, undefined);
  assert.equal(env.HUB_DEVICE_ID, undefined);
  assert.equal(env.HUB_JWT_SECRET, undefined);
  assert.equal(env.DEEPSEEK_API_KEY, "model-key");
  assert.equal(env.PLUGIN_TOKEN, "plugin-token");
  assert.equal(env.DSH_HOME, "/dsh-home");
});

test("extracts session, final text and finish reason from NDJSON", () => {
  const stream = [
    JSON.stringify({ type: "session", sessionId: "session-1" }),
    "{not-json}",
    JSON.stringify({ type: "text", text: "partial" }),
    JSON.stringify({
      type: "final",
      sessionId: "session-1",
      reason: { kind: "completed" },
      text: "final answer",
    }),
  ].join("\n");
  const parsed = parseDshStream(stream);
  assert.equal(parsed.sessionId, "session-1");
  assert.equal(parsed.final.text, "final answer");
  assert.equal(parsed.final.reason.kind, "completed");
  assert.equal(parsed.streamError, null);
});

test("retains a stream error when DSH did not produce a final event", () => {
  const parsed = parseDshStream(
    `${JSON.stringify({ type: "error", message: "profile failed to load" })}\n`,
  );
  assert.equal(parsed.final, null);
  assert.equal(parsed.streamError, "profile failed to load");
});
