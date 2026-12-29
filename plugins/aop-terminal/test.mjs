import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import { apply, cardsText, configPath, loadConfig, pairDevice, statusText } from "./lib/index.js";

test("registers the terminal commands", () => {
  const names = [];
  const cleanups = [];
  apply({
    commands: { register: (definition) => names.push(definition.name) },
    effect: (factory) => cleanups.push(factory()),
  });
  assert.deepEqual(names, ["aop-pair", "aop-status", "aop-config", "aop-rotate", "aop-role-start", "aop-role-status", "aop-role-stop", "aop-connect", "aop-disconnect", "aop-cards", "aop-card-ack"]);
  assert.equal(cleanups.length, 1);
  cleanups[0]();
});

test("pairs with a one-time code and persists credentials", async () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "aop-dsh-plugin-"));
  const previousHome = process.env.DSH_HOME;
  const previousFetch = globalThis.fetch;
  process.env.DSH_HOME = home;
  globalThis.fetch = async (url, options) => {
    assert.match(String(url), /\/api\/v1\/devices\/pair$/);
    assert.equal(options.method, "POST");
    const body = JSON.parse(options.body);
    assert.equal(body.code, "ABC23456");
    assert.deepEqual(body.capabilities, ["dsh.run", "shell.exec"]);
    return new Response(
      JSON.stringify({
        id: "device-1",
        name: "terminal",
        platform: "windows",
        capabilities: ["dsh.run", "shell.exec"],
        shared: false,
        device_key: "dsh_device_test_key",
      }),
      { status: 201, headers: { "content-type": "application/json" } },
    );
  };
  try {
    const config = await pairDevice("http://localhost:8765", "abc23456", "terminal");
    assert.equal(config.server_url, "http://localhost:8765");
    assert.equal(config.device_id, "device-1");
    assert.equal((await loadConfig()).device_key, "dsh_device_test_key");
    assert.ok(configPath().startsWith(home));
    assert.ok(!fs.readFileSync(configPath(), "utf8").includes("dsh_device_test_key"));
    assert.ok(!statusText(config, false).includes("dsh_device_test_key"));
  } finally {
    if (previousHome === undefined) delete process.env.DSH_HOME;
    else process.env.DSH_HOME = previousHome;
    globalThis.fetch = previousFetch;
    fs.rmSync(home, { recursive: true, force: true });
  }
});

test("rejects non-local plain HTTP servers", async () => {
  await assert.rejects(
    () => pairDevice("http://example.com:8765", "ABCDEFGH", "terminal"),
    /HTTPS/,
  );
});

test("formats and acknowledges cross-end message cards via device API", async () => {
  assert.match(cardsText([{ id: "abcdef123", title: "任务已完成", summary: "ok", status: "unread" }]), /任务已完成/);
  assert.equal(cardsText([{ id: "x", title: "y", status: "acked" }]), "暂无待处理消息卡片。");

  const home = fs.mkdtempSync(path.join(os.tmpdir(), "aop-cards-test-"));
  const previousHome = process.env.DSH_HOME;
  const previousFetch = globalThis.fetch;
  process.env.DSH_HOME = home;
  try {
    globalThis.fetch = async (url, options) => {
      assert.match(String(url), /\/api\/v1\/devices\/pair$/);
      return new Response(
        JSON.stringify({
          id: "device-cards",
          name: "terminal",
          platform: "win32",
          capabilities: ["dsh.run", "shell.exec"],
          device_key: "dsh_device_cards_key",
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    };
    await pairDevice("http://localhost:8765", "ABC23456", "terminal");

    const calls = [];
    globalThis.fetch = async (url, options = {}) => {
      calls.push({ url: String(url), options });
      assert.equal(options.headers?.["X-Device-Key"], "dsh_device_cards_key");
      if (String(url).endsWith("/api/v1/device/cards")) {
        return new Response(
          JSON.stringify({
            items: [
              { id: "card-1", title: "任务已完成", summary: "dsh.run", status: "unread" },
              { id: "card-2", title: "已确认卡", summary: "", status: "acked" },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response(JSON.stringify({ id: "card-1", status: "acked" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    };

    const handlers = {};
    apply({
      commands: { register: (def) => { handlers[def.name] = def.handler; } },
      effect: (factory) => factory(),
    });
    const listRes = await handlers["aop-cards"]({ rawInput: "" });
    assert.equal(listRes.kind, "success");
    assert.match(listRes.text, /\[1\].*任务已完成/);
    assert.ok(!listRes.text.includes("已确认卡"));

    const ackRes = await handlers["aop-card-ack"]({ rawInput: "1" });
    assert.equal(ackRes.kind, "success");
    assert.match(ackRes.text, /已确认 1 张/);
    assert.ok(calls.some((c) => c.url.includes("/api/v1/device/cards/card-1/ack") && c.options.method === "POST"));
  } finally {
    if (previousHome === undefined) delete process.env.DSH_HOME;
    else process.env.DSH_HOME = previousHome;
    globalThis.fetch = previousFetch;
    fs.rmSync(home, { recursive: true, force: true });
  }
});
