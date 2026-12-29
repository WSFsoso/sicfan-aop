from __future__ import annotations

import html
import json
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import partial
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs, urlparse

MAX_TEXT_BYTES = 1_048_576
MAX_BODY_BYTES = 2_097_152
PLUGIN_CATALOG = (
    {"id": "document-tools", "name": "document-tools", "description": "文档处理", "version": "1.2.0"},
    {"id": "web-search", "name": "web-search", "description": "搜索连接器", "version": "0.9.4"},
    {"id": "data-inspect", "name": "data-inspect", "description": "数据分析", "version": "2.0.1"},
)


@dataclass(frozen=True)
class MockDshConfig:
    display_name: str
    slug: str
    token: str
    workspace_root: Path
    state_dir: Path
    hub_url: str

    @property
    def workspace_label(self) -> str:
        return f"/demo/{self.slug}"


def _json_for_script(value: object) -> str:
    return json.dumps(value, ensure_ascii=False).replace("</", "<\\/")


def _unauthorized_page(config: MockDshConfig) -> str:
    hub = html.escape(config.hub_url)
    return f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><title>需要令牌</title>
<style>body{{font:16px/1.6 system-ui;background:#0f172a;color:#e2e8f0;display:grid;place-items:center;height:100vh;margin:0}}
.card{{max-width:460px;padding:32px;border:1px solid #334155;border-radius:16px;background:#111c30}}
code{{background:#1e293b;padding:2px 5px;border-radius:4px}}a{{color:#93c5fd}}</style>
<div class=card><h1>401 · 缺少模拟 DSH 启动令牌</h1>
<p>这是本地模拟入口。请从 AOP 控制台使用带 <code>token</code> 的链接打开。</p>
<p><a href="{hub}/web/">返回 AOP 控制台</a></p></div></html>"""


PAGE_TEMPLATE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>
:root{font-family:system-ui,"Microsoft YaHei",sans-serif;color:#e6edf7;background:#0b1220;--line:#263650;--panel:#101c30;--muted:#8496ae;--brand:#8cb4ff}
*{box-sizing:border-box}body{margin:0}button,input,textarea{font:inherit}
.top{padding:16px 24px;border-bottom:1px solid #24324a;display:flex;justify-content:space-between;align-items:center;background:#0f1b2e;gap:18px}
.brand{font-weight:800;letter-spacing:.04em;color:var(--brand)}.top-right{display:flex;gap:16px;align-items:center;font-size:13px}
a{color:var(--brand)}main{max-width:1400px;margin:0 auto;padding:22px 20px 50px}
.warning{padding:13px 15px;border:1px solid #7a5c17;border-radius:10px;background:#2a210c;color:#f4cd71;line-height:1.65;margin-bottom:18px;font-size:13px}
h1{margin:0 0 6px;font-size:25px}h2{margin:0;font-size:16px}p{margin:0;color:var(--muted);line-height:1.65;font-size:13px}
.tag{display:inline-block;padding:3px 8px;border-radius:999px;background:#19345b;color:#9dc2ff;font-size:11px;font-weight:700;margin:8px 4px 0 0}
.layout{display:grid;grid-template-columns:280px minmax(0,1fr) 300px;gap:16px;margin-top:16px}
section{padding:18px;border:1px solid var(--line);border-radius:14px;background:var(--panel);min-width:0}
.head{display:flex;justify-content:space-between;gap:10px;align-items:center;margin-bottom:13px}
button{padding:7px 10px;border:0;border-radius:7px;background:#213858;color:#c3d7f3;font-weight:650;cursor:pointer;font-size:12px}
button:hover{background:#2b4870}button:disabled{opacity:.45;cursor:not-allowed}button.primary{background:#2e65a8;color:white}button.danger{background:#4a2330;color:#ffb4bf}
.toolbar{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px}.files{display:grid;gap:4px;max-height:560px;overflow:auto}
.file{display:flex;align-items:center;gap:7px;padding:8px 7px;border-radius:7px;cursor:pointer;font-size:13px;border:1px solid transparent}
.file:hover{background:#172740}.file.active{background:#1c3150;border-color:#315078}.file .icon{width:20px;text-align:center;color:#7596c3}.file .name{flex:1;overflow:hidden;text-overflow:ellipsis}.file .del{opacity:0}
.file:hover .del{opacity:1}.file .del{border:0;background:transparent;color:#ff95a2;padding:1px 4px}
.crumb{font-size:12px;color:var(--muted);margin-bottom:10px;min-height:18px;word-break:break-all}
.editor-head{display:flex;justify-content:space-between;align-items:center;gap:10px;margin-bottom:10px}
.path{font-family:ui-monospace,Consolas,monospace;font-size:12px;color:#9eb7d8;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
textarea{width:100%;height:520px;padding:14px;border:1px solid #2a405e;border-radius:9px;background:#0b1729;color:#dce9fb;font-family:ui-monospace,Consolas,monospace;line-height:1.65;resize:vertical;outline:none}
textarea:focus{border-color:#4d78b3}.editor-actions{display:flex;gap:7px;justify-content:flex-end;margin-top:9px}
.plugins{display:grid;gap:8px}.plugin{padding:11px;border:1px solid #293c58;border-radius:9px}.plugin-head{display:flex;justify-content:space-between;gap:8px;align-items:center}
.plugin strong{font-size:13px}.plugin small{display:block;color:var(--muted);margin-top:3px}.plugin button{margin-top:8px;width:100%}
.chat{grid-column:2 / 4}.chat-feed{height:130px;overflow:auto;padding:10px;border:1px solid #293c58;border-radius:8px;background:#0b1729;margin-bottom:9px;font-size:13px}
.msg{padding:5px 0;color:#b8c9de}.msg b{color:var(--brand)}.chat form{display:flex;gap:8px}.chat input{flex:1;padding:8px 10px;border:1px solid #2a405e;border-radius:7px;background:#0b1729;color:#dce9fb;outline:none}
.toast{position:fixed;right:18px;top:18px;padding:10px 14px;background:#1f3552;border:1px solid #3d5d87;border-radius:8px;color:#dce9fb;font-size:13px;display:none;z-index:5}
.empty{padding:20px;text-align:center;color:var(--muted);font-size:12px}footer{margin-top:20px;color:#6f829b;font-size:11px}
@media(max-width:1100px){.layout{grid-template-columns:260px minmax(0,1fr)}.plugins{grid-column:1 / 3}.chat{grid-column:1 / 3}}
@media(max-width:720px){.layout{grid-template-columns:1fr}.plugins,.chat{grid-column:auto}textarea{height:360px}}
</style>
</head>
<body>
<header class="top">
  <div class="brand">AOP / MOCK DSH WORKSPACE</div>
  <div class="top-right"><span>__USER__</span><a href="__HUB__/web/">返回控制台</a><a href="/logout">退出模拟</a></div>
</header>
<main>
  <div class="warning"><strong>本地功能模拟，不是真实 DSH Web。</strong>
  文件读写只发生在 <code>simulation/data/workspaces/__SLUG__</code> 下；插件安装只切换本地模拟状态；对话面板只做回显。不会调用真实 Agent、模型或 DSH 插件。</div>
  <h1>__USER__ 的模拟工作区</h1>
  <p>可以实际创建、编辑和保存文本文件，用来验证工作区交互。</p>
  <span class="tag">独立入口</span><span class="tag">独立令牌</span><span class="tag">独立文件目录</span>
  <div class="layout">
    <section>
      <div class="head"><h2>Files</h2><button id="refresh">刷新</button></div>
      <div class="toolbar"><button id="new-file">+ 文件</button><button id="new-dir">+ 目录</button></div>
      <div class="crumb" id="crumb">/</div>
      <div class="files" id="files"><div class="empty">加载中…</div></div>
    </section>
    <section>
      <div class="editor-head"><h2>Editor</h2><span class="path" id="file-path">未选择文件</span></div>
      <textarea id="editor" placeholder="从左侧选择文件，或新建一个文本文件。" spellcheck="false"></textarea>
      <div class="editor-actions"><button class="danger" id="delete-file" disabled>删除当前文件</button><button class="primary" id="save" disabled>保存</button></div>
    </section>
    <section>
      <div class="head"><h2>插件索引（模拟）</h2></div>
      <div class="plugins" id="plugins"></div>
      <p style="margin-top:12px">这里只模拟“已安装/未安装”状态，不会下载或运行插件。</p>
    </section>
    <section class="chat">
      <div class="head"><h2>离线对话回显</h2><span class="path">不调用模型</span></div>
      <div class="chat-feed" id="chat-feed"><div class="msg"><b>系统：</b>这是离线模拟面板，发送内容只会在本地回显。</div></div>
      <form id="chat-form"><input id="chat-input" placeholder="输入一条模拟消息…" autocomplete="off"><button class="primary" type="submit">发送</button></form>
    </section>
  </div>
  <footer>入口由 <code>simulation/run_demo.py</code> 启动。所有数据仅保留在本机模拟目录中。</footer>
</main>
<div class="toast" id="toast"></div>
<script>
const CONFIG = __CONFIG__;
const state = { dir: "", file: null, dirty: false };
const $ = (id) => document.getElementById(id);

function toast(message, error = false) {
  const node = $("toast");
  node.textContent = message;
  node.style.display = "block";
  node.style.background = error ? "#4a2330" : "#1f3552";
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { node.style.display = "none"; }, 3200);
}

async function api(path, options = {}) {
  const headers = {};
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(path, { ...options, headers });
  if (!response.ok) {
    let detail = `请求失败（${response.status}）`;
    try { const data = await response.json(); if (data.detail) detail = data.detail; } catch {}
    throw new Error(detail);
  }
  if (response.status === 204) return null;
  return response.json();
}

function pathJoin(dir, name) { return dir ? `${dir}/${name}` : name; }

async function loadFiles(dir = state.dir) {
  try {
    const data = await api(`/api/files?path=${encodeURIComponent(dir)}`);
    state.dir = data.path;
    $("crumb").textContent = "/" + (data.path ? data.path + "/" : "");
    const list = $("files");
    list.replaceChildren();
    if (data.path) {
      const up = document.createElement("div");
      up.className = "file";
      up.innerHTML = '<span class="icon">↩</span><span class="name">返回上级</span>';
      up.onclick = () => { const parts = data.path.split("/"); parts.pop(); loadFiles(parts.join("/")); };
      list.appendChild(up);
    }
    if (!data.entries.length) {
      const empty = document.createElement("div"); empty.className = "empty"; empty.textContent = "目录为空";
      list.appendChild(empty);
    }
    for (const entry of data.entries) {
      const row = document.createElement("div");
      row.className = "file" + (state.file === entry.path ? " active" : "");
      row.innerHTML = `<span class="icon">${entry.type === "dir" ? "▸" : "·"}</span><span class="name"></span><button class="del" title="删除">×</button>`;
      row.querySelector(".name").textContent = entry.name;
      row.onclick = () => entry.type === "dir" ? loadFiles(entry.path) : openFile(entry.path);
      row.querySelector(".del").onclick = async (event) => {
        event.stopPropagation();
        if (!confirm(`删除 ${entry.path}？目录必须为空。`)) return;
        try {
          await api(`/api/entry?path=${encodeURIComponent(entry.path)}`, { method: "DELETE" });
          if (state.file === entry.path) clearEditor();
          await loadFiles();
          toast("已删除");
        } catch (error) { toast(error.message, true); }
      };
      list.appendChild(row);
    }
  } catch (error) { toast(error.message, true); }
}

async function openFile(path) {
  if (state.dirty && !confirm("当前文件尚未保存，仍要切换吗？")) return;
  try {
    const data = await api(`/api/file?path=${encodeURIComponent(path)}`);
    state.file = data.path;
    state.dirty = false;
    $("editor").value = data.content;
    $("file-path").textContent = data.path;
    $("save").disabled = false;
    $("delete-file").disabled = false;
    await loadFiles(state.dir);
  } catch (error) { toast(error.message, true); }
}

function clearEditor() {
  state.file = null; state.dirty = false;
  $("editor").value = ""; $("file-path").textContent = "未选择文件";
  $("save").disabled = true; $("delete-file").disabled = true;
}

async function loadPlugins() {
  try {
    const data = await api("/api/plugins");
    const box = $("plugins"); box.replaceChildren();
    for (const plugin of data.plugins) {
      const item = document.createElement("div"); item.className = "plugin";
      item.innerHTML = `<div class="plugin-head"><strong></strong><span class="muted">${plugin.installed ? "已安装" : "未安装"}</span></div><small></small><button></button>`;
      item.querySelector("strong").textContent = plugin.name;
      item.querySelector("small").textContent = `${plugin.description} · ${plugin.version}`;
      const button = item.querySelector("button");
      button.textContent = plugin.installed ? "卸载（模拟）" : "安装（模拟）";
      button.onclick = async () => {
        try {
          await api("/api/plugins/toggle", { method: "POST", body: JSON.stringify({ id: plugin.id }) });
          await loadPlugins();
          toast(plugin.installed ? "已模拟卸载" : "已模拟安装");
        } catch (error) { toast(error.message, true); }
      };
      box.appendChild(item);
    }
  } catch (error) { toast(error.message, true); }
}

$("refresh").onclick = () => loadFiles();
$("new-file").onclick = async () => {
  const name = prompt("新文件路径（相对当前目录）", pathJoin(state.dir, "untitled.md"));
  if (!name) return;
  try {
    await api("/api/file", { method: "PUT", body: JSON.stringify({ path: name, content: "" }) });
    await loadFiles(); await openFile(name); toast("文件已创建");
  } catch (error) { toast(error.message, true); }
};
$("new-dir").onclick = async () => {
  const name = prompt("新目录路径（相对当前目录）", pathJoin(state.dir, "new-folder"));
  if (!name) return;
  try {
    await api("/api/folder", { method: "POST", body: JSON.stringify({ path: name }) });
    await loadFiles(); toast("目录已创建");
  } catch (error) { toast(error.message, true); }
};
$("editor").addEventListener("input", () => { state.dirty = true; });
$("save").onclick = async () => {
  if (!state.file) return;
  try {
    await api("/api/file", { method: "PUT", body: JSON.stringify({ path: state.file, content: $("editor").value }) });
    state.dirty = false; await loadFiles(); toast("已保存");
  } catch (error) { toast(error.message, true); }
};
$("delete-file").onclick = async () => {
  if (!state.file || !confirm(`删除 ${state.file}？`)) return;
  try {
    await api(`/api/entry?path=${encodeURIComponent(state.file)}`, { method: "DELETE" });
    clearEditor(); await loadFiles(); toast("已删除");
  } catch (error) { toast(error.message, true); }
};
$("chat-form").onsubmit = async (event) => {
  event.preventDefault();
  const input = $("chat-input"); const message = input.value.trim();
  if (!message) return;
  const feed = $("chat-feed");
  const you = document.createElement("div"); you.className = "msg"; you.innerHTML = "<b>你：</b>";
  you.appendChild(document.createTextNode(message)); feed.appendChild(you);
  input.value = "";
  try {
    const data = await api("/api/chat", { method: "POST", body: JSON.stringify({ message }) });
    const reply = document.createElement("div"); reply.className = "msg"; reply.innerHTML = "<b>模拟 DSH：</b>";
    reply.appendChild(document.createTextNode(data.reply)); feed.appendChild(reply);
  } catch (error) {
    const reply = document.createElement("div"); reply.className = "msg"; reply.textContent = "回显失败：" + error.message; feed.appendChild(reply);
  }
  feed.scrollTop = feed.scrollHeight;
};
window.addEventListener("beforeunload", (event) => { if (state.dirty) event.preventDefault(); });
loadFiles(); loadPlugins();
</script>
</body></html>"""


def _render_page(config: MockDshConfig) -> str:
    page_config = {
        "user": config.display_name,
        "slug": config.slug,
        "hub": config.hub_url,
    }
    return (
        PAGE_TEMPLATE.replace("__TITLE__", f"[Mock] {html.escape(config.display_name)} · DSH Workspace")
        .replace("__USER__", html.escape(config.display_name))
        .replace("__HUB__", html.escape(config.hub_url))
        .replace("__SLUG__", html.escape(config.slug))
        .replace("__CONFIG__", _json_for_script(page_config))
    )


class MockDshHandler(BaseHTTPRequestHandler):
    server_version = "AOPMockDSH/0.2"

    def __init__(self, config: MockDshConfig, *args, **kwargs):
        self.config = config
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args) -> None:
        return

    def _send(self, status: int, body: bytes, content_type: str, headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data:; connect-src 'self'",
        )
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status: int, value: object) -> None:
        self._send(status, json.dumps(value, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def _authenticated(self) -> bool:
        cookies = SimpleCookie()
        try:
            cookies.load(self.headers.get("Cookie", ""))
        except Exception:
            return False
        name = f"mock_dsh_{self.config.slug}"
        return cookies.get(name) is not None and cookies[name].value == self.config.token

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > MAX_BODY_BYTES:
            raise ValueError("请求体为空或过大")
        data = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("请求体必须是对象")
        return data

    def _safe_path(self, raw: str, *, require_parent: bool = False) -> tuple[Path, str]:
        text = str(raw or "").strip().lstrip("/")
        if "\\" in text:
            raise ValueError("路径必须使用正斜杠")
        candidate = PurePosixPath(text or ".")
        if candidate.is_absolute() or ".." in candidate.parts:
            raise ValueError("不允许的路径")
        root = self.config.workspace_root.resolve()
        target = (root / Path(*candidate.parts)).resolve()
        if target != root and root not in target.parents:
            raise ValueError("路径超出工作区")
        raw_target = root / Path(*candidate.parts)
        if raw_target.is_symlink():
            raise ValueError("不支持符号链接")
        if require_parent and not target.parent.exists():
            raise ValueError("父目录不存在")
        relative = target.relative_to(root).as_posix()
        return target, ("" if relative == "." else relative)

    def _api_error(self, message: str, status: int = HTTPStatus.BAD_REQUEST) -> None:
        self._send_json(status, {"detail": message})

    def _require_api_auth(self) -> bool:
        if self._authenticated():
            return True
        self._send_json(HTTPStatus.UNAUTHORIZED, {"detail": "缺少或无效的模拟 DSH 会话"})
        return False

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/healthz":
            self._send_json(HTTPStatus.OK, {"status": "ok", "mock": True, "user": self.config.slug})
            return
        if parsed.path == "/favicon.ico":
            self._send(HTTPStatus.NO_CONTENT, b"", "image/x-icon")
            return
        if parsed.path == "/logout":
            self._send(
                HTTPStatus.SEE_OTHER,
                b"",
                "text/plain",
                {"Location": "/", "Set-Cookie": f"mock_dsh_{self.config.slug}=; Path=/; Max-Age=0"},
            )
            return
        if parsed.path == "/":
            tokens = parse_qs(parsed.query).get("token", [])
            if len(tokens) == 1 and tokens[0] == self.config.token:
                cookie = (
                    f"mock_dsh_{self.config.slug}={self.config.token}; "
                    "Path=/; HttpOnly; SameSite=Lax"
                )
                self._send(HTTPStatus.SEE_OTHER, b"", "text/plain", {"Location": "/", "Set-Cookie": cookie})
                return
            if not self._authenticated():
                self._send(HTTPStatus.UNAUTHORIZED, _unauthorized_page(self.config).encode(), "text/html; charset=utf-8")
                return
            self._send(HTTPStatus.OK, _render_page(self.config).encode(), "text/html; charset=utf-8")
            return
        if not parsed.path.startswith("/api/"):
            self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")
            return
        if not self._require_api_auth():
            return
        try:
            query = parse_qs(parsed.query)
            if parsed.path == "/api/files":
                self._list_files(query.get("path", [""])[0])
            elif parsed.path == "/api/file":
                self._read_file(query.get("path", [""])[0])
            elif parsed.path == "/api/plugins":
                self._list_plugins()
            else:
                self._api_error("接口不存在", HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._api_error(str(exc))
        except OSError as exc:
            self._api_error(f"文件操作失败：{exc.strerror or exc}")

    def _list_files(self, raw_path: str) -> None:
        target, relative = self._safe_path(raw_path)
        if not target.is_dir():
            raise ValueError("目标不是目录")
        entries = []
        root = self.config.workspace_root.resolve()
        for item in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            if item.is_symlink():
                continue
            entries.append(
                {
                    "name": item.name,
                    "path": item.relative_to(root).as_posix(),
                    "type": "dir" if item.is_dir() else "file",
                    "size": item.stat().st_size if item.is_file() else None,
                    "modified": datetime.fromtimestamp(item.stat().st_mtime, tz=timezone.utc).isoformat(),
                }
            )
        self._send_json(HTTPStatus.OK, {"path": relative, "entries": entries})

    def _read_file(self, raw_path: str) -> None:
        target, relative = self._safe_path(raw_path)
        if not target.is_file():
            raise ValueError("文件不存在")
        if target.stat().st_size > MAX_TEXT_BYTES:
            raise ValueError("文件超过 1 MiB，模拟编辑器只支持文本")
        content = target.read_bytes()
        if b"\x00" in content:
            raise ValueError("模拟编辑器只支持文本文件")
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("文件不是 UTF-8 文本") from exc
        self._send_json(HTTPStatus.OK, {"path": relative, "content": text, "size": len(content)})

    def do_PUT(self) -> None:
        if not self.path.startswith("/api/file"):
            self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")
            return
        if not self._require_api_auth():
            return
        try:
            data = self._body()
            raw_path = str(data.get("path", ""))
            content = data.get("content")
            if not isinstance(content, str):
                raise ValueError("content 必须是字符串")
            if len(content.encode("utf-8")) > MAX_TEXT_BYTES:
                raise ValueError("文件超过 1 MiB")
            target, relative = self._safe_path(raw_path)
            if not relative:
                raise ValueError("必须指定文件路径")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            self._send_json(HTTPStatus.OK, {"path": relative, "saved": True})
        except (ValueError, json.JSONDecodeError) as exc:
            self._api_error(str(exc))
        except OSError as exc:
            self._api_error(f"写入失败：{exc.strerror or exc}", HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/api/"):
            self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")
            return
        if not self._require_api_auth():
            return
        try:
            data = self._body()
            if parsed.path == "/api/folder":
                self._create_folder(str(data.get("path", "")))
            elif parsed.path == "/api/plugins/toggle":
                self._toggle_plugin(str(data.get("id", "")))
            elif parsed.path == "/api/chat":
                self._chat(str(data.get("message", "")))
            else:
                self._api_error("接口不存在", HTTPStatus.NOT_FOUND)
        except (ValueError, json.JSONDecodeError) as exc:
            self._api_error(str(exc))
        except OSError as exc:
            self._api_error(f"操作失败：{exc.strerror or exc}")

    def _create_folder(self, raw_path: str) -> None:
        target, relative = self._safe_path(raw_path)
        if not relative:
            raise ValueError("必须指定目录名称")
        if target.exists() and not target.is_dir():
            raise ValueError("同名文件已存在")
        target.mkdir(parents=True, exist_ok=True)
        self._send_json(HTTPStatus.OK, {"path": relative, "created": True})

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path != "/api/entry":
            self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")
            return
        if not self._require_api_auth():
            return
        try:
            raw_path = parse_qs(parsed.query).get("path", [""])[0]
            target, relative = self._safe_path(raw_path)
            if not relative:
                raise ValueError("不能删除工作区根目录")
            if not target.exists():
                raise ValueError("目标不存在")
            if target.is_dir():
                try:
                    target.rmdir()
                except OSError as exc:
                    raise ValueError("目录非空，模拟环境只允许删除空目录") from exc
            else:
                target.unlink()
            self._send_json(HTTPStatus.OK, {"path": relative, "deleted": True})
        except ValueError as exc:
            self._api_error(str(exc))
        except OSError as exc:
            self._api_error(f"删除失败：{exc.strerror or exc}")

    def _plugin_state_path(self) -> Path:
        return self.config.state_dir / f"{self.config.slug}-plugins.json"

    def _plugin_state(self) -> dict[str, bool]:
        path = self._plugin_state_path()
        state = {item["id"]: False for item in PLUGIN_CATALOG}
        if path.exists():
            try:
                saved = json.loads(path.read_text(encoding="utf-8"))
                for key, value in saved.items():
                    if key in state and isinstance(value, bool):
                        state[key] = value
            except (OSError, json.JSONDecodeError):
                pass
        return state

    def _save_plugin_state(self, state: dict[str, bool]) -> None:
        self.config.state_dir.mkdir(parents=True, exist_ok=True)
        path = self._plugin_state_path()
        path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    def _list_plugins(self) -> None:
        installed = self._plugin_state()
        plugins = [{**item, "installed": installed[item["id"]]} for item in PLUGIN_CATALOG]
        self._send_json(HTTPStatus.OK, {"mock": True, "plugins": plugins})

    def _toggle_plugin(self, plugin_id: str) -> None:
        if plugin_id not in {item["id"] for item in PLUGIN_CATALOG}:
            raise ValueError("未知插件")
        state = self._plugin_state()
        state[plugin_id] = not state[plugin_id]
        self._save_plugin_state(state)
        self._send_json(
            HTTPStatus.OK,
            {"mock": True, "id": plugin_id, "installed": state[plugin_id]},
        )

    def _chat(self, message: str) -> None:
        message = message.strip()
        if not message:
            raise ValueError("消息不能为空")
        if len(message) > 2000:
            raise ValueError("模拟消息最多 2000 个字符")
        self._send_json(
            HTTPStatus.OK,
            {
                "mock": True,
                "reply": f"已收到「{message}」。这是本地离线回显，没有调用模型或 DSH Agent。",
            },
        )


class MockDshServer:
    def __init__(self, config: MockDshConfig, port: int):
        config.workspace_root.mkdir(parents=True, exist_ok=True)
        config.state_dir.mkdir(parents=True, exist_ok=True)
        self.config = config
        self._server = ThreadingHTTPServer(("127.0.0.1", port), partial(MockDshHandler, config))
        self._server.daemon_threads = True
        self.thread = threading.Thread(target=self._server.serve_forever, name=f"mock-dsh-{config.slug}", daemon=True)
        self.port = port

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self.thread.join(timeout=3)


def _run_web_cli(argv=None) -> None:
    import argparse
    import os
    import secrets
    import time

    parser = argparse.ArgumentParser(description="Mock DSH Web for local AOP demo")
    subparsers = parser.add_subparsers(dest="command")
    web = subparsers.add_parser("web")
    web.add_argument("--no-open", action="store_true")
    web.add_argument("--host", default="127.0.0.1")
    web.add_argument("--port", type=int, default=3181)
    web.add_argument("--public-url", default="")
    web.add_argument("--trusted-host", default="")
    args, _unknown = parser.parse_known_args(argv)
    if args.command != "web":
        parser.error("only 'web' is supported")

    workspace = Path.cwd()
    slug = workspace.name
    state_dir = Path(os.environ.get("DSH_HOME") or workspace) / "mock-state"
    token = "mock-" + secrets.token_hex(16)
    public = (args.public_url or f"http://{args.host}:{args.port}").rstrip("/")
    config = MockDshConfig(
        display_name=slug.capitalize(),
        slug=slug,
        token=token,
        workspace_root=workspace,
        state_dir=state_dir,
        hub_url="http://localhost:8765",
    )
    server = MockDshServer(config, args.port)
    server.start()
    print(f"dsh web: {public}/?token={token}", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        server.stop()


if __name__ == "__main__":
    _run_web_cli()
