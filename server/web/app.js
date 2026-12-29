const STORAGE_KEY = "aop-session";
const LEGACY_STORAGE_KEY = "dsh-hub-session";
const state = {
  session: null,
  me: null,
  view: "overview",
  newDeviceKey: null,
  pairingCode: null,
  pairingExpiry: null,
  roleToken: null,
  roleTokenExpiry: null,
  roleUsage: null,
  taskTimer: null,
  exportTimer: null,
  taskBadgeTimer: null,
  cardsBadgeTimer: null,
  cardsUnread: 0,
  activeTasks: 0,
  inviteLink: null,
  inviteEmailSent: false,
  recoveryLink: null,
  linkBase: null,
  linkBaseCustom: false,
  refreshPromise: null,
  projectId: null,
  projectDir: "",
  roleId: null,
  navTabs: {},
  navExpanded: {},
  sidebarCollapsed: false,
};

const els = {
  loginView: document.querySelector("#login-view"),
  bootstrapView: document.querySelector("#bootstrap-view"),
  bootstrapAdminPanel: document.querySelector("#bootstrap-admin-panel"),
  bootstrapUserPanel: document.querySelector("#bootstrap-user-panel"),
  bootstrapForm: document.querySelector("#bootstrap-form"),
  bootstrapUserForm: document.querySelector("#bootstrap-user-form"),
  appView: document.querySelector("#app-view"),
  loginForm: document.querySelector("#login-form"),
  loginError: document.querySelector("#login-error"),
  loginPanel: document.querySelector("#login-panel"),
  registerPanel: document.querySelector("#register-panel"),
  forgotPanel: document.querySelector("#forgot-panel"),
  resetPanel: document.querySelector("#reset-panel"),
  registerForm: document.querySelector("#register-form"),
  forgotForm: document.querySelector("#forgot-form"),
  resetForm: document.querySelector("#reset-form"),
  nav: document.querySelector("#nav"),
  view: document.querySelector("#view"),
  viewTitle: document.querySelector("#view-title"),
  viewKicker: document.querySelector("#view-kicker"),
  userLabel: document.querySelector("#user-label"),
  roleLabel: document.querySelector("#role-label"),
  appShell: document.querySelector("#app-view"),
  sidebarToggle: document.querySelector("#sidebar-toggle"),
  logout: document.querySelector("#logout"),
  refresh: document.querySelector("#refresh"),
  toast: document.querySelector("#toast"),
};

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "className") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "value") node.value = value;
    else if (key === "checked") node.checked = Boolean(value);
    else if (key === "disabled") node.disabled = Boolean(value);
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "dataset") Object.assign(node.dataset, value);
    else node.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function clear(node) {
  node.replaceChildren();
}

function formatDate(value) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString("zh-CN", { hour12: false });
}

function shortId(value) {
  return typeof value === "string" && value.length > 13 ? `${value.slice(0, 8)}…${value.slice(-4)}` : value || "—";
}

function idempotencyKey() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}-${Math.random().toString(36).slice(2)}`;
}

function formatBytes(value) {
  const bytes = Number(value);
  if (!Number.isFinite(bytes) || bytes < 0) return "—";
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let size = bytes / 1024;
  let unit = 0;
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024;
    unit += 1;
  }
  return `${size.toFixed(size >= 10 ? 0 : 1)} ${units[unit]}`;
}

// Project file explorer icons: a colored document with a short type label per
// extension, plus folder / chevron glyphs, so file types are easy to tell apart.
const FOLDER_ICON_SVG =
  '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">' +
  '<path d="M2.6 6.4a2.2 2.2 0 0 1 2.2-2.2h4.5c.6 0 1.1.2 1.5.6l1.5 1.7h7.1a2.2 2.2 0 0 1 2.2 2.2v8.9a2.2 2.2 0 0 1-2.2 2.2H4.8a2.2 2.2 0 0 1-2.2-2.2Z" fill="#c9922b"/>' +
  '<path class="folder-front" d="M2.6 8.9h18.8v8.7a2.2 2.2 0 0 1-2.2 2.2H4.8a2.2 2.2 0 0 1-2.2-2.2Z" fill="#f2c14e"/>' +
  '<path d="M2.6 8.9h18.8v1.1H2.6Z" fill="#ffffff" opacity="0.28"/>' +
  "</svg>";

const TREE_CHEVRON_SVG =
  '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">' +
  '<path d="M9 5.5 15.5 12 9 18.5" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>' +
  "</svg>";

const CARET_DOWN_SVG =
  '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">' +
  '<path d="m7 10 5 5 5-5" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>' +
  "</svg>";

const ACTION_DOWNLOAD_SVG =
  '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">' +
  '<path d="M12 4v10m0 0 4-4m-4 4-4-4M5 19h14" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/>' +
  "</svg>";

const ACTION_MOVE_SVG =
  '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">' +
  '<path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h4l1.5 2h8A1.5 1.5 0 0 1 19.5 9.5v7A1.5 1.5 0 0 1 18 18H4.5A1.5 1.5 0 0 1 3 16.5Z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/>' +
  '<path d="M9 12.5h6m0 0-2.2-2.2M15 12.5l-2.2 2.2" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>' +
  "</svg>";

const ACTION_DELETE_SVG =
  '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">' +
  '<path d="M5 7h14M10 7V5h4v2m-7 1 .7 11.1A1.8 1.8 0 0 0 9.5 20h5a1.8 1.8 0 0 0 1.8-1.9L17 8M10 11v5m4-5v5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>' +
  "</svg>";

const ACTION_RENAME_SVG =
  '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">' +
  '<path d="M4 20h4L18.5 9.5a2.1 2.1 0 0 0-3-3L5 17v3ZM13.5 6.5l3 3" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>' +
  "</svg>";

// Project list row actions: a gear for settings and a trash can for delete.
const PROJECT_SETTINGS_SVG =
  '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">' +
  '<circle cx="12" cy="12" r="3.1" fill="none" stroke="currentColor" stroke-width="1.8"/>' +
  '<circle cx="12" cy="12" r="6.5" fill="none" stroke="currentColor" stroke-width="2.1"/>' +
  '<g fill="currentColor">' +
  '<rect x="10.7" y="1.9" width="2.6" height="4.2" rx="1"/>' +
  '<rect x="10.7" y="1.9" width="2.6" height="4.2" rx="1" transform="rotate(45 12 12)"/>' +
  '<rect x="10.7" y="1.9" width="2.6" height="4.2" rx="1" transform="rotate(90 12 12)"/>' +
  '<rect x="10.7" y="1.9" width="2.6" height="4.2" rx="1" transform="rotate(135 12 12)"/>' +
  '<rect x="10.7" y="1.9" width="2.6" height="4.2" rx="1" transform="rotate(180 12 12)"/>' +
  '<rect x="10.7" y="1.9" width="2.6" height="4.2" rx="1" transform="rotate(225 12 12)"/>' +
  '<rect x="10.7" y="1.9" width="2.6" height="4.2" rx="1" transform="rotate(270 12 12)"/>' +
  '<rect x="10.7" y="1.9" width="2.6" height="4.2" rx="1" transform="rotate(315 12 12)"/>' +
  "</g>" +
  "</svg>";

const PROJECT_DELETE_SVG = ACTION_DELETE_SVG;

function iconButton(label, iconSvg, className, onclick) {
  const button = el("button", {
    className: `icon-button${className ? ` ${className}` : ""}`,
    type: "button",
    title: label,
    "aria-label": label,
    onclick,
  });
  button.innerHTML = iconSvg;
  return button;
}

// Every file chooser in the console is a "+" symbol button instead of the
// browser's native "选择文件" control; the dashed border signals an add action.
const PLUS_ICON_SVG =
  '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">' +
  '<path d="M12 5v14M5 12h14" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/>' +
  "</svg>";

function plusIcon() {
  const icon = el("span", { className: "file-add-icon", "aria-hidden": "true" });
  icon.innerHTML = PLUS_ICON_SVG;
  return icon;
}

// Wraps a hidden <input type="file"> behind a "+" button. With `placeholder`
// it also returns a filename label that updates on selection.
function fileAddButton(input, label, options = {}) {
  input.classList.add("file-input-hidden");
  if (!input.getAttribute("aria-label")) input.setAttribute("aria-label", label);
  const button = el(
    "button",
    {
      className: `file-add-button${options.className ? ` ${options.className}` : ""}`,
      type: "button",
      title: label,
      "aria-label": label,
      onclick: () => input.click(),
    },
    plusIcon(),
  );
  const placeholder = options.placeholder || "";
  if (!placeholder) return { button, nameEl: null, input };
  const nameEl = el("span", { className: "file-pick-name", text: placeholder });
  input.addEventListener("change", () => {
    const files = Array.from(input.files || []);
    nameEl.textContent = files.length ? files.map((file) => file.name).join("、") : placeholder;
  });
  return { button, nameEl, input };
}

let activeMoveDialog = null;

const FILE_ICON_TYPES = {
  js: ["JS", "#a88a1c"], mjs: ["JS", "#a88a1c"], cjs: ["JS", "#a88a1c"],
  jsx: ["JSX", "#3f9fc7"], ts: ["TS", "#3178c6"], tsx: ["TSX", "#3178c6"],
  py: ["PY", "#3572a5"], pyi: ["PY", "#3572a5"],
  json: ["{}", "#b58b00"], jsonc: ["{}", "#b58b00"], json5: ["{}", "#b58b00"],
  html: ["<>", "#e34f26"], htm: ["<>", "#e34f26"],
  css: ["CSS", "#264de4"], scss: ["SC", "#c6538c"], sass: ["SC", "#c6538c"], less: ["LE", "#1d365d"],
  md: ["MD", "#2f80c9"], markdown: ["MD", "#2f80c9"], mdx: ["MDX", "#2f80c9"],
  yml: ["YML", "#b4691f"], yaml: ["YML", "#b4691f"], toml: ["TML", "#8f4a25"],
  ini: ["INI", "#6b7280"], cfg: ["CFG", "#6b7280"], conf: ["CFG", "#6b7280"], env: ["ENV", "#4d7a00"], properties: ["CFG", "#6b7280"],
  xml: ["XML", "#d9641e"], svg: ["SVG", "#cc7000"],
  sql: ["SQL", "#c97a00"], db: ["DB", "#4b5563"], sqlite: ["DB", "#4b5563"], sqlite3: ["DB", "#4b5563"],
  sh: ["SH", "#2e7d32"], bash: ["SH", "#2e7d32"], zsh: ["SH", "#2e7d32"],
  bat: ["BAT", "#1565c0"], cmd: ["BAT", "#1565c0"], ps1: ["PS1", "#1565c0"],
  go: ["GO", "#0891b2"], rs: ["RS", "#b7410e"], java: ["JV", "#b07219"], kt: ["KT", "#8b6ad9"], kts: ["KT", "#8b6ad9"],
  c: ["C", "#5b8fb9"], h: ["H", "#5b8fb9"], cc: ["C++", "#5b8fb9"], cpp: ["C++", "#5b8fb9"], hpp: ["H++", "#5b8fb9"], cs: ["C#", "#178600"],
  rb: ["RB", "#a0142f"], php: ["PHP", "#777bb4"], swift: ["SW", "#f05138"], lua: ["LUA", "#2c2d72"], r: ["R", "#276dc3"],
  dart: ["DT", "#0175c2"], vue: ["VUE", "#42b883"], svelte: ["SV", "#e64a19"],
  csv: ["CSV", "#217346"], tsv: ["TSV", "#217346"], xls: ["XLS", "#217346"], xlsx: ["XLS", "#217346"], xlsm: ["XLS", "#217346"],
  doc: ["DOC", "#2b579a"], docx: ["DOC", "#2b579a"], ppt: ["PPT", "#c43e1c"], pptx: ["PPT", "#c43e1c"], pdf: ["PDF", "#c0392b"],
  png: ["IMG", "#00897b"], jpg: ["IMG", "#00897b"], jpeg: ["IMG", "#00897b"], gif: ["IMG", "#00897b"], webp: ["IMG", "#00897b"],
  bmp: ["IMG", "#00897b"], ico: ["IMG", "#00897b"], avif: ["IMG", "#00897b"], tif: ["IMG", "#00897b"], tiff: ["IMG", "#00897b"],
  mp3: ["AUD", "#8e24aa"], wav: ["AUD", "#8e24aa"], flac: ["AUD", "#8e24aa"], ogg: ["AUD", "#8e24aa"], m4a: ["AUD", "#8e24aa"], aac: ["AUD", "#8e24aa"],
  mp4: ["VID", "#c62828"], mkv: ["VID", "#c62828"], mov: ["VID", "#c62828"], webm: ["VID", "#c62828"], avi: ["VID", "#c62828"],
  zip: ["ZIP", "#e65100"], tar: ["ZIP", "#e65100"], gz: ["ZIP", "#e65100"], tgz: ["ZIP", "#e65100"], rar: ["ZIP", "#e65100"], "7z": ["ZIP", "#e65100"], bz2: ["ZIP", "#e65100"], xz: ["ZIP", "#e65100"],
  txt: ["TXT", "#6b7c8f"], text: ["TXT", "#6b7c8f"], log: ["LOG", "#6b7c8f"], lock: ["LCK", "#6b7c8f"], ipynb: ["NB", "#e8710a"], wasm: ["WA", "#654ff0"],
  ttf: ["FNT", "#6d4c41"], otf: ["FNT", "#6d4c41"], woff: ["FNT", "#6d4c41"], woff2: ["FNT", "#6d4c41"],
};

const FILE_ICON_SPECIAL = {
  dockerfile: ["DKR", "#2496ed"],
  ".gitignore": ["GIT", "#e2502b"], ".gitattributes": ["GIT", "#e2502b"], ".gitmodules": ["GIT", "#e2502b"],
  makefile: ["MK", "#6d4c41"], license: ["LIC", "#8c6d1f"], copying: ["LIC", "#8c6d1f"],
  ".env": ["ENV", "#4d7a00"], ".editorconfig": ["CFG", "#6b7280"],
};

function fileIconSpec(name) {
  const base = String(name || "").toLowerCase().split("/").pop() || "";
  if (FILE_ICON_SPECIAL[base]) {
    return { label: FILE_ICON_SPECIAL[base][0], color: FILE_ICON_SPECIAL[base][1] };
  }
  if (base.startsWith("dockerfile") || base.endsWith(".dockerfile")) return { label: "DKR", color: "#2496ed" };
  if (base.startsWith("license.") || base.startsWith("licence")) return { label: "LIC", color: "#8c6d1f" };
  if (base.startsWith(".env.")) return { label: "ENV", color: "#4d7a00" };
  const dot = base.lastIndexOf(".");
  const ext = dot >= 0 ? base.slice(dot + 1) : "";
  const found = FILE_ICON_TYPES[ext];
  return found ? { label: found[0], color: found[1] } : { label: "", color: "#8f9db0" };
}

function fileIconSvg(spec) {
  const label = String(spec.label || "").replace(/[^A-Z0-9+{}<>#]/g, "").slice(0, 3);
  const escaped = label.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  const size = label.length <= 2 ? 7 : 5.6;
  const inner = label
    ? `<text x="11.4" y="17.2" text-anchor="middle" font-size="${size}" font-weight="700" fill="#ffffff" font-family="ui-sans-serif,system-ui,Segoe UI,Arial,sans-serif">${escaped}</text>`
    : '<path d="M7.4 12.2h8M7.4 15.2h8M7.4 18.2h5" fill="none" stroke="#ffffff" stroke-width="1.4" stroke-linecap="round" opacity="0.9"/>';
  return (
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">' +
    `<path d="M6.3 2.2h6.8l5.3 5.2v12.4a1.9 1.9 0 0 1-1.9 1.9H6.3a1.9 1.9 0 0 1-1.9-1.9V4.1a1.9 1.9 0 0 1 1.9-1.9Z" fill="${spec.color}"/>` +
    '<path d="M13.1 2.2v5.2h5.3Z" fill="#000000" opacity="0.24"/>' +
    inner +
    "</svg>"
  );
}

function projectFileIcon(entry, expanded) {
  const span = el("span", {
    className:
      entry.kind === "dir"
        ? `file-icon file-icon-dir${expanded ? " open" : ""}`
        : "file-icon file-icon-file",
    "aria-hidden": "true",
  });
  span.innerHTML = entry.kind === "dir" ? FOLDER_ICON_SVG : fileIconSvg(fileIconSpec(entry.name));
  return span;
}

function badge(text, tone = "neutral") {
  return el("span", { className: `badge ${tone}`, text });
}

function statusTone(status) {
  if (status === "succeeded" || status === "ready") return "success";
  if (status === "failed" || status === "canceled" || status === "cancelled") return "danger";
  if (status === "running") return "brand";
  if (status === "queued" || status === "expired") return "warning";
  return "neutral";
}

function panel(title, subtitle, ...content) {
  const head = el(
    "div",
    { className: "panel-head" },
    el("div", { className: "panel-copy" }, el("h2", { text: title }), subtitle ? el("p", { text: subtitle }) : null),
  );
  return el("section", { className: "panel" }, head, ...content);
}

function empty(message) {
  return el("div", { className: "empty", text: message });
}

function table(headers, rows) {
  return el(
    "div",
    { className: "table-wrap" },
    el(
      "table",
      {},
      el("thead", {}, el("tr", {}, ...headers.map((header) => el("th", { text: header })))),
      el(
        "tbody",
        {},
        ...(rows.length
          ? rows
          : [el("tr", {}, el("td", { colspan: String(headers.length), className: "empty", text: "暂无数据" }))]),
      ),
    ),
  );
}

function toast(message, tone = "") {
  els.toast.textContent = message;
  els.toast.className = `toast ${tone}`.trim();
  els.toast.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => {
    els.toast.hidden = true;
  }, 4200);
}

function saveSession(tokens) {
  state.session = tokens;
  sessionStorage.setItem(STORAGE_KEY, JSON.stringify(tokens));
}

function clearSession() {
  state.session = null;
  state.me = null;
  state.inviteLink = null;
  state.inviteEmailSent = false;
  state.recoveryLink = null;
  state.linkBase = null;
  state.linkBaseCustom = false;
  stopTaskWatcher();
  stopCardsWatcher();
  sessionStorage.removeItem(STORAGE_KEY);
  sessionStorage.removeItem(LEGACY_STORAGE_KEY);
}

async function refreshActiveTaskBadge() {
  if (!state.session || els.appView.hidden) return;
  try {
    const tasks = await api("/api/v1/tasks");
    const count = tasks.filter((task) => ["queued", "running"].includes(task.status)).length;
    if (count !== state.activeTasks) {
      state.activeTasks = count;
      buildNav();
    }
  } catch {
    // Badge polling is best-effort and must never interrupt the current view.
  }
}

function stopTaskWatcher() {
  if (state.taskBadgeTimer) {
    clearInterval(state.taskBadgeTimer);
    state.taskBadgeTimer = null;
  }
  state.activeTasks = 0;
}

function startTaskWatcher() {
  stopTaskWatcher();
  refreshActiveTaskBadge();
  state.taskBadgeTimer = setInterval(refreshActiveTaskBadge, 10000);
}

async function refreshCardsBadge() {
  if (!state.session || els.appView.hidden) return;
  try {
    const data = await api("/api/v1/cards/unread-count");
    const unread = data.unread || 0;
    if (unread !== state.cardsUnread) {
      state.cardsUnread = unread;
      buildNav();
    }
  } catch {
    // Badge polling is best-effort.
  }
}

function stopCardsWatcher() {
  if (state.cardsBadgeTimer) {
    clearInterval(state.cardsBadgeTimer);
    state.cardsBadgeTimer = null;
  }
  if (state.cardsUnread !== 0) {
    state.cardsUnread = 0;
    if (state.me) buildNav();
  }
}

function startCardsWatcher() {
  stopCardsWatcher();
  refreshCardsBadge();
  state.cardsBadgeTimer = setInterval(refreshCardsBadge, 10000);
}

// Message cards (cross-device task / export / system cards) shown inside the
// unified "通知中心" page instead of a separate top-bar drawer.
function cardItemElement(card, onChanged) {
  const actions = el("div", { className: "header-actions" });
  for (const link of (card.payload?.links || [])) {
    if (typeof link.url === "string" && link.url.startsWith("#")) {
      actions.append(
        el("button", {
          type: "button",
          className: "link-button",
          text: link.label || "查看",
          onclick: () => navigate(link.url.slice(1)),
        }),
      );
    }
  }
  if (card.status === "unread") {
    actions.append(
      el("button", {
        type: "button",
        className: "secondary small",
        text: "标为已读",
        onclick: async () => {
          try {
            await api(`/api/v1/cards/${encodeURIComponent(card.id)}/read`, { method: "POST" });
            await onChanged();
          } catch (error) {
            toast(error.message || "操作失败", "error");
          }
        },
      }),
    );
  }
  return el(
    "div",
    { className: `card-item ${card.severity || "info"} ${card.status === "unread" ? "unread" : ""}`.trim() },
    el(
      "div",
      { className: "card-item-head" },
      el("strong", { text: card.title }),
      badge(card.status === "unread" ? "未读" : card.status === "acked" ? "已确认" : "已读", card.status === "unread" ? "brand" : "neutral"),
    ),
    el("p", { className: "muted", text: card.summary || "—" }),
    el("small", { text: `${card.kind} · ${formatDate(card.created_at)}` }),
    actions.children.length ? actions : null,
  );
}

function readSession() {
  try {
    const stored = sessionStorage.getItem(STORAGE_KEY) || sessionStorage.getItem(LEGACY_STORAGE_KEY);
    const parsed = JSON.parse(stored || "null");
    if (parsed && typeof parsed.access_token === "string" && typeof parsed.refresh_token === "string") {
      state.session = parsed;
      sessionStorage.setItem(STORAGE_KEY, JSON.stringify(parsed));
      sessionStorage.removeItem(LEGACY_STORAGE_KEY);
    }
  } catch {
    sessionStorage.removeItem(STORAGE_KEY);
    sessionStorage.removeItem(LEGACY_STORAGE_KEY);
  }
}

async function refreshSession() {
  if (!state.session?.refresh_token) throw new Error("会话已失效");
  if (!state.refreshPromise) {
    state.refreshPromise = (async () => {
      const response = await fetch("/api/v1/auth/refresh", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: state.session.refresh_token }),
      });
      if (!response.ok) throw new Error("会话已失效，请重新登录");
      saveSession(await response.json());
    })().finally(() => {
      state.refreshPromise = null;
    });
  }
  await state.refreshPromise;
}

async function api(path, options = {}, retry = true) {
  const headers = { ...(options.headers || {}) };
  if (state.session?.access_token) headers.Authorization = `Bearer ${state.session.access_token}`;
  if (options.body !== undefined && !(options.body instanceof FormData) && !(options.body instanceof Blob) && !(options.body instanceof ArrayBuffer) && !(options.body instanceof URLSearchParams)) {
    headers["Content-Type"] = "application/json";
  }
  const response = await fetch(path, { ...options, headers });
  if (response.status === 401 && retry && state.session?.refresh_token) {
    await refreshSession();
    return api(path, options, false);
  }
  if (!response.ok) {
    let detail = `请求失败（${response.status}）`;
    try {
      const body = await response.json();
      if (typeof body.detail === "string") detail = body.detail;
      else if (Array.isArray(body.detail)) detail = body.detail.map((item) => item.msg).join("；");
    } catch {
      // Keep the status-based message when the response is not JSON.
    }
    const error = new Error(detail);
    error.status = response.status;
    throw error;
  }
  if (response.status === 204) return null;
  const type = response.headers.get("content-type") || "";
  return type.includes("application/json") ? response.json() : response.text();
}

function joinProjectPath(base, name) {
  return [base, name]
    .map((part) => String(part || "").replace(/^\/+|\/+$/g, ""))
    .filter(Boolean)
    .join("/");
}

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = String(reader.result || "");
      resolve(result.includes(",") ? result.slice(result.indexOf(",") + 1) : result);
    };
    reader.onerror = () => reject(new Error("读取文件失败"));
    reader.readAsDataURL(file);
  });
}

async function authFetch(path, options = {}, retry = true) {
  const headers = { ...(options.headers || {}) };
  if (state.session?.access_token) headers.Authorization = `Bearer ${state.session.access_token}`;
  const response = await fetch(path, { ...options, headers });
  if (response.status === 401 && retry && state.session?.refresh_token) {
    await refreshSession();
    return authFetch(path, options, false);
  }
  if (!response.ok) {
    let detail = `请求失败（${response.status}）`;
    try {
      const body = await response.json();
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      // Keep the status-based message.
    }
    const error = new Error(detail);
    error.status = response.status;
    throw error;
  }
  return response;
}

async function downloadProjectFile(projectId, path) {
  const response = await authFetch(
    `/api/v1/projects/${projectId}/files/download?path=${encodeURIComponent(path)}`,
  );
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const link = el("a", { href: url, download: path.split("/").pop() || "download" });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
}

function entryFile(entry) {
  return new Promise((resolve, reject) => entry.file(resolve, reject));
}

function readAllDirectoryEntries(reader) {
  return new Promise((resolve, reject) => {
    const collected = [];
    const step = () => {
      reader.readEntries((batch) => {
        if (!batch.length) {
          resolve(collected);
          return;
        }
        collected.push(...batch);
        step();
      }, reject);
    };
    step();
  });
}

async function walkDroppedEntry(entry, prefix, output) {
  if (entry.isFile) {
    const file = await entryFile(entry);
    output.push({ file, relPath: prefix ? `${prefix}${entry.name}` : entry.name });
  } else if (entry.isDirectory) {
    const children = await readAllDirectoryEntries(entry.createReader());
    for (const child of children) await walkDroppedEntry(child, `${prefix}${entry.name}/`, output);
  }
}

async function collectDroppedItems(dataTransfer) {
  if (!dataTransfer) return [];
  const items = dataTransfer.items ? Array.from(dataTransfer.items) : [];
  const roots = [];
  for (const item of items) {
    if (item.kind !== "file") continue;
    const entry = typeof item.webkitGetAsEntry === "function" ? item.webkitGetAsEntry() : null;
    if (entry) roots.push(entry);
  }
  if (!roots.length) {
    return Array.from(dataTransfer.files || []).map((file) => ({ file, relPath: file.name }));
  }
  const output = [];
  for (const entry of roots) await walkDroppedEntry(entry, "", output);
  return output;
}

const authPanels = {
  login: els.loginPanel,
  register: els.registerPanel,
  forgot: els.forgotPanel,
  reset: els.resetPanel,
};

function showAuthMode(mode = "login", message = "") {
  const selected = authPanels[mode] ? mode : "login";
  els.bootstrapView.hidden = true;
  els.appView.hidden = true;
  els.loginView.hidden = false;
  document.querySelector("#lifecycle-login-notice").hidden = true;
  document.querySelector("#bootstrap-link").hidden = true;
  for (const [name, panel] of Object.entries(authPanels)) panel.hidden = name !== selected;
  for (const selector of ["#register-error", "#forgot-error", "#reset-error"]) {
    const box = document.querySelector(selector);
    box.textContent = "";
    box.hidden = true;
  }
  document.querySelector("#forgot-message").hidden = true;
  document.querySelector("#reset-message").hidden = true;
  els.loginError.textContent = selected === "login" ? message : "";
  els.loginError.hidden = selected !== "login" || !message;
  document.querySelector("#password").value = "";
}

function showLogin(message = "") {
  showAuthMode("login", message);
}

async function handleError(error) {
  const message = error?.message || "操作失败";
  if (error?.status === 401) {
    clearSession();
    showLogin("登录已失效，请重新登录");
    return;
  }
  toast(message, "error");
  clear(els.view);
  els.view.append(panel("加载失败", null, el("p", { className: "error", text: message })));
}

const NAV_ICONS = {
  workspace:
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><rect x="3.5" y="3.5" width="7" height="7" rx="1.6" fill="none" stroke="currentColor" stroke-width="1.9"/><rect x="13.5" y="3.5" width="7" height="7" rx="1.6" fill="none" stroke="currentColor" stroke-width="1.9"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.6" fill="none" stroke="currentColor" stroke-width="1.9"/><rect x="13.5" y="13.5" width="7" height="7" rx="1.6" fill="none" stroke="currentColor" stroke-width="1.9"/></svg>',
  "model-settings":
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><circle cx="8" cy="15.5" r="4" fill="none" stroke="currentColor" stroke-width="1.9"/><path d="M10.9 12.7 20 3.6M15.6 8.1l3.1 3.1M12.2 11.5l2.4 2.4" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  "data-export":
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M12 4v11m0 0 4-4m-4 4-4-4M5 20h14" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  lifecycle:
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M12 3.2 19 6v5.2c0 4.3-2.9 7.7-7 9.6-4.1-1.9-7-5.3-7-9.6V6Z" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round"/><path d="m9 12 2.2 2.2L15.4 10" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  notifications:
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M6.2 16.2V11a5.8 5.8 0 1 1 11.6 0v5.2l1.5 2H4.7Z" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round"/><path d="M10 20.3a2.1 2.1 0 0 0 4 0" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>',
  projects:
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M3.2 7.4A1.9 1.9 0 0 1 5.1 5.5h3.7c.6 0 1.1.2 1.5.7l1.3 1.6H19a1.8 1.8 0 0 1 1.8 1.8V17a1.8 1.8 0 0 1-1.8 1.8H5A1.8 1.8 0 0 1 3.2 17Z" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round"/></svg>',
  knowledge:
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M4 5.6C4 4.2 5.1 3 6.5 3H20v15H6.5A2.5 2.5 0 0 0 4 20.5Z" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round"/><path d="M8.3 7.6h7.2M8.3 11.1h4.8" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>',
  roles:
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><circle cx="12" cy="8" r="3.6" fill="none" stroke="currentColor" stroke-width="1.9"/><path d="M5 20a7 7 0 0 1 14 0" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>',
  overview:
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M4 20v-8.5M10 20V5M16 20v-5.5M3 20h18" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  tasks:
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><rect x="5" y="4" width="14" height="17" rx="2.2" fill="none" stroke="currentColor" stroke-width="1.9"/><path d="M9.2 4.2h5.6v2.8H9.2Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/><path d="m8.8 12.6 2 2 4.4-4.4" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  devices:
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><rect x="3.2" y="4.2" width="17.6" height="11.6" rx="2" fill="none" stroke="currentColor" stroke-width="1.9"/><path d="M8.5 20h7M12 15.8V20" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>',
  "admin-users":
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><circle cx="9" cy="8" r="3.2" fill="none" stroke="currentColor" stroke-width="1.9"/><path d="M3.2 19.4a5.8 5.8 0 0 1 11.6 0" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/><path d="M15.8 5.4a3.2 3.2 0 0 1 0 5.4M17.4 19.4a5.6 5.6 0 0 0-1.9-4.2" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>',
  "admin-lifecycle":
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><circle cx="12" cy="12" r="8.4" fill="none" stroke="currentColor" stroke-width="1.9"/><path d="M12 7.6V12l3 2" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  "admin-model":
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><rect x="7" y="7" width="10" height="10" rx="2.2" fill="none" stroke="currentColor" stroke-width="1.9"/><path d="M10 3.2v3.8M14 3.2v3.8M10 17v3.8M14 17v3.8M3.2 10H7M3.2 14H7M17 10h3.8M17 14h3.8" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>',
  "admin-plugins":
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M12 3 20 7.4v9.2L12 21l-8-4.4V7.4Z" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round"/><path d="M12 12 20 7.4M12 12v9M12 12 4 7.4" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round"/></svg>',
  "admin-server":
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><rect x="3.6" y="4" width="16.8" height="6.8" rx="2" fill="none" stroke="currentColor" stroke-width="1.9"/><rect x="3.6" y="13.2" width="16.8" height="6.8" rx="2" fill="none" stroke="currentColor" stroke-width="1.9"/><path d="M7.4 7.4h.02M7.4 16.6h.02" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/></svg>',
};

const navItems = [
  { key: "workspace", label: "DSH 工作区", kicker: "NATIVE WORKSPACE", title: "DSH 工作区", render: renderWorkspace },
  { key: "model-settings", label: "模型设置", kicker: "MODEL ACCESS", title: "模型凭据", render: renderModelSettings },
  { key: "data-export", label: "数据导出", kicker: "DATA PORTABILITY", title: "我的数据", render: renderDataExport },
  { key: "lifecycle", label: "账号安全", kicker: "ACCOUNT SECURITY", title: "账号安全", render: renderLifecycle },
  { key: "notifications", label: "通知中心", kicker: "NOTIFICATIONS", title: "通知中心", render: renderNotifications },
  { key: "projects", label: "项目", kicker: "PROJECTS", title: "项目与角色", render: renderProjects },
  { key: "knowledge", label: "知识库", kicker: "KNOWLEDGE", title: "知识库", render: renderKnowledge, children: [
    { key: "docs", label: "我的文档" },
    { key: "upload", label: "上传文档" },
    { key: "qa", label: "检索与问答" },
  ] },
  { key: "roles", label: "角色", kicker: "ROLE RUNTIME", title: "角色与终端", render: renderRoles, children: [
    { key: "mine", label: "我的角色" },
    { key: "import", label: "导入角色" },
  ] },
  { key: "overview", label: "概览", kicker: "OVERVIEW", title: "概览", render: renderOverview },
  { key: "tasks", label: "自动化任务", kicker: "AUTOMATION", title: "自动化任务", render: renderTasks, children: [
    { key: "list", label: "任务列表" },
    { key: "dispatch", label: "派发任务" },
  ] },
  { key: "devices", label: "执行节点", kicker: "AGENT NODES", title: "执行节点", render: renderDevices, children: [
    { key: "list", label: "节点列表" },
    { key: "pair", label: "终端绑定" },
    { key: "register", label: "手动登记" },
  ] },
  { key: "admin-users", label: "用户管理", kicker: "ADMIN", title: "用户与工作区", render: renderAdminUsers, admin: true, children: [
    { key: "members", label: "成员列表" },
    { key: "create", label: "创建成员" },
    { key: "invite", label: "邀请注册" },
  ] },
  { key: "admin-lifecycle", label: "生命周期", kicker: "ADMIN", title: "账号与数据生命周期", render: renderAdminLifecycle, admin: true, children: [
    { key: "status", label: "生命周期状态" },
    { key: "takeover", label: "新管理员接管" },
    { key: "danger", label: "危险操作" },
  ] },
  { key: "admin-model", label: "默认模型", kicker: "ADMIN", title: "默认模型方案", render: renderAdminModel, admin: true },
  { key: "admin-plugins", label: "插件治理", kicker: "ADMIN", title: "第三方插件治理", render: renderAdminPlugins, admin: true, children: [
    { key: "installed", label: "已安装插件" },
    { key: "trust-keys", label: "可信公钥" },
    { key: "allowlist", label: "来源白名单" },
  ] },
  { key: "admin-server", label: "服务器", kicker: "ADMIN", title: "服务器概览", render: renderAdminServer, admin: true },
];

const SIDEBAR_STORAGE_KEY = "sicfan-sidebar-collapsed";
const SIDEBAR_COLLAPSE_SVG =
  '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">' +
  '<path d="M14.5 6 8.5 12l6 6" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>' +
  "</svg>";
const SIDEBAR_EXPAND_SVG =
  '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">' +
  '<path d="M9.5 6l6 6-6 6" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>' +
  "</svg>";
const NAV_CARET_SVG =
  '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">' +
  '<path d="M9 5.5 15.5 12 9 18.5" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>' +
  "</svg>";
const sidebarMobileQuery = typeof window.matchMedia === "function" ? window.matchMedia("(max-width: 760px)") : null;

function applySidebarState() {
  const mobile = Boolean(sidebarMobileQuery && sidebarMobileQuery.matches);
  const collapsed = Boolean(state.sidebarCollapsed) && !mobile;
  if (els.appShell) els.appShell.classList.toggle("sidebar-collapsed", collapsed);
  buildNav();
  if (!els.sidebarToggle) return;
  els.sidebarToggle.innerHTML = collapsed ? SIDEBAR_EXPAND_SVG : SIDEBAR_COLLAPSE_SVG;
  const label = collapsed ? "展开侧边栏" : "收起侧边栏";
  els.sidebarToggle.title = label;
  els.sidebarToggle.setAttribute("aria-label", label);
  els.sidebarToggle.setAttribute("aria-expanded", String(!collapsed));
}

function toggleSidebar() {
  if (sidebarMobileQuery && sidebarMobileQuery.matches) return;
  state.sidebarCollapsed = !state.sidebarCollapsed;
  try {
    localStorage.setItem(SIDEBAR_STORAGE_KEY, state.sidebarCollapsed ? "1" : "0");
  } catch {
    /* localStorage may be unavailable; the toggle still works for this page. */
  }
  applySidebarState();
}

function navItemByKey(key) {
  return navItems.find((entry) => entry.key === key);
}
function groupChildren(key) {
  const item = navItemByKey(key);
  return Array.isArray(item?.children) ? item.children : [];
}
function groupTab(key) {
  const children = groupChildren(key);
  if (!children.length) return "";
  const current = state.navTabs[key];
  return children.some((child) => child.key === current) ? current : children[0].key;
}
function setGroupTab(key, tab) {
  if (groupChildren(key).some((child) => child.key === tab)) state.navTabs[key] = tab;
}
function groupExpanded(key) {
  return Boolean(state.navExpanded[key]);
}
function setGroupExpanded(key, value) {
  state.navExpanded[key] = Boolean(value);
}

function visibleNavItems() {
  return navItems.filter((item) => {
    if (item.admin && state.me?.role !== "admin") return false;
    if (state.me?.account_state && state.me.account_state !== "active") {
      return ["lifecycle", "data-export", "notifications"].includes(item.key);
    }
    return true;
  });
}

// URL hash is the single source of truth for the current page, so a refresh
// (or a shared link) restores the module, sub-tab and detail page picked here.
let appliedRouteHash = "";

function defaultRoute() {
  if (state.me?.account_state && state.me.account_state !== "active") {
    return { key: "lifecycle", tab: "", id: "" };
  }
  return { key: state.me?.role === "admin" ? "overview" : "workspace", tab: "", id: "" };
}

function routeHash(route) {
  const key = route?.key || defaultRoute().key;
  if (route?.id) return `#/${encodeURIComponent(key)}/${encodeURIComponent(route.id)}`;
  if (route?.tab) return `#/${encodeURIComponent(key)}/${encodeURIComponent(route.tab)}`;
  return `#/${encodeURIComponent(key)}`;
}

function currentRouteHash() {
  const key = state.view;
  const item = navItemByKey(key);
  if (!item) return routeHash(defaultRoute());
  if (key === "projects" && state.projectId) return routeHash({ key, id: state.projectId });
  if (key === "roles" && state.roleId) return routeHash({ key, id: state.roleId });
  if (item.children && item.children.length) return routeHash({ key, tab: groupTab(key) });
  return routeHash({ key });
}

function parseRoute(hash) {
  const raw = String(hash || "").replace(/^#\/?/, "").trim();
  if (!raw) return null;
  const segments = raw.split("/").filter(Boolean);
  if (!segments.length) return null;
  let decoded;
  try {
    decoded = segments.map((segment) => decodeURIComponent(segment));
  } catch {
    return null;
  }
  const [key, second = "", ...rest] = decoded;
  if (rest.length || !visibleNavItems().some((entry) => entry.key === key)) return null;
  const item = navItemByKey(key);
  if (!item) return null;
  const route = { key, tab: "", id: "" };
  if (key === "projects") {
    if (second) route.id = second;
    return route;
  }
  if (key === "roles") {
    if (!second) {
      route.tab = groupChildren("roles")[0]?.key || "mine";
      return route;
    }
    if (groupChildren("roles").some((child) => child.key === second)) route.tab = second;
    else route.id = second;
    return route;
  }
  if (item.children && item.children.length) {
    if (!second) {
      route.tab = item.children[0].key;
      return route;
    }
    if (!item.children.some((child) => child.key === second)) return null;
    route.tab = second;
    return route;
  }
  return second ? null : route;
}

function syncRouteHash({ replace = false } = {}) {
  const hash = currentRouteHash();
  appliedRouteHash = hash;
  if (typeof history === "undefined" || location.hash === hash) return;
  const target = `${location.pathname}${location.search}${hash}`;
  try {
    if (replace) history.replaceState({}, "", target);
    else history.pushState({}, "", target);
  } catch {
    location.hash = hash;
  }
}

async function applyLocationRoute() {
  if (!state.session || els.appView.hidden) return;
  const route = parseRoute(location.hash) || defaultRoute();
  if (routeHash(route) === appliedRouteHash) {
    // Same logical page (e.g. back to an entry that only differs by hash
    // spelling); canonicalize the URL without re-rendering the view.
    syncRouteHash({ replace: true });
    return;
  }
  await navigate(route.key, { tab: route.tab, id: route.id, replace: true });
}

function buildNav() {
  clear(els.nav);
  const mobile = Boolean(sidebarMobileQuery && sidebarMobileQuery.matches);
  for (const item of visibleNavItems()) {
    const count = item.key === "tasks" ? state.activeTasks : item.key === "notifications" ? state.cardsUnread : 0;
    const active = state.view === item.key;
    const title = count > 0 ? `${item.label}（${count}）` : item.label;
    if (item.children && item.children.length) {
      const expanded = groupExpanded(item.key) && (mobile || !state.sidebarCollapsed);
      const currentTab = groupTab(item.key);
      const group = el("div", { className: `nav-group${expanded ? " expanded" : ""}` });
      const toggle = el("button", {
        type: "button",
        title: expanded ? `${title}（点击收起）` : `${title}（点击展开）`,
        className: `nav-group-toggle${active ? " active" : ""}`,
        "aria-expanded": String(expanded),
        onclick: () => toggleNavGroup(item.key),
      });
      const icon = el("span", { className: "nav-icon", "aria-hidden": "true" });
      icon.innerHTML = NAV_ICONS[item.key] || "";
      const caret = el("span", { className: "nav-caret", "aria-hidden": "true" });
      caret.innerHTML = NAV_CARET_SVG;
      toggle.append(icon, el("span", { className: "nav-label", text: item.label }), caret);
      if (count > 0) toggle.append(el("span", { className: "nav-count", text: String(count) }));
      group.append(toggle);
      if (expanded) {
        const subList = el("div", { className: "nav-sub-list" });
        for (const child of item.children) {
          const subActive = active && currentTab === child.key;
          subList.append(el("button", {
            type: "button",
            className: `nav-sub${subActive ? " active" : ""}`,
            "aria-current": subActive ? "page" : null,
            text: child.label,
            onclick: () => openNavTab(item.key, child.key),
          }));
        }
        group.append(subList);
      }
      els.nav.append(group);
      continue;
    }
    const button = el("button", {
      type: "button",
      title,
      className: active ? "active" : "",
      "aria-current": active ? "page" : null,
      onclick: () => navigate(item.key),
    });
    const icon = el("span", { className: "nav-icon", "aria-hidden": "true" });
    icon.innerHTML = NAV_ICONS[item.key] || "";
    button.append(icon, el("span", { className: "nav-label", text: item.label }));
    if (count > 0) button.append(el("span", { className: "nav-count", text: String(count) }));
    els.nav.append(button);
  }
}

async function toggleNavGroup(key) {
  if (!groupChildren(key).length) return;
  const mobile = Boolean(sidebarMobileQuery && sidebarMobileQuery.matches);
  if (state.sidebarCollapsed && !mobile) {
    // Icon-only rail cannot show the sub items; open the group's default page instead.
    await navigate(key);
    return;
  }
  setGroupExpanded(key, !groupExpanded(key));
  buildNav();
}

async function openNavTab(key, tab) {
  setGroupTab(key, tab);
  await navigate(key);
}

async function navigate(key, options = {}) {
  const { tab = "", id = "", replace = false } = options;
  const item = navItems.find((entry) => entry.key === key && (!entry.admin || state.me?.role === "admin"));
  if (!item) return;
  if (state.taskTimer) {
    clearTimeout(state.taskTimer);
    state.taskTimer = null;
  }
  if (state.exportTimer) {
    clearTimeout(state.exportTimer);
    state.exportTimer = null;
  }
  if (item.children && item.children.length) {
    if (tab && item.children.some((child) => child.key === tab)) setGroupTab(key, tab);
    else if (!item.children.some((child) => child.key === state.navTabs[key])) setGroupTab(key, item.children[0].key);
  }
  if (key === "roles" && id) return openRole(id, { replace });
  if (key === "projects" && id) return openProject(id, "", { replace });
  state.view = key;
  state.projectId = null;
  state.projectDir = "";
  state.roleId = null;
  state.roleUsage = null;
  state.roleToken = null;
  state.roleTokenExpiry = null;
  if (item.children && item.children.length) setGroupExpanded(key, true);
  buildNav();
  syncRouteHash({ replace });
  els.viewTitle.textContent = item.title;
  els.viewKicker.textContent = item.kicker;
  clear(els.view);
  els.view.append(el("div", { className: "empty", text: "正在加载…" }));
  try {
    await item.render();
  } catch (error) {
    await handleError(error);
  }
}

function metric(label, value, note = "") {
  return el(
    "div",
    { className: "metric" },
    el("span", { text: label }),
    el("strong", { text: String(value) }),
    note ? el("small", { text: note }) : null,
  );
}

function workspaceCard(workspace) {
  const configured = Boolean(workspace.dsh_web_configured || workspace.dsh_web_url);
  return el(
    "section",
    { className: "work-card" },
    el("p", { className: "eyebrow", text: "NATIVE DSH WEB" }),
    el("h2", { text: configured ? "DSH 原生工作区已接通" : "工作区尚未配置" }),
    el(
      "p",
      {
        text: configured
          ? "工作区运行在独立的 DSH Web 实例中。入口为一次性短期票据，DSH 启动令牌不会进入浏览器地址栏。"
          : "管理员需要先为你的账号绑定独立 DSH 公开入口，并由受控 supervisor 管理实例。",
      },
    ),
    configured
      ? el(
          "div",
          { className: "actions" },
          el("button", {
            className: "primary",
            type: "button",
            text: "打开 DSH 工作区",
            onclick: (event) => launchWorkspace(event.currentTarget),
          }),
        )
      : null,
  );
}

function workspaceHero(workspace) {
  const configured = Boolean(workspace.dsh_web_configured || workspace.dsh_web_url);
  return el(
    "section",
    { className: "workspace-hero" },
    el("div", { className: "workspace-hero-copy" },
      el("p", { className: "eyebrow", text: "DEEPSEEK HARNESS · NATIVE UI" }),
      el("h2", { text: configured ? "在 DSH 原生工作区继续" : "DSH 工作区尚未接通" }),
      el("p", {
        className: "workspace-lead",
        text: configured
          ? "对话、文件、会话历史、插件与工作区操作全部在 DSH 内完成。SicFAN 每次生成 30–60 秒一次性入口票据，由受控 launch 服务完成 DSH 登录并写入会话 Cookie。"
          : "管理员需要先绑定你的独立 DSH 公开入口，由 supervisor 按需启动实例。",
      }),
      configured
        ? el("div", { className: "workspace-actions" },
            el("button", {
              className: "workspace-primary",
              type: "button",
              text: "打开 DSH 工作区 ↗",
              onclick: (event) => launchWorkspace(event.currentTarget),
            }),
          )
        : el("div", { className: "workspace-status" }, el("span", { text: "等待管理员配置入口" })),
    ),
    el("div", { className: "workspace-mark", text: "DSH" }),
  );
}

function workspaceFeature(icon, title, text) {
  return el(
    "div",
    { className: "feature" },
    el("span", { className: "feature-icon", text: icon }),
    el("strong", { text: title }),
    el("p", { text }),
  );
}

let launchInFlight = false;

async function launchWorkspace(button) {
  if (launchInFlight) return;
  launchInFlight = true;
  const original = button?.textContent;
  if (button) {
    button.disabled = true;
    button.textContent = "正在生成一次性入口…";
  }
  const tab = window.open("about:blank", "_blank");
  try {
    const launched = await api("/api/v1/workspace/launch", { method: "POST" });
    if (tab) {
      tab.opener = null;
      tab.location.href = launched.launch_url;
    } else {
      openUrl(launched.launch_url);
    }
    toast("已生成一次性入口，正在打开 DSH 工作区", "success");
  } catch (error) {
    if (tab) tab.close();
    toast(error?.message || "无法打开 DSH 工作区", "error");
  } finally {
    launchInFlight = false;
    if (button) {
      button.disabled = false;
      button.textContent = original;
    }
  }
}

function openUrl(url) {
  // Open the short-lived launch URL as a normal top-level tab so the DSH
  // subdomain session cookie produced by the launch service is retained.
  window.open(url, "_blank", "noopener");
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast("已复制到剪贴板", "success");
  } catch {
    const area = el("textarea", { value: text, className: "clipboard-helper" });
    document.body.append(area);
    area.select();
    document.execCommand("copy");
    area.remove();
    toast("已复制到剪贴板", "success");
  }
}

async function renderOverview() {
  const [workspace, devices, tasks] = await Promise.all([
    api("/api/v1/workspace"),
    api("/api/v1/devices"),
    api("/api/v1/tasks"),
  ]);
  const activeTasks = tasks.filter((task) => task.status === "queued" || task.status === "running").length;
  const cards = [
    metric("DSH 工作区", workspace.dsh_web_configured ? "已接通" : "待配置", workspace.dsh_web_configured ? "原生会话与插件" : "联系管理员"),
    metric("执行节点", devices.length, "私有与共享"),
    metric("进行中任务", activeTasks, `共 ${tasks.length} 项`),
    metric("数据归属", "DSH", "会话与文件不在中枢复制"),
  ];
  const serverCards =
    state.me?.role === "admin"
      ? await api("/api/v1/admin/stats").then((stats) => [
          metric("用户", stats.users, "全组账号"),
          metric("共享节点", stats.shared_devices, `共 ${stats.devices} 个设备`),
          metric("数据库", formatBytes(stats.database_bytes), `磁盘剩余 ${formatBytes(stats.disk_free_bytes)}`),
        ])
      : [];
  els.view.replaceChildren(workspaceCard(workspace), el("div", { className: "metric-grid" }, ...cards, ...serverCards));
}

async function renderWorkspace() {
  const workspace = await api("/api/v1/workspace");
  els.view.replaceChildren(
    workspaceHero(workspace),
    el("div", { className: "feature-grid" },
      workspaceFeature("◈", "原生对话", "使用 DSH 的完整会话体验、工具调用和上下文管理。"),
      workspaceFeature("▤", "真实工作区", "文件读写、搜索和变更都在独立 DSH workspace 中完成。"),
      workspaceFeature("⌘", "插件生态", "在 DSH 内浏览、安装和管理原生插件与自定义索引。"),
      workspaceFeature("◎", "独立数据", "每个用户使用独立 DSH_HOME，会话与插件不会混用。"),
    ),
    panel(
      "数据边界",
      "SicFAN 不再维护第二套聊天输入输出。",
      el("p", { className: "muted" },
        "中枢只保存账号、DSH 入口、执行节点和自动化任务。打开工作区后，对话、文件、会话历史和插件数据均由 DSH 自己持久化。",
      ),
    ),
  );
}

async function renderModelSettings() {
  const info = await api("/api/v1/workspace/model-credential");
  const sourceLabel = {
    personal: "个人 Key",
    platform: "平台默认 Key",
    none: "未配置",
  }[info.source] || info.source;
  const sourceTone = info.source === "personal" ? "success" : info.source === "platform" ? "brand" : "warning";
  const form = el(
    "form",
    { className: "form-grid" },
    el("label", {},
      "新的 DeepSeek API Key",
      el("input", {
        name: "api_key",
        type: "password",
        required: true,
        minlength: "20",
        maxlength: "512",
        autocomplete: "off",
        spellcheck: "false",
        placeholder: "sk-…（只写入你的 DSH_HOME）",
      }),
    ),
    el("button", { className: "primary", type: "submit", text: "保存个人 Key" }),
  );
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const apiKey = String(new FormData(form).get("api_key") || "").trim();
    try {
      await api("/api/v1/workspace/model-credential", {
        method: "PUT",
        body: JSON.stringify({ api_key: apiKey }),
      });
      form.reset();
      toast("个人模型 Key 已生效", "success");
      await renderModelSettings();
    } catch (error) {
      if (error?.status === 401) await handleError(error);
      else toast(error.message, "error");
    }
  });

  const actions = [el("span", { className: `badge ${sourceTone}`, text: sourceLabel })];
  if (info.source === "personal") {
    actions.push(el("button", {
      className: "secondary small",
      type: "button",
      text: "切换为默认方案",
      onclick: async () => {
        if (!confirm("移除个人 Key 后将回退到平台默认 Key（如果已配置），继续？")) return;
        try {
          await api("/api/v1/workspace/model-credential", { method: "DELETE" });
          toast("个人 Key 已移除", "success");
          await renderModelSettings();
        } catch (error) {
          if (error?.status === 401) await handleError(error);
          else toast(error.message, "error");
        }
      },
    }));
  }

  els.view.replaceChildren(
    panel(
      "模型凭据",
      "SicFAN 账号是唯一登录入口；这里保存的 Key 会写入你的独立 DSH_HOME。",
      el("div", { className: "credential-status" },
        el("div", {},
          el("strong", { text: info.message }),
          el("p", {
            className: "muted",
            text: info.default_base_url
              ? `默认接口：${info.default_base_url} · DSH 自动热加载，不需要登录 DSH`
              : "DSH 会自动热加载凭据，不需要重启，也不需要登录 DSH。",
          }),
        ),
        el("div", { className: "actions" }, ...actions),
      ),
      form,
      el("p", { className: "muted" },
        "Key 不会写入 SicFAN 数据库，也不会在页面回显。它只保存在 DSH 的私有凭据文件中；未设置个人 Key 时使用平台默认 Key。",
      ),
    ),
    panel(
      "使用顺序",
      null,
      el("ol", { className: "steps" },
        el("li", { text: "在这里保存个人 Key，或由管理员配置平台 Key。" }),
        el("li", { text: "回到“DSH 工作区”打开 DSH。DSH 会自动使用已保存的凭据。" }),
        el("li", { text: "如果 DSH 已经打开，凭据会热加载；模型列表未刷新时刷新页面即可。" }),
      ),
    ),
  );
}

async function fetchExportDownload(url, button) {
  const previous = button.textContent;
  button.disabled = true;
  button.textContent = "正在下载…";
  try {
    let response = await fetch(url, {
      headers: state.session?.access_token ? { Authorization: `Bearer ${state.session.access_token}` } : {},
    });
    if (response.status === 401 && state.session?.refresh_token) {
      await refreshSession();
      response = await fetch(url, {
        headers: { Authorization: `Bearer ${state.session.access_token}` },
      });
    }
    if (!response.ok) {
      let message = `导出失败（${response.status}）`;
      try {
        const body = await response.json();
        if (typeof body.detail === "string") message = body.detail;
      } catch {
        // Keep the status-based message.
      }
      throw new Error(message);
    }
    const blob = await response.blob();
    const disposition = response.headers.get("content-disposition") || "";
    const match = disposition.match(/filename="([^"]+)"/);
    const filename = match ? match[1] : `aop-export-${state.me?.username || "user"}.zip`;
    const objectUrl = URL.createObjectURL(blob);
    const anchor = el("a", { href: objectUrl, download: filename });
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(objectUrl);
    toast("数据导出已下载", "success");
    return true;
  } catch (error) {
    if (error?.status === 401) await handleError(error);
    else toast(error.message || "导出失败", "error");
    return false;
  } finally {
    button.disabled = false;
    button.textContent = previous;
  }
}

async function renderDataExport() {
  if (state.exportTimer) {
    clearTimeout(state.exportTimer);
    state.exportTimer = null;
  }
  const jobs = await api("/api/v1/account/exports");
  const directButton = el("button", {
    className: "secondary",
    type: "button",
    text: "立即导出并下载 ZIP",
    onclick: async () => {
      await fetchExportDownload("/api/v1/account/export", directButton);
    },
  });
  const jobButton = el("button", {
    className: "primary",
    type: "button",
    text: "创建后台导出任务",
    onclick: async () => {
      jobButton.disabled = true;
      jobButton.textContent = "正在创建…";
      try {
        await api("/api/v1/account/exports", { method: "POST" });
        toast("后台导出任务已创建", "success");
        await renderDataExport();
      } catch (error) {
        if (error?.status === 401) await handleError(error);
        else toast(error.message, "error");
      } finally {
        jobButton.disabled = false;
        jobButton.textContent = "创建后台导出任务";
      }
    },
  });

  const jobRows = jobs.map((job) =>
    el("tr", {},
      el("td", {}, el("code", { text: shortId(job.id) })),
      el("td", {}, badge(job.status, statusTone(job.status))),
      el("td", { text: job.bytes ? formatBytes(job.bytes) : "—" }),
      el("td", { text: formatDate(job.created_at) }),
      el("td", { text: job.expires_at ? formatDate(job.expires_at) : "—" }),
      el("td", { className: "actions" },
        job.downloadable
          ? el("button", {
              className: "primary small",
              type: "button",
              text: "下载（一次性）",
              onclick: async (event) => {
                const ok = await fetchExportDownload(
                  `/api/v1/account/exports/${job.id}/download`,
                  event.currentTarget,
                );
                if (ok) await renderDataExport();
              },
            })
          : el("span", { className: "muted", text: job.error || "—" }),
      ),
    ),
  );

  els.view.replaceChildren(
    panel(
      "导出本人数据",
      "ZIP 只包含当前账号有权导出的数据，不包含密码、Token、设备 Key、模型 Key、插件秘密或其他用户内容。",
      el("div", { className: "credential-status" },
        el("div", {},
          el("strong", { text: "可携带的个人数据" }),
          el("p", { className: "muted", text: "个人资料、本人任务、本人会话消息、设备元数据、DSH_HOME 和 workspace 文件。" }),
        ),
        el("div", { className: "actions" }, directButton, jobButton),
      ),
      el("p", { className: "muted" },
        "“立即导出”在请求期间生成并直接流式下载；“后台导出任务”把加密的导出包写入服务器私有临时目录，生成后提供一次性下载链接，过期自动清理。共享会话中只导出本人撰写的消息，避免包含其他用户内容。",
      ),
      el("h4", { text: "后台导出任务" }),
      table(["任务", "状态", "大小", "创建时间", "过期时间", "操作"], jobRows),
    ),
  );
  if (jobs.some((job) => ["pending", "running"].includes(job.status))) {
    state.exportTimer = setTimeout(() => {
      state.exportTimer = null;
      if (state.view === "data-export") renderDataExport();
    }, 2000);
  }
}

async function renderLifecycle() {
  const info = await api("/api/v1/lifecycle/me");
  const accountLabel = {
    active: "正常",
    frozen: "已冻结",
    frozen_rejected: "已拒绝接管，长期冻结",
  }[info.account_state] || info.account_state;
  const accountTone = info.account_state === "active" ? "success" : "warning";
  const download = el("button", {
    className: "primary",
    type: "button",
    text: "下载我的数据 ZIP",
    onclick: () => fetchExportDownload("/api/v1/account/export", download),
  });
  const parts = [
    panel(
      "账号与数据状态",
      "冻结期间仍可登录、查看通知、导出本人数据和响应接管申请；其他业务功能暂停。",
      el("div", { className: "credential-status" },
        el("div", {},
          el("strong", { text: `系统状态：${info.state}` }),
          el("p", { className: "muted", text: `账号状态：${accountLabel}` }),
        ),
        el("div", { className: "actions" }, badge(accountLabel, accountTone), download),
      ),
    ),
  ];
  if (info.notice) {
    const notice = info.notice;
    const ack = el("button", {
      className: "secondary",
      type: "button",
      text: "我已知悉",
      disabled: Boolean(notice.acknowledged_at),
      onclick: async () => {
        try {
          await api(`/api/v1/lifecycle/notices/${notice.id}/ack`, { method: "POST" });
          toast("已确认通知", "success");
          await renderLifecycle();
        } catch (error) {
          if (error?.status === 401) await handleError(error);
          else toast(error.message, "error");
        }
      },
    });
    parts.push(
      panel(
        "数据清理通知",
        "管理员注销且选择不保留用户数据。只有通知送达后才开始 72 小时倒计时。",
        el("p", { className: "notice" }, notice.reason),
        el("p", { className: "muted", text: `通知状态：${notice.status}` }),
        el("p", { className: "muted", text: `最晚删除时间：${formatDate(notice.purge_eligible_at)}` }),
        el("div", { className: "actions" }, ack, download),
      ),
    );
  }
  if (info.takeover) {
    const request = info.takeover;
    parts.push(
      panel(
        "新管理员接管申请",
        "接受后账号恢复，但新管理员仍不能读取你的具体内容；拒绝后长期冻结，仅本人可导出或注销。",
        el("p", { className: "muted", text: `申请时间：${formatDate(request.created_at)}` }),
        el("div", { className: "actions" },
          el("button", {
            className: "primary",
            type: "button",
            text: "接受接管",
            onclick: async () => {
              try {
                await api(`/api/v1/lifecycle/takeover/${request.id}/accept`, { method: "POST" });
                toast("已接受接管", "success");
                await renderLifecycle();
              } catch (error) {
                if (error?.status === 401) await handleError(error);
                else toast(error.message, "error");
              }
            },
          }),
          el("button", {
            className: "danger",
            type: "button",
            text: "拒绝接管",
            onclick: async () => {
              if (!confirm("拒绝后将长期冻结，只允许本人导出或注销，继续？")) return;
              try {
                await api(`/api/v1/lifecycle/takeover/${request.id}/reject`, { method: "POST" });
                toast("已拒绝接管", "success");
                await renderLifecycle();
              } catch (error) {
                if (error?.status === 401) await handleError(error);
                else toast(error.message, "error");
              }
            },
          }),
        ),
      ),
    );
  }
  if (info.account_state === "active" && !info.notice && !info.takeover) {
    parts.push(panel("当前正常", "没有待处理的数据清理通知或接管申请。", el("p", { className: "muted", text: "你可以继续使用 DSH 工作区。" })));
  }
  if (state.me?.role === "member" && ["active", "frozen"].includes(info.account_state)) {
    parts.push(
      panel(
        "主动注销账号",
        "注销会立即冻结账号并撤销现有会话；72 小时宽限期后清理你的数据与工作区（含你共享的会话，不会转交他人）。",
        el("div", { className: "actions" },
          el("button", {
            className: "danger",
            type: "button",
            text: "注销我的账号",
            onclick: async () => {
              if (!confirm("注销后账号立即冻结，72 小时后清理你的数据（含共享会话）。继续？")) return;
              const password = prompt("请输入当前密码以确认注销");
              if (!password) return;
              const phrase = prompt("请输入确认短语：DELETE MY ACCOUNT");
              if (phrase === null) return;
              try {
                const result = await api("/api/v1/lifecycle/self-delete", {
                  method: "POST",
                  body: JSON.stringify({ password, confirmation: phrase }),
                });
                toast(`注销已提交，最晚清理时间：${formatDate(result.purge_eligible_at)}`, "success");
                clearSession();
                showLogin("账号已冻结，宽限期后清理数据。");
              } catch (error) {
                if (error?.status === 401) await handleError(error);
                else toast(error.message, "error");
              }
            },
          }),
        ),
      ),
    );
  }
  els.view.replaceChildren(...parts);
}

function formatDurationMs(ms) {
  if (!Number.isFinite(ms) || ms < 0) return "—";
  const seconds = Math.floor(ms / 1000);
  if (seconds < 60) return `${seconds} 秒`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} 分 ${seconds % 60} 秒`;
  const hours = Math.floor(minutes / 60);
  return `${hours} 小时 ${minutes % 60} 分`;
}

function taskDuration(task) {
  const created = new Date(task.created_at).getTime();
  if (["queued", "running"].includes(task.status)) {
    return `进行中 ${formatDurationMs(Date.now() - created)}`;
  }
  if (task.completed_at) {
    return formatDurationMs(new Date(task.completed_at).getTime() - created);
  }
  return "—";
}

function rolePolicySummary(role) {
  const policy = role.policy || {};
  const files = policy.files === "write" ? "读写 workspace" : policy.files === "read" ? "只读 workspace" : "不可访问";
  return `文件：${files} · 终端：${policy.terminal ? "允许" : "不允许"} · subagent：${policy.allow_subagent ? "允许" : "不允许"} · 头像：${role.has_avatar ? "有" : "无"}`;
}

async function runRoleAction(action) {
  try {
    await action();
  } catch (error) {
    if (error?.status === 401) await handleError(error);
    else toast(error.message || "操作失败", "error");
  }
}

async function rerenderRolesView() {
  if (state.view !== "roles") return;
  if (state.roleId) await renderRoleDetail();
  else await renderRoles();
}

function blobToDataUrl(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error("读取图片失败"));
    reader.readAsDataURL(blob);
  });
}

function roleFact(label, value, options = {}) {
  return el(
    "div",
    { className: `role-fact${options.wide ? " wide" : ""}` },
    el("span", { className: "role-fact-label", text: label }),
    el("div", { className: "role-fact-value" }, value),
  );
}

function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const anchor = el("a", { href: url, download: filename });
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

async function exportRoleCard(role) {
  const card = await api(`/api/v1/roles/${role.id}/export`);
  downloadBlob(new Blob([JSON.stringify(card, null, 2)], { type: "application/json" }), `${role.name}.json`);
}

async function exportRolePng(role) {
  const response = await fetch(`/api/v1/roles/${role.id}/export-png`, {
    headers: state.session?.access_token ? { Authorization: `Bearer ${state.session.access_token}` } : {},
  });
  if (!response.ok) throw new Error(`PNG 导出失败（${response.status}）`);
  downloadBlob(await response.blob(), `role-${role.id}.png`);
}

const AVATAR_FRAME_RATIO = 0.44;
const AVATAR_ZOOM_MIN = 1;
const AVATAR_ZOOM_MAX = 3;
const AVATAR_ZOOM_DEFAULT = 1.25;

function avatarGeometry(image, view) {
  const w = image.naturalWidth;
  const h = image.naturalHeight;
  const zoom = view.zoom || AVATAR_ZOOM_DEFAULT;
  // The circular crop frame stays fixed at the stage center. Zoom scales the
  // original image: at zoom=1 its shorter side equals the frame diameter.
  const base = (AVATAR_FRAME_RATIO * 2 * zoom) / Math.min(w, h);
  const halfW = (w * base) / 2;
  const halfH = (h * base) / 2;
  const rad = ((view.angle || 0) * Math.PI) / 180;
  const cos = Math.cos(rad);
  const sin = Math.sin(rad);
  const dx0 = view.dx || 0;
  const dy0 = view.dy || 0;
  // Keep the circle (stage center) inside the rotated image by clamping the
  // image offset in image-local coordinates.
  let ux = -dx0 * cos - dy0 * sin;
  let uy = dx0 * sin - dy0 * cos;
  const maxX = Math.max(0, halfW - AVATAR_FRAME_RATIO);
  const maxY = Math.max(0, halfH - AVATAR_FRAME_RATIO);
  ux = Math.min(maxX, Math.max(-maxX, ux));
  uy = Math.min(maxY, Math.max(-maxY, uy));
  return {
    base,
    halfW,
    halfH,
    radius: AVATAR_FRAME_RATIO,
    dx: -ux * cos + uy * sin,
    dy: -ux * sin - uy * cos,
  };
}

function drawAvatarPreview(canvas, image, view) {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const size = canvas.width;
  ctx.clearRect(0, 0, size, size);
  if (!image || !image.naturalWidth) return;
  const geo = avatarGeometry(image, view);
  const radius = geo.radius * size;
  // Draw the whole original image (scaled/rotated/moved) first.
  ctx.save();
  ctx.translate(size / 2 + geo.dx * size, size / 2 + geo.dy * size);
  ctx.rotate(((view.angle || 0) * Math.PI) / 180);
  const drawW = image.naturalWidth * geo.base * size;
  const drawH = image.naturalHeight * geo.base * size;
  ctx.drawImage(image, -drawW / 2, -drawH / 2, drawW, drawH);
  ctx.restore();
  // Cover everything outside the fixed circular crop frame.
  ctx.save();
  ctx.beginPath();
  ctx.rect(0, 0, size, size);
  ctx.arc(size / 2, size / 2, radius, 0, Math.PI * 2, true);
  ctx.fillStyle = "#eef3fa";
  ctx.fill("evenodd");
  ctx.restore();
  // Fixed crop frame ring.
  ctx.save();
  ctx.lineWidth = Math.max(2, size * 0.009);
  ctx.strokeStyle = "rgba(9, 19, 36, 0.5)";
  ctx.beginPath();
  ctx.arc(size / 2, size / 2, radius + ctx.lineWidth * 0.5, 0, Math.PI * 2);
  ctx.stroke();
  ctx.strokeStyle = "#ffffff";
  ctx.beginPath();
  ctx.arc(size / 2, size / 2, radius, 0, Math.PI * 2);
  ctx.stroke();
  ctx.restore();
}

function renderAvatarPng(image, view) {
  return new Promise((resolve, reject) => {
    const canvas = document.createElement("canvas");
    canvas.width = 256;
    canvas.height = 256;
    const ctx = canvas.getContext("2d");
    if (!ctx) {
      reject(new Error("无法生成头像图片"));
      return;
    }
    const size = canvas.width;
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, size, size);
    const geo = avatarGeometry(image, view);
    // The fixed frame radius maps to half the output canvas.
    const unit = (size / 2) / geo.radius;
    ctx.save();
    ctx.beginPath();
    ctx.arc(size / 2, size / 2, size / 2, 0, Math.PI * 2);
    ctx.clip();
    ctx.translate(size / 2 + geo.dx * unit, size / 2 + geo.dy * unit);
    ctx.rotate(((view.angle || 0) * Math.PI) / 180);
    const drawW = image.naturalWidth * geo.base * unit;
    const drawH = image.naturalHeight * geo.base * unit;
    ctx.drawImage(image, -drawW / 2, -drawH / 2, drawW, drawH);
    ctx.restore();
    canvas.toBlob((blob) => {
      if (blob) resolve(blob);
      else reject(new Error("无法生成头像图片"));
    }, "image/png");
  });
}

async function uploadRoleAvatarBlob(role, blob) {
  const response = await fetch(`/api/v1/roles/${role.id}/avatar`, {
    method: "POST",
    headers: {
      "Content-Type": "image/png",
      ...(state.session?.access_token ? { Authorization: `Bearer ${state.session.access_token}` } : {}),
    },
    body: await blob.arrayBuffer(),
  });
  if (!response.ok) {
    let message = `头像上传失败（${response.status}）`;
    try {
      const body = await response.json();
      if (typeof body.detail === "string") message = body.detail;
    } catch {
      /* ignore non-JSON error body */
    }
    throw new Error(message);
  }
  toast("头像已更新", "success");
}

function normalizeAvatarAngle(value) {
  let angle = ((Number(value) % 360) + 540) % 360 - 180;
  if (angle === -180) angle = 180;
  return angle || 0;
}

function openAvatarDialog(role, avatarSrc) {
  const previousFocus = document.activeElement;
  const overlay = el("div", { className: "move-overlay" });
  const dialog = el("div", {
    className: "move-dialog avatar-dialog",
    role: "dialog",
    "aria-modal": "true",
    "aria-labelledby": "avatar-dialog-title",
    tabindex: "-1",
  });

  const DEFAULT_VIEW = { angle: 0, zoom: AVATAR_ZOOM_DEFAULT, dx: 0, dy: 0 };
  let sourceImage = null;
  let pickedPhoto = false;
  let view = { ...DEFAULT_VIEW };
  let saving = false;

  const STAGE_SIZE = 480;
  const previewCanvas = el("canvas", {
    className: "avatar-preview-canvas",
    width: String(STAGE_SIZE),
    height: String(STAGE_SIZE),
    "aria-label": "头像裁剪预览",
  });
  const emptyHint = el("span", { className: "avatar-stage-empty", text: "尚未选择照片" });
  const stage = el("div", { className: "avatar-stage" }, previewCanvas, emptyHint);

  const fileInput = el("input", { type: "file", accept: "image/png,image/jpeg,image/webp" });
  const { button: chooseButton, nameEl: fileNameEl } = fileAddButton(fileInput, "选择照片", {
    placeholder: "PNG / JPG / WebP，≤ 4 MB",
  });

  const angleInput = el("input", {
    type: "range",
    className: "avatar-angle-range",
    min: "-180",
    max: "180",
    step: "1",
    value: "0",
    "aria-label": "旋转角度",
  });
  const angleValue = el("output", { className: "avatar-angle-value", text: "0°" });
  const zoomInput = el("input", {
    type: "range",
    className: "avatar-zoom-range",
    min: String(Math.round(AVATAR_ZOOM_MIN * 100)),
    max: String(Math.round(AVATAR_ZOOM_MAX * 100)),
    step: "5",
    value: String(Math.round(AVATAR_ZOOM_DEFAULT * 100)),
    "aria-label": "图片大小",
  });
  const zoomValue = el("output", { className: "avatar-zoom-value", text: `${Math.round(AVATAR_ZOOM_DEFAULT * 100)}%` });
  const rotateLeft = el("button", {
    className: "secondary small",
    type: "button",
    text: "↺ 旋转 90°",
    title: "向左旋转 90°",
    onclick: () => setView({ angle: view.angle - 90 }),
  });
  const rotateRight = el("button", {
    className: "secondary small",
    type: "button",
    text: "↻ 旋转 90°",
    title: "向右旋转 90°",
    onclick: () => setView({ angle: view.angle + 90 }),
  });
  const resetAngle = el("button", {
    className: "ghost small",
    type: "button",
    text: "重置调整",
    title: "重置角度、图片大小与位置",
    onclick: () => setView({ ...DEFAULT_VIEW }),
  });
  const cancelButton = el("button", {
    className: "ghost small",
    type: "button",
    text: "取消",
    onclick: () => {
      if (!saving) close();
    },
  });
  const saveButton = el("button", {
    className: "primary small",
    type: "button",
    text: "保存头像",
    disabled: true,
    onclick: () => saveAvatar(),
  });
  const removeButton = role.has_avatar
    ? el("button", {
        className: "ghost small role-avatar-remove",
        type: "button",
        text: "移除头像",
        onclick: () => removeAvatar(),
      })
    : null;

  function isDefaultView() {
    return (
      view.angle === 0 &&
      Math.abs(view.zoom - AVATAR_ZOOM_DEFAULT) < 1e-6 &&
      Math.abs(view.dx) < 1e-6 &&
      Math.abs(view.dy) < 1e-6
    );
  }

  function syncReadouts() {
    angleInput.value = String(view.angle);
    angleValue.textContent = `${view.angle}°`;
    zoomInput.value = String(Math.round(view.zoom * 100));
    zoomValue.textContent = `${Math.round(view.zoom * 100)}%`;
    stage.dataset.angle = String(view.angle);
    stage.dataset.zoom = view.zoom.toFixed(3);
    stage.dataset.dx = view.dx.toFixed(3);
    stage.dataset.dy = view.dy.toFixed(3);
  }

  function drawPreview() {
    if (sourceImage) {
      const geo = avatarGeometry(sourceImage, view);
      view = { ...view, dx: geo.dx, dy: geo.dy };
    }
    drawAvatarPreview(previewCanvas, sourceImage, view);
    syncReadouts();
    const hasImage = Boolean(sourceImage);
    stage.classList.toggle("has-image", hasImage);
    saveButton.disabled = saving || !hasImage;
    angleInput.disabled = !hasImage;
    zoomInput.disabled = !hasImage;
    rotateLeft.disabled = !hasImage;
    rotateRight.disabled = !hasImage;
    resetAngle.disabled = !hasImage || isDefaultView();
  }

  function setView(next) {
    view = {
      angle: normalizeAvatarAngle(next.angle ?? view.angle),
      zoom: Math.min(
        AVATAR_ZOOM_MAX,
        Math.max(AVATAR_ZOOM_MIN, Number(next.zoom ?? view.zoom) || AVATAR_ZOOM_DEFAULT),
      ),
      dx: Number(next.dx ?? view.dx) || 0,
      dy: Number(next.dy ?? view.dy) || 0,
    };
    drawPreview();
  }

  function loadImage(src) {
    return new Promise((resolve, reject) => {
      const image = new Image();
      image.onload = () => resolve(image);
      image.onerror = () => reject(new Error("无法读取头像图片"));
      image.src = src;
    });
  }

  fileInput.addEventListener("change", async () => {
    const file = fileInput.files?.[0];
    if (!file) return;
    if (!/^image\/(png|jpeg|webp)$/i.test(file.type)) {
      toast("仅支持 PNG / JPG / WebP 图片", "error");
      fileInput.value = "";
      return;
    }
    if (file.size > 8 * 1024 * 1024) {
      toast("照片不能超过 8 MB", "error");
      fileInput.value = "";
      return;
    }
    try {
      // CSP img-src only allows 'self' and data:, so decode via a data URL.
      const image = await loadImage(await blobToDataUrl(file));
      sourceImage = image;
      pickedPhoto = true;
      setView({ ...DEFAULT_VIEW });
    } catch (error) {
      toast(error.message || "无法读取照片", "error");
    }
  });

  angleInput.addEventListener("input", () => setView({ angle: Number(angleInput.value) }));
  zoomInput.addEventListener("input", () => setView({ zoom: Number(zoomInput.value) / 100 }));

  let dragStart = null;
  stage.addEventListener("pointerdown", (event) => {
    if (!sourceImage || (event.pointerType === "mouse" && event.button !== 0)) return;
    dragStart = { x: event.clientX, y: event.clientY, dx: view.dx, dy: view.dy };
    try {
      stage.setPointerCapture(event.pointerId);
    } catch {
      /* ignore */
    }
    stage.classList.add("dragging");
    event.preventDefault();
  });
  stage.addEventListener("pointermove", (event) => {
    if (!dragStart) return;
    const width = stage.clientWidth || 1;
    setView({
      dx: dragStart.dx + (event.clientX - dragStart.x) / width,
      dy: dragStart.dy + (event.clientY - dragStart.y) / width,
    });
  });
  const endDrag = (event) => {
    if (!dragStart) return;
    dragStart = null;
    stage.classList.remove("dragging");
    try {
      stage.releasePointerCapture(event.pointerId);
    } catch {
      /* ignore */
    }
  };
  stage.addEventListener("pointerup", endDrag);
  stage.addEventListener("pointercancel", endDrag);
  stage.addEventListener(
    "wheel",
    (event) => {
      if (!sourceImage) return;
      event.preventDefault();
      setView({ zoom: view.zoom - event.deltaY * 0.0015 });
    },
    { passive: false },
  );

  async function saveAvatar() {
    if (!sourceImage || saving) return;
    if (!pickedPhoto && avatarSrc && isDefaultView()) {
      // Nothing changed on the stored avatar: close without re-encoding it.
      close();
      return;
    }
    saving = true;
    saveButton.disabled = true;
    saveButton.textContent = "保存中…";
    cancelButton.disabled = true;
    if (removeButton) removeButton.disabled = true;
    try {
      const blob = await renderAvatarPng(sourceImage, view);
      await uploadRoleAvatarBlob(role, blob);
      saving = false;
      close();
      await rerenderRolesView();
    } catch (error) {
      saving = false;
      saveButton.disabled = false;
      saveButton.textContent = "保存头像";
      cancelButton.disabled = false;
      if (removeButton) removeButton.disabled = false;
      if (error?.status === 401) await handleError(error);
      else toast(error.message || "头像保存失败", "error");
    }
  }

  async function removeAvatar() {
    if (saving) return;
    saving = true;
    if (removeButton) removeButton.disabled = true;
    cancelButton.disabled = true;
    saveButton.disabled = true;
    try {
      await api(`/api/v1/roles/${role.id}/avatar`, { method: "DELETE" });
      toast("头像已移除", "success");
      saving = false;
      close();
      await rerenderRolesView();
    } catch (error) {
      saving = false;
      if (removeButton) removeButton.disabled = false;
      cancelButton.disabled = false;
      saveButton.disabled = !sourceImage;
      if (error?.status === 401) await handleError(error);
      else toast(error.message || "头像移除失败", "error");
    }
  }

  dialog.append(
    el(
      "div",
      { className: "move-head" },
      el("h3", { id: "avatar-dialog-title", className: "move-title", text: "修改头像" }),
      el("p", {
        className: "move-summary",
        text: "裁剪框保持固定，拖动图片或调整图片大小与角度来选取头像区域，圆框内即最终头像。",
      }),
    ),
    el(
      "div",
      { className: "avatar-editor" },
      stage,
      el(
        "div",
        { className: "avatar-controls" },
        el("div", { className: "avatar-upload-row" }, chooseButton, fileNameEl, fileInput),
        el(
          "div",
          { className: "avatar-angle" },
          el("div", { className: "avatar-angle-head" }, el("span", { className: "avatar-control-label", text: "旋转角度" }), angleValue),
          angleInput,
        ),
        el(
          "div",
          { className: "avatar-angle" },
          el("div", { className: "avatar-angle-head" }, el("span", { className: "avatar-control-label", text: "图片大小" }), zoomValue),
          zoomInput,
        ),
        el("div", { className: "avatar-angle-actions" }, rotateLeft, rotateRight, resetAngle),
        el("p", { className: "avatar-tip", text: "直接拖动预览中的图片改变裁剪位置，滚轮或滑块改变图片大小；圆框外已遮住，保存后输出圆形 256×256 PNG。" }),
      ),
    ),
    el(
      "div",
      { className: "avatar-dialog-footer" },
      removeButton,
      el("span", { className: "avatar-footer-spacer" }),
      cancelButton,
      saveButton,
    ),
  );
  overlay.append(dialog);

  const onKeyDown = (event) => {
    if (event.key !== "Escape") return;
    event.preventDefault();
    if (!saving) close();
  };
  overlay.addEventListener("mousedown", (event) => {
    if (event.target === overlay && !saving) close();
  });
  document.addEventListener("keydown", onKeyDown, true);

  function close() {
    document.removeEventListener("keydown", onKeyDown, true);
    overlay.remove();
    if (previousFocus && typeof previousFocus.focus === "function") {
      try {
        previousFocus.focus();
      } catch {
        /* ignore */
      }
    }
  }

  drawPreview();
  if (avatarSrc) {
    loadImage(avatarSrc)
      .then((image) => {
        sourceImage = image;
        pickedPhoto = false;
        setView({ ...DEFAULT_VIEW });
      })
      .catch(() => {
        /* keep the empty stage when the stored avatar cannot be decoded */
      });
  }

  document.body.append(overlay);
  requestAnimationFrame(() => {
    try {
      chooseButton.focus();
    } catch {
      /* ignore */
    }
  });
}

async function setRoleActive(role, nextActive) {
  if (nextActive) {
    const preview = await api(`/api/v1/roles/${role.id}/activation-preview`);
    const warning = (preview.warnings || []).join("\n");
    if (!confirm(`激活角色“${role.name}”？\n\n${warning}`)) return;
    await api(`/api/v1/roles/${role.id}/activate`, {
      method: "POST",
      body: JSON.stringify({ confirm: true, policy_hash: preview.policy_hash }),
    });
    toast("角色已激活", "success");
  } else {
    if (!confirm(`暂停角色“${role.name}”？\n\n暂停后该角色的终端令牌与服务访问立即失效。`)) return;
    await api(`/api/v1/roles/${role.id}/deactivate`, { method: "POST" });
    toast("角色已暂停", "success");
  }
  await rerenderRolesView();
}

async function deleteRole(role) {
  if (!confirm(`删除角色“${role.name}”？`)) return;
  await api(`/api/v1/roles/${role.id}`, { method: "DELETE" });
  toast("角色已删除", "success");
  if (state.roleId === role.id) {
    state.roleId = null;
    state.roleUsage = null;
    state.roleToken = null;
    state.roleTokenExpiry = null;
    await navigate("roles", { replace: true });
  } else {
    await rerenderRolesView();
  }
}

function roleUsagePanel(usage) {
  const tasks = usage.tasks || {};
  const statusEntries = Object.entries(tasks.by_status || {});
  const taskRows = (usage.recent_tasks || []).map((task) =>
    el("tr", {},
      el("td", {}, el("code", { text: shortId(task.id) })),
      el("td", { text: task.kind }),
      el("td", {}, badge(task.status, statusTone(task.status))),
      el("td", { text: formatDate(task.created_at) }),
      el("td", { text: taskDuration(task) }),
      el("td", { text: task.error || (task.has_result ? "有结果" : "—") }),
    ),
  );
  const auditRows = (usage.audit || []).map((event) =>
    el("tr", {},
      el("td", { text: event.action }),
      el("td", { text: event.actor_type }),
      el("td", { text: formatDate(event.created_at) }),
      el("td", { text: JSON.stringify(event.metadata || {}) }),
    ),
  );
  return panel(
    "角色用量",
    "任务统计、最近任务与审计事件（最近 20 条）；不展示任务正文。",
    el("div", { className: "actions" },
      el("button", { className: "secondary small", type: "button", text: "刷新用量", onclick: () => runRoleAction(renderRoleDetail) }),
    ),
    el("div", { className: "metric-grid" },
      metric("任务总数", tasks.total ?? 0),
      metric("近 24 小时", tasks.last_24h ?? 0),
      metric("近 7 天", tasks.last_7d ?? 0),
      metric("近 1 小时", tasks.last_hour ?? 0, usage.hourly_limit ? `限额 ${usage.hourly_limit}/小时` : "策略需更新"),
    ),
    statusEntries.length
      ? el("p", {}, ...statusEntries.flatMap(([status, count]) => [badge(`${status} ${count}`, statusTone(status)), " "]))
      : el("p", { className: "muted", text: "还没有任务统计。" }),
    table(["任务", "类型", "状态", "创建时间", "耗时", "结果/错误"], taskRows),
    el("h4", { text: "审计事件" }),
    table(["动作", "来源", "时间", "元数据"], auditRows),
  );
}

async function renderRoles() {
  const tab = groupTab("roles") === "import" ? "import" : "mine";
  els.viewTitle.textContent = tab === "mine" ? "我的角色" : "导入角色";
  els.viewKicker.textContent = tab === "mine" ? "MY ROLES" : "IMPORT ROLES";
  if (tab === "import") {
    els.view.replaceChildren(roleImportPanel());
    return;
  }
  const roles = await api("/api/v1/roles");
  const newRoleButton = el("button", {
    className: "primary small",
    type: "button",
    text: "+ 新建角色",
    onclick: () => openRoleCreateDialog(),
  });
  const rows = roles.map((role) =>
    el(
      "tr",
      { className: "project-row" },
      el(
        "td",
        { className: "project-name-cell" },
        el("button", {
          className: "project-name-link",
          type: "button",
          text: role.name,
          title: "打开角色详情",
          onclick: () => openRole(role.id),
        }),
      ),
      el(
        "td",
        { className: "project-desc role-desc" },
        el("span", { text: role.description || "暂无角色说明" }),
        el("small", { text: rolePolicySummary(role) }),
      ),
      el(
        "td",
        {},
        el("button", {
          className: `badge ${role.active ? "success" : "neutral"} role-status-toggle`,
          type: "button",
          text: role.active ? "活动" : "未激活",
          title: role.active ? "点击暂停该角色（停用后终端令牌立即失效）" : "点击激活该角色",
          "aria-pressed": String(Boolean(role.active)),
          onclick: () => runRoleAction(() => setRoleActive(role, !role.active)),
        }),
      ),
      el("td", { className: "project-action" }, iconButton("设置", PROJECT_SETTINGS_SVG, "", () => openRole(role.id))),
    ),
  );
  const list = el(
    "div",
    { className: "table-wrap" },
    el(
      "table",
      { className: "role-table" },
      el(
        "thead",
        {},
        el(
          "tr",
          {},
          el("th", { text: "角色名称" }),
          el("th", { text: "角色说明" }),
          el("th", { className: "role-status-head", text: "状态" }),
          el("th", { className: "project-action-head", text: "设置" }),
        ),
      ),
      el(
        "tbody",
        {},
        ...(rows.length
          ? rows
          : [
              el("tr", {}, el("td", {
                colspan: "4",
                className: "empty",
                text: "还没有角色，点击「+ 新建角色」创建，或在侧边栏「导入角色」中导入角色卡。",
              })),
            ]),
      ),
    ),
  );
  const head = el(
    "div",
    { className: "panel-head" },
    el(
      "div",
      { className: "panel-copy" },
      el("h2", { text: "角色列表" }),
      el("p", {
        text: roles.length
          ? `共 ${roles.length} 个角色；点击列表中的状态可激活或暂停（「活动」点击后变为「未激活」），点击角色名称或设置按钮进入角色详情页管理终端令牌、用量、导出与头像。`
          : "创建角色后，点击列表中的状态即可激活或暂停；角色详情页用于管理终端令牌、用量、导出与头像。",
      }),
    ),
    el("div", { className: "panel-head-actions" }, newRoleButton),
  );
  els.view.replaceChildren(el("section", { className: "panel" }, head, list));
}

function roleImportPanel() {
  const importInput = el("input", { type: "file", accept: "application/json,.json" });
  importInput.addEventListener("change", async () => {
    const file = importInput.files?.[0];
    if (!file) return;
    try {
      const card = JSON.parse(await file.text());
      await api("/api/v1/roles/import", { method: "POST", body: JSON.stringify(card) });
      toast("角色卡已导入", "success");
      setGroupTab("roles", "mine");
      await navigate("roles", { replace: true });
    } catch (error) {
      if (error?.status === 401) await handleError(error);
      else toast(error.message || "角色卡 JSON 无效", "error");
    }
  });
  const pngInput = el("input", { type: "file", accept: "image/png,.png" });
  pngInput.addEventListener("change", async () => {
    const file = pngInput.files?.[0];
    if (!file) return;
    try {
      const send = async () => fetch("/api/v1/roles/import-png", {
        method: "POST",
        headers: {
          "Content-Type": "image/png",
          ...(state.session?.access_token ? { Authorization: `Bearer ${state.session.access_token}` } : {}),
        },
        body: await file.arrayBuffer(),
      });
      let response = await send();
      if (response.status === 401 && state.session?.refresh_token) {
        await refreshSession();
        response = await send();
      }
      if (!response.ok) {
        let message = `PNG 导入失败（${response.status}）`;
        try {
          const body = await response.json();
          if (typeof body.detail === "string") message = body.detail;
        } catch {
          /* ignore non-JSON error body */
        }
        throw new Error(message);
      }
      toast("PNG 角色卡已导入", "success");
      setGroupTab("roles", "mine");
      await navigate("roles", { replace: true });
    } catch (error) {
      if (error?.status === 401) await handleError(error);
      else toast(error.message || "PNG 角色卡无效", "error");
    }
  });
  const importPicker = fileAddButton(importInput, "选择角色卡 JSON", { placeholder: "未选择文件" });
  const pngPicker = fileAddButton(pngInput, "选择角色卡 PNG", { placeholder: "未选择文件" });
  const form = el(
    "div",
    { className: "form-grid" },
    el("div", { className: "field wide" },
      el("span", { className: "field-label", text: "导入 Character Card V2 JSON" }),
      el("div", { className: "file-pick-row" }, importPicker.button, importPicker.nameEl, importInput),
    ),
    el("div", { className: "field wide" },
      el("span", { className: "field-label", text: "导入 PNG 内嵌角色卡" }),
      el("div", { className: "file-pick-row" }, pngPicker.button, pngPicker.nameEl, pngInput),
    ),
    el("p", { className: "muted wide", text: "支持 V2 JSON、V1 平铺卡和 PNG chara 卡；不执行卡内脚本。单卡上限 1 MiB，PNG 上限 8 MiB。" }),
  );
  return panel("导入角色卡", "使用 Character Card V2 JSON 或 PNG 内嵌角色卡创建角色；不执行卡内脚本。导入成功后自动回到「我的角色」列表。", form);
}

function openRoleCreateDialog() {
  const previousFocus = document.activeElement;
  const overlay = el("div", { className: "move-overlay" });
  const dialog = el("div", {
    className: "move-dialog project-dialog",
    role: "dialog",
    "aria-modal": "true",
    "aria-labelledby": "role-create-title",
    tabindex: "-1",
  });
  const nameInput = el("input", {
    name: "name",
    required: true,
    maxlength: "100",
    placeholder: "例如：代码助手",
    autocomplete: "off",
  });
  const descInput = el("input", {
    name: "description",
    maxlength: "500",
    placeholder: "一句话说明这个角色的用途（可选）",
  });
  const filesSelect = el("select", { name: "files" },
    el("option", { value: "none", text: "不可访问" }),
    el("option", { value: "read", text: "只读 workspace" }),
    el("option", { value: "write", text: "读写 workspace" }),
  );
  const terminalCheckbox = el("input", { type: "checkbox", name: "terminal" });
  terminalCheckbox.addEventListener("change", () => {
    filesSelect.disabled = terminalCheckbox.checked;
    if (terminalCheckbox.checked) filesSelect.value = "write";
  });
  const cancelBtn = el("button", {
    className: "ghost small",
    type: "button",
    text: "取消",
    onclick: () => close(),
  });
  const submitBtn = el("button", { className: "primary small", type: "submit", text: "创建角色" });
  const form = el(
    "form",
    { className: "project-form" },
    el("label", {}, "角色名称", nameInput),
    el("label", {}, "角色说明", descInput),
    el("label", {}, "文件权限", filesSelect),
    el("label", { className: "checkbox" }, terminalCheckbox, "允许终端任务（终端与读写 workspace 绑定）"),
    el("label", { className: "checkbox" }, el("input", { type: "checkbox", name: "subagent" }), "允许 DSH subagent"),
    el("div", { className: "project-dialog-footer" }, cancelBtn, submitBtn),
  );
  dialog.append(
    el(
      "div",
      { className: "move-head" },
      el("h3", { id: "role-create-title", className: "move-title", text: "新建角色" }),
      el("p", {
        className: "move-summary",
        text: "角色定义文件、终端与 subagent 权限；创建后可在角色列表中直接激活或暂停，并进入角色详情页配置头像与生成终端令牌。",
      }),
    ),
    form,
  );
  overlay.append(dialog);

  let busy = false;
  const onKeyDown = (event) => {
    if (event.key !== "Escape") return;
    event.preventDefault();
    if (!busy) close();
  };
  overlay.addEventListener("mousedown", (event) => {
    if (event.target === overlay && !busy) close();
  });
  document.addEventListener("keydown", onKeyDown, true);

  function close() {
    document.removeEventListener("keydown", onKeyDown, true);
    overlay.remove();
    if (previousFocus && typeof previousFocus.focus === "function") {
      try {
        previousFocus.focus();
      } catch {
        /* ignore */
      }
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy) return;
    const data = new FormData(form);
    const name = String(data.get("name") || "").trim();
    const terminal = data.get("terminal") === "on";
    if (!name) {
      toast("请填写角色名称", "error");
      nameInput.focus();
      return;
    }
    busy = true;
    cancelBtn.disabled = true;
    submitBtn.disabled = true;
    submitBtn.textContent = "创建中…";
    try {
      await api("/api/v1/roles", {
        method: "POST",
        body: JSON.stringify({
          name,
          description: String(data.get("description") || ""),
          card: {},
          policy: {
            // The files select is disabled while terminal is checked, so a
            // raw FormData read would omit it and fall back to "none".
            files: terminal ? "write" : String(data.get("files") || "none"),
            terminal,
            allow_subagent: data.get("subagent") === "on",
          },
        }),
      });
      toast("角色已创建", "success");
      close();
      await renderRoles();
    } catch (error) {
      busy = false;
      cancelBtn.disabled = false;
      submitBtn.disabled = false;
      submitBtn.textContent = "创建角色";
      if (error?.status === 401) await handleError(error);
      else toast(error.message || "创建失败", "error");
    }
  });

  document.body.append(overlay);
  requestAnimationFrame(() => nameInput.focus());
}

async function openRole(roleId, { replace = false } = {}) {
  state.roleId = roleId;
  state.view = "roles";
  state.projectId = null;
  state.projectDir = "";
  setGroupExpanded("roles", true);
  state.roleUsage = null;
  state.roleToken = null;
  state.roleTokenExpiry = null;
  buildNav();
  syncRouteHash({ replace });
  els.viewTitle.textContent = "角色详情";
  els.viewKicker.textContent = "ROLE DETAIL";
  clear(els.view);
  els.view.append(el("div", { className: "empty", text: "正在加载…" }));
  try {
    await renderRoleDetail();
  } catch (error) {
    await handleError(error);
  }
}

async function renderRoleDetail() {
  const roleId = state.roleId;
  if (!roleId) {
    await renderRoles();
    return;
  }
  let role;
  let devices;
  let usage;
  try {
    [role, devices, usage] = await Promise.all([
      api(`/api/v1/roles/${roleId}`),
      api("/api/v1/devices"),
      api(`/api/v1/roles/${roleId}/usage`),
    ]);
  } catch (error) {
    if (error?.status === 404) {
      state.roleId = null;
      state.roleUsage = null;
      await renderRoles();
      syncRouteHash({ replace: true });
      return;
    }
    throw error;
  }
  state.roleUsage = { roleId, data: usage };
  els.viewTitle.textContent = role.name;
  els.viewKicker.textContent = "ROLE DETAIL";

  const policy = role.policy || {};
  const filesLabel = policy.files === "write" ? "读写 workspace" : policy.files === "read" ? "只读 workspace" : "不可访问";

  // CSP only allows img-src 'self' data:, so the authenticated avatar response
  // is inlined as a data URL instead of a blob: object URL.
  let avatarSrc = null;
  if (role.has_avatar) {
    try {
      const response = await fetch(`/api/v1/roles/${role.id}/avatar`, {
        headers: state.session?.access_token ? { Authorization: `Bearer ${state.session.access_token}` } : {},
      });
      if (response.ok) avatarSrc = await blobToDataUrl(await response.blob());
    } catch {
      avatarSrc = null;
    }
  }
  const avatar = avatarSrc
    ? el("img", { className: "role-avatar", src: avatarSrc, alt: `${role.name} 头像` })
    : el("span", { className: "role-avatar role-avatar-placeholder", text: String(role.name || "?").slice(0, 1) });

  const avatarEditButton = el("button", {
    className: "role-avatar-edit",
    type: "button",
    text: "修改头像",
    title: "修改头像",
    onclick: () => openAvatarDialog(role, avatarSrc),
  });

  const overviewHead = el(
    "div",
    { className: "panel-head" },
    el(
      "div",
      { className: "panel-copy" },
      el("h2", { text: "角色信息" }),
      el("p", { text: "角色定义与权限一览；头像与导出在本页操作，激活或暂停请点击列表中的状态切换。" }),
    ),
    el(
      "div",
      { className: "panel-head-actions" },
      el("button", { className: "secondary small", type: "button", text: "返回角色列表", onclick: () => navigate("roles", { replace: true }) }),
      el("button", { className: "secondary small", type: "button", text: "刷新", onclick: () => runRoleAction(renderRoleDetail) }),
      el("button", { className: "danger small", type: "button", text: "删除角色", onclick: () => runRoleAction(() => deleteRole(role)) }),
    ),
  );

  const overview = el(
    "section",
    { className: "panel role-overview" },
    overviewHead,
    el(
      "div",
      { className: "role-profile" },
      el(
        "aside",
        { className: "role-avatar-col" },
        el("div", { className: "role-avatar-wrap" }, avatar, avatarEditButton),
      ),
      el(
        "div",
        { className: "role-facts" },
        roleFact("角色说明", el("span", { text: role.description || "无说明" }), { wide: true }),
        roleFact("状态", role.active ? badge("活动角色", "success") : badge("未激活", "neutral")),
        roleFact("文件权限", el("span", { text: filesLabel })),
        roleFact("终端任务", el("span", { text: policy.terminal ? "允许" : "不允许" })),
        roleFact("DSH subagent", el("span", { text: policy.allow_subagent ? "允许" : "不允许" })),
        roleFact("更新时间", el("span", { text: formatDate(role.updated_at) })),
        roleFact("创建时间", el("span", { text: formatDate(role.created_at) })),
        roleFact("角色 ID", el("code", { text: role.id }), { wide: true }),
      ),
    ),
    el(
      "div",
      { className: "actions role-export-bar" },
      el("span", { className: "role-export-label", text: "角色卡" }),
      el("button", { className: "secondary small", type: "button", text: "导出角色卡 JSON", onclick: () => runRoleAction(() => exportRoleCard(role)) }),
      el("button", { className: "secondary small", type: "button", text: "导出 PNG", onclick: () => runRoleAction(() => exportRolePng(role)) }),
    ),
  );

  const usableDevices = devices.filter((device) => (device.capabilities || []).includes("dsh.run"));
  let tokenPanel;
  if (!role.active) {
    tokenPanel = panel(
      "角色终端令牌",
      "角色未激活时无法生成终端令牌。",
      el("p", { className: "muted", text: "请先在「我的角色」列表中点击状态「未激活」将其激活，再回到这里绑定设备并生成 15 分钟有效的角色终端令牌。" }),
    );
  } else if (!policy.terminal) {
    tokenPanel = panel(
      "角色终端令牌",
      "该角色未开启终端权限，无法生成终端令牌。",
      el("p", { className: "muted", text: "角色策略为「终端：不允许」时不能派发 dsh.run 任务；需要生成角色终端令牌时，请新建一个勾选「允许终端任务」的角色。" }),
    );
  } else {
    const deviceSelect = el(
      "select",
      { name: "device_id", required: true, disabled: usableDevices.length === 0 },
      el("option", { value: "", text: usableDevices.length ? "选择设备" : "没有可用设备" }),
      ...usableDevices.map((device) => el("option", { value: device.id, text: device.name })),
    );
    const tokenForm = el(
      "form",
      { className: "form-grid role-token-form" },
      el("label", {}, "绑定设备", deviceSelect),
      el("button", {
        className: "primary small",
        type: "submit",
        text: "生成角色终端令牌",
        disabled: usableDevices.length === 0,
      }),
    );
    tokenForm.addEventListener("submit", (event) => {
      event.preventDefault();
      const deviceId = String(new FormData(tokenForm).get("device_id") || "");
      if (!deviceId) {
        toast("请选择要绑定的设备", "error");
        return;
      }
      runRoleAction(async () => {
        const issued = await api(`/api/v1/roles/${role.id}/terminal-token`, {
          method: "POST",
          body: JSON.stringify({ device_id: deviceId }),
        });
        state.roleToken = issued.access_token;
        state.roleTokenExpiry = new Date(Date.now() + issued.expires_in * 1000).toISOString();
        await rerenderRolesView();
      });
    });
    tokenPanel = panel(
      "角色终端令牌",
      "令牌 15 分钟有效，只绑定当前角色和选中设备；角色无法通过它创建角色或登记终端。",
      tokenForm,
      usableDevices.length === 0
        ? el("p", { className: "muted", text: "没有可用于绑定 dsh.run 任务的设备，请先在「设备」页登记终端。" })
        : null,
      state.roleToken
        ? el(
            "div",
            { className: "notice success" },
            el("strong", { text: "角色终端令牌（只显示一次）：" }),
            el("br"),
            el("code", { text: state.roleToken }),
            el("p", { className: "muted", text: `有效至：${formatDate(state.roleTokenExpiry)}` }),
            el(
              "div",
              { className: "actions" },
              el("button", { className: "secondary small", type: "button", text: "复制", onclick: () => copyText(state.roleToken) }),
              el("button", {
                className: "ghost small",
                type: "button",
                text: "关闭",
                onclick: () => {
                  state.roleToken = null;
                  state.roleTokenExpiry = null;
                  runRoleAction(rerenderRolesView);
                },
              }),
            ),
          )
        : null,
    );
  }

  els.view.replaceChildren(overview, tokenPanel, roleUsagePanel(usage));
}

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = String(reader.result || "");
      const comma = result.indexOf(",");
      resolve(comma >= 0 ? result.slice(comma + 1) : result);
    };
    reader.onerror = () => reject(new Error("读取文件失败"));
    reader.readAsDataURL(file);
  });
}

async function loadKnowledgeChunk(documentId, index, host, label) {
  try {
    const chunk = await api(`/api/v1/knowledge/documents/${documentId}/chunks/${index}`);
    clear(host);
    host.append(
      panel(
        "引用片段",
        `${label} · 分块 #${chunk.chunk_index}`,
        el("p", { className: "muted", text: `引用格式：[${label} #${chunk.chunk_index}]` }),
        el("pre", { className: "chunk-text", text: chunk.content }),
      ),
    );
  } catch (error) {
    if (error?.status === 401) await handleError(error);
    else toast(error.message, "error");
  }
}

async function renderKnowledge() {
  const tab = groupTab("knowledge");
  const heading = {
    docs: ["我的文档", "MY DOCUMENTS"],
    upload: ["上传文档", "UPLOAD DOCUMENTS"],
    qa: ["检索与问答", "SEARCH & ANSWER"],
  }[tab] || ["我的文档", "MY DOCUMENTS"];
  els.viewTitle.textContent = heading[0];
  els.viewKicker.textContent = heading[1];
  const [usage, documents] = await Promise.all([
    api("/api/v1/knowledge/usage"),
    api("/api/v1/knowledge/documents"),
  ]);
  const titleInput = el("input", {
    name: "title",
    required: true,
    maxlength: "200",
    placeholder: "选择文件后自动解析，也可手动修改",
  });
  const filenameInput = el("input", {
    name: "filename",
    maxlength: "255",
    placeholder: "选择文件自动填入；粘贴文本时留空默认用「标题.md」",
  });
  const fileInput = el("input", { type: "file", accept: ".txt,.text,.md,.markdown,.json,.csv,.log,.docx,.pdf" });
  const contentArea = el("textarea", {
    name: "content",
    rows: "8",
    placeholder: "粘贴纯文本内容，或选择 .txt/.md/.json/.csv/.log/.docx/.pdf 文件",
  });
  const filePicker = fileAddButton(fileInput, "选择文件", { placeholder: "未选择文件" });
  let pendingFile = null;
  let autoTitle = "";

  const titleFromFilename = (name) =>
    String(name || "")
      .replace(/\.[^.]+$/, "")
      .replace(/[_\-]+/g, " ")
      .replace(/\s+/g, " ")
      .trim()
      .slice(0, 200);

  const markdownTitle = (text) => {
    for (const raw of String(text || "").split(/\r?\n/).slice(0, 40)) {
      const match = raw.trim().match(/^#{1,3}\s+(.+?)\s*#*$/);
      if (match && match[1].trim().length >= 2) return match[1].trim().slice(0, 120);
    }
    return "";
  };

  async function applyPickedFile(file) {
    if (!file) return;
    if (!/\.(txt|text|md|markdown|json|csv|log|docx|pdf)$/i.test(file.name)) {
      toast("仅支持 .txt / .md / .json / .csv / .log / .docx / .pdf 文件", "error");
      return;
    }
    pendingFile = file;
    filenameInput.value = file.name;
    let derivedTitle = titleFromFilename(file.name);
    if (/\.(docx|pdf)$/i.test(file.name)) {
      contentArea.value = "";
      contentArea.disabled = true;
      contentArea.placeholder = "已选择二进制文件，提交时读取文件内容并提取文本层";
    } else {
      contentArea.disabled = false;
      try {
        contentArea.value = await file.text();
      } catch {
        contentArea.value = "";
      }
      if (/\.(md|markdown)$/i.test(file.name)) {
        derivedTitle = markdownTitle(contentArea.value) || derivedTitle;
      }
    }
    if (!titleInput.value.trim() || titleInput.value === autoTitle) titleInput.value = derivedTitle;
    autoTitle = derivedTitle;
    if (filePicker.nameEl) filePicker.nameEl.textContent = file.name;
  }

  fileInput.addEventListener("change", () => {
    applyPickedFile(fileInput.files?.[0]);
  });
  const uploadForm = el(
    "form",
    { className: "kb-upload-form" },
    el(
      "div",
      { className: "kb-upload-grid" },
      el("label", {}, "标题", titleInput),
      el("label", {}, "文件名（决定解析方式）", filenameInput),
    ),
    el(
      "div",
      { className: "field" },
      el("span", { className: "field-label", text: "选择文件（仅纯文本 / DOCX / PDF 文本层）" }),
      el("div", { className: "file-pick-row" }, filePicker.button, filePicker.nameEl, fileInput),
    ),
    el("label", {}, "正文", contentArea),
    el(
      "div",
      { className: "kb-upload-actions" },
      el("span", {
        className: "kb-upload-hint",
        text: "选择或拖入文件后会自动解析标题（Markdown 取首个 # 标题，其余取文件名）、文件名并填入正文；DOCX / PDF 提交时提取文本层。直接粘贴文本时，文件名留空默认使用「标题.md」。",
      }),
      el("button", { className: "primary", type: "submit", text: "上传并切块" }),
    ),
  );
  const isFileDrag = (event) => Array.from(event.dataTransfer?.types || []).includes("Files");
  uploadForm.addEventListener("dragover", (event) => {
    if (!isFileDrag(event)) return;
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = "copy";
    uploadForm.classList.add("dragover");
  });
  uploadForm.addEventListener("dragleave", (event) => {
    if (!uploadForm.contains(event.relatedTarget)) uploadForm.classList.remove("dragover");
  });
  uploadForm.addEventListener("drop", (event) => {
    if (!isFileDrag(event)) return;
    event.preventDefault();
    uploadForm.classList.remove("dragover");
    const file = event.dataTransfer?.files?.[0];
    if (file) applyPickedFile(file);
  });
  uploadForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      const binary = pendingFile && /\.(docx|pdf)$/i.test(pendingFile.name);
      const title = titleInput.value.trim();
      let filename = filenameInput.value.trim() || pendingFile?.name || "";
      if (!filename) {
        const stem = title.replace(/[\\/:*?"<>|]+/g, "").replace(/\s+/g, "-").slice(0, 80) || "document";
        filename = `${stem}.md`;
        filenameInput.value = filename;
      }
      const payload = {
        title,
        filename,
        content: binary ? "" : contentArea.value,
      };
      if (binary) payload.content_base64 = await fileToBase64(pendingFile);
      const created = await api("/api/v1/knowledge/documents", { method: "POST", body: JSON.stringify(payload) });
      toast(created.status === "pending" ? "文档已进入后台摄取队列" : "文档已入库", "success");
      setGroupTab("knowledge", "docs");
      await navigate("knowledge", { replace: true });
    } catch (error) {
      if (error?.status === 401) await handleError(error);
      else toast(error.message, "error");
    }
  });

  const docSelect = el(
    "select",
    { name: "document_id" },
    el("option", { value: "", text: "全部文档" }),
    ...documents.map((doc) => el("option", { value: doc.id, text: `${doc.title}（${doc.chunk_count} 块）` })),
  );
  const queryInput = el("input", { name: "query", required: true, maxlength: "1000", placeholder: "输入问题或关键词，如：层次分析法" });
  const resultHost = el("div", { className: "stack" });
  const chunkHost = el("div", { className: "stack" });
  const searchForm = el(
    "form",
    { className: "form-grid" },
    el("label", {}, "关键词", queryInput),
    el("label", {}, "限定文档", docSelect),
    el("button", { className: "secondary", type: "submit", text: "检索" }),
  );
  searchForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      const data = await api("/api/v1/knowledge/search", {
        method: "POST",
        body: JSON.stringify({
          query: queryInput.value.trim(),
          document_id: docSelect.value || null,
          top_k: 8,
        }),
      });
      clear(resultHost);
      const modeLabels = {
        keyword: "关键词 BM25",
        hybrid: "混合检索（向量召回）",
        full: "完整检索（向量召回 + 重排）",
      };
      resultHost.append(
        el("p", { className: "muted", text: `检索模式：${modeLabels[data.mode] || data.mode || "keyword"}` }),
      );
      if (!data.results.length) {
        resultHost.append(empty("没有命中片段"));
        return;
      }
      resultHost.append(
        ...data.results.map((hit) =>
          el(
            "article",
            { className: "knowledge-hit" },
            el(
              "div",
              { className: "actions" },
              el("strong", { text: hit.title }),
              badge(`分块 #${hit.chunk_index}`, "brand"),
              el("span", { className: "muted", text: `评分 ${hit.score}` }),
            ),
            el("p", { text: hit.snippet }),
            el("button", {
              className: "secondary small",
              type: "button",
              text: "查看完整分块 / 引用信息",
              onclick: () => loadKnowledgeChunk(hit.document_id, hit.chunk_index, chunkHost, hit.title),
            }),
          ),
        ),
      );
    } catch (error) {
      if (error?.status === 401) await handleError(error);
      else toast(error.message, "error");
    }
  });

  const answerInput = el("input", {
    name: "query",
    required: true,
    maxlength: "1000",
    placeholder: "例如：论文摘要需要写哪些内容？",
  });
  const answerHost = el("div", { className: "stack" });
  const answerForm = el(
    "form",
    { className: "form-grid" },
    el("label", {}, "问题（按上方限定文档检索）", answerInput),
    el("button", { className: "primary", type: "submit", text: "生成带引用回答" }),
  );
  answerForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      const data = await api("/api/v1/knowledge/answer", {
        method: "POST",
        body: JSON.stringify({
          query: answerInput.value.trim(),
          document_id: docSelect.value || null,
          top_k: 3,
        }),
      });
      clear(answerHost);
      answerHost.append(
        el("p", {
          className: "muted",
          text: data.citations_valid
            ? `引用校验通过（${data.citations.length} 处）`
            : "引用校验未通过：回答中缺少可核对的 [标题 #分块号] 标注或存在无效引用",
        }),
        el("p", { text: data.answer }),
      );
      if (data.invalid_citations.length) {
        answerHost.append(
          el("p", { className: "muted", text: `无效引用：${data.invalid_citations.join("、")}` }),
        );
      }
      answerHost.append(
        ...data.references.map((ref) =>
          el("p", { className: "muted", text: `参考：[${ref.title} #${ref.chunk_index}]` }),
        ),
      );
    } catch (error) {
      if (error?.status === 401) await handleError(error);
      else toast(error.message, "error");
    }
  });

  const docRows = documents.map((doc) =>
    el(
      "tr",
      {},
      el("td", {}, el("strong", { text: doc.title }), el("br"), el("small", { text: doc.filename || "手动粘贴文本" })),
      el("td", { text: formatBytes(doc.size_bytes) }),
      el("td", { text: `${doc.chunk_count} 块` }),
      el("td", {}, badge(doc.status, statusTone(doc.status))),
      el("td", { text: formatDate(doc.created_at) }),
      el(
        "td",
        { className: "actions" },
        el("button", {
          className: "secondary small",
          type: "button",
          text: "查看分块",
          onclick: () => {
            const raw = globalThis.prompt(`分块序号（0 - ${doc.chunk_count - 1}）`, "0");
            if (raw === null) return;
            const index = Number.parseInt(raw, 10);
            if (!Number.isInteger(index) || index < 0 || index >= doc.chunk_count) {
              toast("分块序号无效", "error");
              return;
            }
            loadKnowledgeChunk(doc.id, index, chunkHost, doc.title);
          },
        }),
        el("button", {
          className: "ghost small",
          type: "button",
          text: "删除",
          onclick: async () => {
            if (!globalThis.confirm(`确认删除《${doc.title}》及其全部分块？`)) return;
            try {
              await api(`/api/v1/knowledge/documents/${doc.id}`, { method: "DELETE" });
              toast("文档已删除", "success");
              await renderKnowledge();
            } catch (error) {
              if (error?.status === 401) await handleError(error);
              else toast(error.message, "error");
            }
          },
        }),
      ),
    ),
  );

  const overviewPanel = panel(
    "知识库",
    "仅支持纯文本、DOCX（段落文本）与 PDF 文本层；不含 OCR 与表格/版式解析。默认关键词 BM25 检索；管理员配置 HUB_KNOWLEDGE_RAG_MODE=hybrid/full 后由外部 RAG 服务（如本机实验环境）提供向量召回与重排，服务不可用时自动回退关键词检索。引用格式为 [文档名 #分块号]。",
    el(
      "div",
      { className: "metric-grid" },
      metric("文档数", usage.documents),
      metric("已用", formatBytes(usage.bytes)),
      metric("剩余配额", formatBytes(usage.remaining_bytes), `总配额 ${formatBytes(usage.quota_bytes)}`),
    ),
  );
  const uploadPanel = panel(
    "上传文档",
    "单文档上限与每用户配额在后端配置；DOCX/PDF 在浏览器读取为 base64 上传。",
    uploadForm,
  );
  const qaPanels = [
    panel(
      "关键词检索",
      "按标题/分块返回命中片段，可展开查看完整分块与引用定位。",
      searchForm,
      resultHost,
      chunkHost,
    ),
    panel(
      "引用回答",
      "用问题检索当前知识库并让模型仅依据命中的分块作答；答案中的 [标题 #分块号] 会与检索结果逐条校验。需配置个人或管理员默认模型 Key。",
      answerForm,
      answerHost,
    ),
  ];
  const docsPanel = panel(
    "我的文档",
    `共 ${documents.length} 份`,
    table(["标题 / 文件", "大小", "分块", "状态", "上传时间", "操作"], docRows),
    tab === "docs" ? chunkHost : null,
  );

  clear(els.view);
  if (tab === "upload") {
    els.view.append(uploadPanel);
  } else if (tab === "qa") {
    els.view.append(...qaPanels);
  } else {
    els.view.append(overviewPanel, docsPanel);
  }
  if (tab === "docs" && documents.some((doc) => doc.status === "pending")) {
    setTimeout(() => {
      if (state.session && state.view === "knowledge" && groupTab("knowledge") === "docs") {
        renderKnowledge().catch(() => {});
      }
    }, 2500);
  }
}

async function renderProjects() {
  const projects = await api("/api/v1/projects");
  const newProjectButton = el("button", {
    className: "primary small",
    type: "button",
    text: "+ 新建项目",
    onclick: () => openProjectCreateDialog(),
  });
  const rows = projects.map((project) => {
    const deleteProject = async () => {
      if (!confirm(`删除项目“${project.name}”？角色绑定、Session 记录和任务关联会一并删除（已生成的项目目录保留在磁盘上）。`)) return;
      try {
        await api(`/api/v1/projects/${project.id}`, { method: "DELETE" });
        toast("项目已删除", "success");
      } catch (error) {
        await handleError(error);
        return;
      }
      await renderProjects();
    };
    return el(
      "tr",
      { className: "project-row" },
      el(
        "td",
        { className: "project-name-cell" },
        el("button", {
          className: "project-name-link",
          type: "button",
          text: project.name,
          title: "打开项目",
          onclick: () => openProject(project.id),
        }),
      ),
      el("td", { className: "project-desc", text: project.description || "暂无项目说明" }),
      el(
        "td",
        { className: "project-action" },
        iconButton("设置", PROJECT_SETTINGS_SVG, "", () => openProject(project.id)),
      ),
      el(
        "td",
        { className: "project-action" },
        iconButton("删除项目", PROJECT_DELETE_SVG, "icon-danger", deleteProject),
      ),
    );
  });
  const list = el(
    "div",
    { className: "table-wrap" },
    el(
      "table",
      { className: "project-table" },
      el(
        "thead",
        {},
        el(
          "tr",
          {},
          el("th", { text: "项目名称" }),
          el("th", { text: "项目简介" }),
          el("th", { className: "project-action-head", text: "设置" }),
          el("th", { className: "project-action-head", text: "删除项目" }),
        ),
      ),
      el(
        "tbody",
        {},
        ...(rows.length
          ? rows
          : [
              el("tr", {}, el("td", {
                colspan: "4",
                className: "empty",
                text: "还没有项目，点击「+ 新建项目」创建第一个项目。",
              })),
            ]),
      ),
    ),
  );
  const head = el(
    "div",
    { className: "panel-head" },
    el(
      "div",
      { className: "panel-copy" },
      el("h2", { text: "项目列表" }),
      el("p", {
        text: projects.length
          ? `共 ${projects.length} 个项目；鼠标悬浮在项目行上可显示设置与删除操作。`
          : "创建项目后，可在项目内管理文件、绑定角色并派发任务。",
      }),
    ),
    el("div", { className: "panel-head-actions" }, newProjectButton),
  );
  els.view.replaceChildren(el("section", { className: "panel" }, head, list));
}

function openProjectCreateDialog() {
  const previousFocus = document.activeElement;
  const overlay = el("div", { className: "move-overlay" });
  const dialog = el("div", {
    className: "move-dialog project-dialog",
    role: "dialog",
    "aria-modal": "true",
    "aria-labelledby": "project-create-title",
    tabindex: "-1",
  });
  const nameInput = el("input", {
    name: "name",
    required: true,
    maxlength: "100",
    placeholder: "例如：demo-app",
    autocomplete: "off",
  });
  const descInput = el("input", {
    name: "description",
    maxlength: "500",
    placeholder: "一句话说明项目用途（可选）",
  });
  const archiveInput = el("input", {
    type: "file",
    name: "archive",
    accept: ".zip,.tar,.tar.gz,.tgz,.tar.bz2,.tbz2,.tar.xz,.txz",
  });
  const archivePicker = fileAddButton(archiveInput, "选择压缩包", { placeholder: "未选择压缩包" });
  const cancelBtn = el("button", {
    className: "ghost small",
    type: "button",
    text: "取消",
    onclick: () => close(),
  });
  const submitBtn = el("button", { className: "primary small", type: "submit", text: "创建项目" });
  const form = el(
    "form",
    { className: "project-form" },
    el("label", {}, "项目名称", nameInput),
    el("label", {}, "项目说明", descInput),
    el(
      "div",
      { className: "field" },
      el("span", { className: "field-label", text: "初始压缩包（可选）" }),
      el("div", { className: "file-pick-row" }, archivePicker.button, archivePicker.nameEl, archiveInput),
      el("small", {
        className: "hint",
        text: "支持 zip / tar / tar.gz / tgz / tar.bz2 / tar.xz，最大 32 MB。上传后会解压到中枢自动分配的项目目录；不上传则初始化一个仅含 README.md 的空项目。",
      }),
    ),
    el("div", { className: "project-dialog-footer" }, cancelBtn, submitBtn),
  );
  dialog.append(
    el(
      "div",
      { className: "move-head" },
      el("h3", { id: "project-create-title", className: "move-title", text: "新建项目" }),
      el("p", {
        className: "move-summary",
        text: "中枢会在你的工作区内自动分配项目目录，创建后可继续上传文件、绑定角色与派发任务。",
      }),
    ),
    form,
  );
  overlay.append(dialog);

  let busy = false;
  const onKeyDown = (event) => {
    if (event.key !== "Escape") return;
    event.preventDefault();
    if (!busy) close();
  };
  overlay.addEventListener("mousedown", (event) => {
    if (event.target === overlay && !busy) close();
  });
  document.addEventListener("keydown", onKeyDown, true);

  function close() {
    document.removeEventListener("keydown", onKeyDown, true);
    overlay.remove();
    if (previousFocus && typeof previousFocus.focus === "function") {
      try {
        previousFocus.focus();
      } catch {
        /* ignore */
      }
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy) return;
    const name = String(nameInput.value || "").trim();
    const description = String(descInput.value || "");
    const archive = archiveInput.files && archiveInput.files[0];
    if (!name) {
      toast("请填写项目名称", "error");
      nameInput.focus();
      return;
    }
    if (archive && archive.size > 32 * 1024 * 1024) {
      toast("压缩包不能超过 32 MB", "error");
      return;
    }
    busy = true;
    cancelBtn.disabled = true;
    submitBtn.disabled = true;
    submitBtn.textContent = archive ? "导入中…" : "创建中…";
    try {
      if (archive) {
        toast(`正在读取并上传 ${archive.name}…`);
        const encoded = await fileToBase64(archive);
        await api("/api/v1/projects/import", {
          method: "POST",
          body: JSON.stringify({
            name,
            description,
            archive_name: archive.name,
            archive_base64: encoded,
          }),
        });
        toast("项目已创建并导入压缩包", "success");
      } else {
        await api("/api/v1/projects", {
          method: "POST",
          body: JSON.stringify({ name, description }),
        });
        toast("空项目已创建", "success");
      }
      close();
      await renderProjects();
    } catch (error) {
      busy = false;
      cancelBtn.disabled = false;
      submitBtn.disabled = false;
      submitBtn.textContent = "创建项目";
      if (error?.status === 401) await handleError(error);
      else toast(error.message || "创建失败", "error");
    }
  });

  document.body.append(overlay);
  requestAnimationFrame(() => nameInput.focus());
}

async function openProject(projectId, dir = "", { replace = false } = {}) {
  state.projectId = projectId;
  state.projectDir = dir || "";
  state.view = "projects";
  state.roleId = null;
  state.roleUsage = null;
  state.roleToken = null;
  state.roleTokenExpiry = null;
  buildNav();
  syncRouteHash({ replace });
  els.viewTitle.textContent = "项目详情";
  els.viewKicker.textContent = "PROJECT WORKSPACE";
  clear(els.view);
  els.view.append(el("div", { className: "empty", text: "正在加载…" }));
  try {
    await renderProjectDetail();
  } catch (error) {
    if (error?.status === 404) {
      toast("项目不存在或已被删除", "error");
      await navigate("projects", { replace: true });
      return;
    }
    await handleError(error);
  }
}

async function renderProjectDetail() {
  const projectId = state.projectId;
  if (!projectId) {
    await renderProjects();
    return;
  }
  const [project, bindings, tasks, roles, devices] = await Promise.all([
    api(`/api/v1/projects/${projectId}`),
    api(`/api/v1/projects/${projectId}/roles`),
    api(`/api/v1/projects/${projectId}/tasks`),
    api("/api/v1/roles"),
    api("/api/v1/devices"),
  ]);
  els.viewTitle.textContent = project.name;
  els.viewKicker.textContent = "PROJECT WORKSPACE";
  const fileHost = el("div", { className: "file-host" });
  const crumbs = el("div", { className: "crumbs" });
  const fileInput = el("input", { type: "file", multiple: true, hidden: true });
  const dropzone = el("div", {
    className: "dropzone",
    text: "拖拽文件或文件夹到此处上传到当前目录",
  });

  const fileView = {
    expanded: new Set(),
    children: new Map(),
    loading: new Set(),
    errors: new Map(),
    selected: new Set(),
    subtrees: new Map(),
    kinds: new Map(),
  };

  const selectAllInput = el("input", {
    type: "checkbox",
    "aria-label": "全选项目根目录下的条目",
  });
  selectAllInput.addEventListener("change", () => toggleSelectAll(selectAllInput.checked));
  const selectionCount = el("span", { className: "batch-count", text: "已选 0 项" });
  const batchDownloadBtn = el("button", {
    className: "secondary small",
    type: "button",
    text: "下载",
    title: "批量下载选中的文件（勾选文件夹时包含其中全部文件）",
    onclick: () => batchDownloadSelected(),
  });
  const batchMoveBtn = el("button", {
    className: "secondary small",
    type: "button",
    text: "移动到",
    onclick: () => batchMoveSelected(),
  });
  const batchDeleteBtn = el("button", {
    className: "secondary small danger-text",
    type: "button",
    text: "删除",
    onclick: () => batchDeleteSelected(),
  });
  const clearSelectionBtn = el("button", {
    className: "ghost small",
    type: "button",
    text: "取消选择",
    onclick: () => clearSelection(),
  });
  const batchBar = el(
    "div",
    { className: "batch-bar" },
    el("label", { className: "batch-check" }, selectAllInput, el("span", { text: "全选" })),
    selectionCount,
    el("span", { className: "batch-spacer" }),
    batchDownloadBtn,
    batchMoveBtn,
    batchDeleteBtn,
    clearSelectionBtn,
  );

  function selectedDir() {
    return state.projectDir || "";
  }

  function expandAncestors(path) {
    const segments = String(path || "").split("/").filter(Boolean);
    let accumulated = "";
    for (const segment of segments) {
      accumulated = accumulated ? `${accumulated}/${segment}` : segment;
      fileView.expanded.add(accumulated);
    }
  }

  function selectDir(path) {
    state.projectDir = path || "";
    expandAncestors(state.projectDir);
    renderCrumbs();
    refreshFiles().catch((error) => toast(error.message || "无法读取目录", "error"));
  }

  function renderCrumbs() {
    clear(crumbs);
    const current = selectedDir();
    crumbs.append(el("span", { className: "crumb-label", text: "当前目录" }));
    crumbs.append(
      el("button", {
        className: `crumb${current ? "" : " current"}`,
        type: "button",
        text: "项目根",
        onclick: () => selectDir(""),
      }),
    );
    const segments = current.split("/").filter(Boolean);
    let accumulated = "";
    segments.forEach((segment, index) => {
      accumulated = accumulated ? `${accumulated}/${segment}` : segment;
      const target = accumulated;
      crumbs.append(el("span", { className: "crumb-sep", text: "/" }));
      if (index === segments.length - 1) {
        crumbs.append(el("span", { className: "crumb current", text: segment }));
      } else {
        crumbs.append(
          el("button", {
            className: "crumb",
            type: "button",
            text: segment,
            onclick: () => selectDir(target),
          }),
        );
      }
    });
    dropzone.textContent = `拖拽文件或文件夹到此处上传到 ${current ? `/${current}` : "项目根"}`;
  }

  function ancestorFolders(path) {
    const segments = String(path || "").split("/").filter(Boolean);
    const result = [];
    let accumulated = "";
    for (let index = 0; index < segments.length - 1; index += 1) {
      accumulated = accumulated ? `${accumulated}/${segments[index]}` : segments[index];
      result.push(accumulated);
    }
    return result;
  }

  function selectedAncestor(path) {
    for (const ancestor of ancestorFolders(path)) {
      if (fileView.selected.has(ancestor)) return ancestor;
    }
    return null;
  }

  function hasSelectedDescendant(path) {
    const prefix = `${path}/`;
    for (const selectedPath of fileView.selected) {
      if (selectedPath.startsWith(prefix)) return true;
    }
    return false;
  }

  function checkState(entry) {
    if (!entry) return "unchecked";
    if (fileView.selected.has(entry.path) || selectedAncestor(entry.path)) return "checked";
    if (entry.kind === "dir" && hasSelectedDescendant(entry.path)) return "indeterminate";
    return "unchecked";
  }

  function selectedRoots() {
    const roots = [];
    for (const path of Array.from(fileView.selected).sort()) {
      if (roots.some((root) => path === root || path.startsWith(`${root}/`))) continue;
      roots.push(path);
    }
    return roots;
  }

  function removeSelectionForPath(path, includeDescendants = true) {
    for (const selectedPath of Array.from(fileView.selected)) {
      if (selectedPath === path || (includeDescendants && selectedPath.startsWith(`${path}/`))) {
        fileView.selected.delete(selectedPath);
      }
    }
  }

  function renderBatchBar() {
    const count = fileView.selected.size;
    const root = fileView.children.get("");
    const entries = root ? root.entries : [];
    const states = entries.map((entry) => checkState(entry));
    const allChecked = entries.length > 0 && states.every((state) => state === "checked");
    const someChecked = states.some((state) => state !== "unchecked");
    selectAllInput.checked = allChecked;
    selectAllInput.indeterminate = !allChecked && someChecked;
    selectAllInput.disabled = entries.length === 0;
    selectionCount.textContent = `已选 ${count} 项`;
    for (const button of [batchDownloadBtn, batchMoveBtn, batchDeleteBtn, clearSelectionBtn]) {
      button.disabled = count === 0;
    }
  }

  async function enumerateFolder(path) {
    const cached = fileView.subtrees.get(path);
    if (cached) return cached;
    const descendants = new Set();
    const queue = [path];
    while (queue.length) {
      const dir = queue.shift();
      let listing;
      try {
        listing = await fetchListing(dir);
      } catch (error) {
        if (dir === path) throw error;
        continue;
      }
      for (const child of listing.entries || []) {
        fileView.kinds.set(child.path, child.kind);
        descendants.add(child.path);
        if (child.kind === "dir") queue.push(child.path);
      }
    }
    fileView.subtrees.set(path, descendants);
    return descendants;
  }

  async function materializeSelectedAncestors(path) {
    // Expand whole-folder selections along the path one level at a time so the
    // clicked entry can be singled out while its siblings stay selected.
    while (true) {
      const ancestor = selectedAncestor(path);
      if (!ancestor) return;
      const listing = await fetchListing(ancestor);
      fileView.selected.delete(ancestor);
      for (const child of listing.entries || []) {
        fileView.kinds.set(child.path, child.kind);
        fileView.selected.add(child.path);
      }
    }
  }

  async function toggleEntryCheck(entry) {
    const path = entry.path;
    const state = checkState(entry);
    if (state === "checked") {
      if (!fileView.selected.has(path)) {
        await materializeSelectedAncestors(path);
      }
      removeSelectionForPath(path, entry.kind === "dir");
    } else {
      if (entry.kind === "dir") {
        for (const selectedPath of Array.from(fileView.selected)) {
          if (selectedPath.startsWith(`${path}/`)) fileView.selected.delete(selectedPath);
        }
      }
      fileView.selected.add(path);
    }
    renderTree();
  }

  function clearSelection() {
    if (!fileView.selected.size) return;
    fileView.selected.clear();
    renderTree();
  }

  function toggleSelectAll(checked) {
    if (!checked) {
      fileView.selected.clear();
      renderTree();
      return;
    }
    const root = fileView.children.get("");
    if (!root) return;
    for (const entry of root.entries) {
      if (entry.kind === "dir") {
        for (const selectedPath of Array.from(fileView.selected)) {
          if (selectedPath.startsWith(`${entry.path}/`)) fileView.selected.delete(selectedPath);
        }
      }
      fileView.selected.add(entry.path);
    }
    renderTree();
  }

  async function batchDownloadSelected() {
    const roots = selectedRoots();
    if (!roots.length) return;
    const files = [];
    for (const rootPath of roots) {
      if (fileView.kinds.get(rootPath) === "dir") {
        try {
          const descendants = await enumerateFolder(rootPath);
          for (const descendant of descendants) {
            if (fileView.kinds.get(descendant) === "file") files.push(descendant);
          }
        } catch (error) {
          toast(error.message || `无法读取目录 ${rootPath}`, "error");
        }
      } else {
        files.push(rootPath);
      }
    }
    if (!files.length) {
      toast("选中的内容里没有可下载的文件", "error");
      return;
    }
    toast(`开始下载 ${files.length} 个文件`);
    let done = 0;
    const failures = [];
    for (const file of files) {
      try {
        await downloadProjectFile(projectId, file);
        done += 1;
      } catch (error) {
        failures.push(`${file}：${error.message || "下载失败"}`);
      }
      await new Promise((resolve) => setTimeout(resolve, 220));
    }
    if (failures.length) {
      toast(`已下载 ${done} 个，失败 ${failures.length} 个：${failures[0]}`, "error");
    } else {
      toast(`已下载 ${done} 个文件`, "success");
    }
  }

  function batchMoveSelected() {
    const roots = selectedRoots();
    if (!roots.length) return;
    openMoveDialog(
      roots.map((path) => ({
        path,
        kind: fileView.kinds.get(path) === "dir" ? "dir" : "file",
        name: path.split("/").pop() || path,
      })),
    );
  }

  async function batchDeleteSelected() {
    const roots = selectedRoots();
    if (!roots.length) return;
    if (!confirm(`确定删除选中的 ${roots.length} 项？文件夹会连同其中所有内容一起删除，此操作不可恢复。`)) return;
    let deleted = 0;
    const failures = [];
    for (const path of roots) {
      try {
        await api(`/api/v1/projects/${projectId}/files?path=${encodeURIComponent(path)}`, { method: "DELETE" });
        deleted += 1;
        removeSelectionForPath(path, true);
      } catch (error) {
        failures.push(`${path}：${error.message || "删除失败"}`);
      }
    }
    await refreshFiles().catch((error) => toast(error.message, "error"));
    if (failures.length) {
      toast(`已删除 ${deleted} 项，失败 ${failures.length} 项：${failures[0]}`, "error");
    } else {
      toast(`已删除 ${deleted} 项`, "success");
    }
  }

  async function downloadEntry(entry) {
    try {
      await downloadProjectFile(projectId, entry.path);
    } catch (error) {
      toast(error.message || "下载失败", "error");
    }
  }

  async function deleteEntry(entry) {
    const label = entry.kind === "dir" ? "目录" : "文件";
    const extra = entry.kind === "dir" ? "及其中的所有内容" : "";
    if (!confirm(`删除${label}“${entry.name}”${extra}？此操作不可恢复。`)) return;
    try {
      await api(
        `/api/v1/projects/${projectId}/files?path=${encodeURIComponent(entry.path)}`,
        { method: "DELETE" },
      );
      toast("已删除", "success");
      await refreshFiles();
    } catch (error) {
      toast(error.message || "删除失败", "error");
    }
  }

  function moveEntry(entry) {
    openMoveDialog([entry]);
  }

  async function renameEntry(entry) {
    const next = prompt("重命名", entry.name);
    if (next === null) return;
    const name = next.trim();
    if (!name || name === entry.name) return;
    if (name.includes("/") || name.includes("\\")) {
      toast("名称不能包含路径分隔符", "error");
      return;
    }
    const parent = entry.path.includes("/") ? entry.path.slice(0, entry.path.lastIndexOf("/")) : "";
    const destination = joinProjectPath(parent, name);
    try {
      await api(`/api/v1/projects/${projectId}/files/move`, {
        method: "POST",
        body: JSON.stringify({ path: entry.path, destination }),
      });
      toast("已重命名", "success");
      await refreshFiles();
    } catch (error) {
      toast(error.message || "重命名失败", "error");
    }
  }

  function openMoveDialog(entries) {
    const items = (entries || []).filter((entry) => entry && entry.path);
    if (!items.length) return;
    if (activeMoveDialog) activeMoveDialog();

    const picker = {
      selected: "",
      expanded: new Set(),
      folders: new Map(),
      loading: new Set(),
      errors: new Map(),
      busy: false,
    };
    const blockedRoots = items.filter((entry) => entry.kind === "dir").map((entry) => entry.path);
    const isBlocked = (path) =>
      blockedRoots.some((root) => path === root || path.startsWith(`${root}/`));
    const previousFocus = document.activeElement;

    const overlay = el("div", { className: "move-overlay" });
    const dialog = el("div", {
      className: "move-dialog",
      role: "dialog",
      "aria-modal": "true",
      "aria-labelledby": "move-dialog-title",
      tabindex: "-1",
    });
    const title = el("h3", { id: "move-dialog-title", className: "move-title", text: "移动到" });
    const summary = el("p", {
      className: "move-summary",
      text:
        items.length === 1
          ? `移动“${items[0].name || items[0].path.split("/").pop() || items[0].path}”到：`
          : `批量移动 ${items.length} 项到：`,
    });
    const treeHost = el("div", { className: "move-tree-host" });
    const destLabel = el("span", { className: "move-dest" });
    const newFolderBtn = el("button", {
      className: "ghost small",
      type: "button",
      text: "新建文件夹",
      onclick: () => createMoveFolder(),
    });
    const cancelBtn = el("button", {
      className: "ghost small",
      type: "button",
      text: "取消",
      onclick: () => close(),
    });
    const confirmBtn = el("button", {
      className: "primary small",
      type: "button",
      text: "移动到此处",
      onclick: () => confirmMove(),
    });
    const footer = el(
      "div",
      { className: "move-footer" },
      newFolderBtn,
      el("span", { className: "batch-spacer" }),
      cancelBtn,
      confirmBtn,
    );
    const body = el(
      "div",
      { className: "move-body" },
      treeHost,
      el("div", { className: "move-dest-row" }, el("span", { text: "目标目录：" }), destLabel),
    );
    dialog.append(el("div", { className: "move-head" }, title, summary), body, footer);
    overlay.append(dialog);

    const onKeyDown = (event) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      close();
    };

    function close() {
      document.removeEventListener("keydown", onKeyDown, true);
      overlay.remove();
      if (activeMoveDialog === close) activeMoveDialog = null;
      if (previousFocus && typeof previousFocus.focus === "function") {
        try {
          previousFocus.focus();
        } catch {
          /* ignore */
        }
      }
    }

    function choose(path) {
      if (picker.busy || isBlocked(path)) return;
      picker.selected = path;
      renderPicker();
    }

    function renderPicker() {
      clear(treeHost);
      const tree = el("div", { className: "move-tree", role: "tree", "aria-label": "目标文件夹" });
      const rootRow = el("button", {
        className: `move-row move-root${picker.selected === "" ? " selected" : ""}`,
        type: "button",
        role: "treeitem",
        "aria-selected": picker.selected === "" ? "true" : "false",
        "aria-level": "1",
        onclick: () => choose(""),
      });
      const rootIcon = el("span", { className: "file-icon", "aria-hidden": "true" });
      rootIcon.innerHTML = FOLDER_ICON_SVG;
      rootRow.append(rootIcon, el("span", { className: "move-name", text: "全部文件（项目根目录）" }));
      tree.append(rootRow);
      if (picker.loading.has("")) {
        tree.append(el("div", { className: "move-placeholder", text: "正在加载文件夹…" }));
      } else if (picker.errors.has("")) {
        tree.append(el("div", { className: "move-error", text: picker.errors.get("") || "无法读取文件夹" }));
      } else if (picker.folders.has("")) {
        const rootFolders = picker.folders.get("");
        if (rootFolders.length) {
          tree.append(buildPickerList(rootFolders));
        } else {
          tree.append(el("div", { className: "move-placeholder", text: "项目根目录下没有子文件夹" }));
        }
      }
      treeHost.append(tree);
      destLabel.textContent = picker.selected ? `/${picker.selected}` : "项目根";
      newFolderBtn.disabled = picker.busy;
      cancelBtn.disabled = picker.busy;
      confirmBtn.disabled = picker.busy;
      confirmBtn.textContent = picker.busy ? "移动中…" : "移动到此处";
    }

    function buildPickerList(folders) {
      const list = el("ul", { className: "move-list", role: "group" });
      for (const folder of folders) {
        list.append(buildPickerItem(folder));
      }
      return list;
    }

    function buildPickerItem(folder) {
      const li = el("li", { className: "move-item", role: "none" });
      const expanded = picker.expanded.has(folder.path);
      const blocked = isBlocked(folder.path);
      const selected = picker.selected === folder.path;
      const row = el("div", {
        className: `move-row${selected ? " selected" : ""}${blocked ? " blocked" : ""}`,
        role: "treeitem",
        tabindex: blocked ? "-1" : "0",
        "aria-selected": selected ? "true" : "false",
        "aria-expanded": expanded ? "true" : "false",
        ...(blocked ? { "aria-disabled": "true" } : {}),
        title: blocked ? "不能移动到自己或所选文件夹内部" : folder.path,
      });
      const toggle = el("button", {
        className: `tree-toggle${expanded ? " expanded" : ""}`,
        type: "button",
        tabindex: "-1",
        "aria-label": `${expanded ? "折叠" : "展开"}文件夹 ${folder.name}`,
      });
      toggle.innerHTML = TREE_CHEVRON_SVG;
      toggle.addEventListener("click", (event) => {
        event.stopPropagation();
        togglePickerFolder(folder);
      });
      row.append(toggle, projectFileIcon({ kind: "dir", name: folder.name }, expanded));
      row.append(el("span", { className: "move-name", text: folder.name }));
      if (blocked) {
        row.append(el("span", { className: "move-blocked-hint", text: "不可选" }));
      } else {
        row.addEventListener("click", () => choose(folder.path));
        row.addEventListener("keydown", (event) => {
          if (event.target !== row) return;
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            choose(folder.path);
          } else if (event.key === "ArrowRight" && !expanded) {
            event.preventDefault();
            togglePickerFolder(folder);
          } else if (event.key === "ArrowLeft" && expanded) {
            event.preventDefault();
            togglePickerFolder(folder);
          }
        });
      }
      li.append(row);
      if (expanded) {
        const branch = el("ul", { className: "move-list", role: "group" });
        if (picker.loading.has(folder.path)) {
          branch.append(el("li", { className: "move-placeholder", text: "加载中…" }));
        } else if (picker.errors.has(folder.path)) {
          branch.append(
            el("li", { className: "move-error", text: picker.errors.get(folder.path) || "无法读取文件夹" }),
          );
        } else if (picker.folders.has(folder.path)) {
          const children = picker.folders.get(folder.path);
          if (children.length) {
            for (const child of children) branch.append(buildPickerItem(child));
          } else {
            branch.append(el("li", { className: "move-placeholder", text: "空文件夹" }));
          }
        }
        if (branch.childNodes.length) li.append(branch);
      }
      return li;
    }

    async function togglePickerFolder(folder) {
      const path = folder.path;
      if (picker.loading.has(path)) return;
      if (picker.expanded.has(path)) {
        picker.expanded.delete(path);
        renderPicker();
        return;
      }
      picker.expanded.add(path);
      picker.errors.delete(path);
      if (!picker.folders.has(path)) {
        picker.loading.add(path);
        renderPicker();
        try {
          const listing = await fetchListing(path);
          picker.folders.set(
            path,
            (listing.entries || []).filter((entry) => entry.kind === "dir"),
          );
        } catch (error) {
          picker.errors.set(path, error?.message || "无法读取文件夹");
          picker.expanded.delete(path);
        } finally {
          picker.loading.delete(path);
        }
      }
      renderPicker();
    }

    async function ensureRootFolders() {
      picker.loading.add("");
      picker.errors.delete("");
      renderPicker();
      try {
        const listing = await fetchListing("");
        picker.folders.set(
          "",
          (listing.entries || []).filter((entry) => entry.kind === "dir"),
        );
      } catch (error) {
        picker.errors.set("", error?.message || "无法读取文件夹");
      } finally {
        picker.loading.delete("");
      }
      renderPicker();
    }

    async function createMoveFolder() {
      if (picker.busy) return;
      const raw = prompt("新建文件夹名称（创建在当前选择的目标目录内）", "");
      if (raw === null) return;
      const name = raw.trim();
      if (!name) return;
      if (name.includes("/") || name.includes("\\")) {
        toast("文件夹名称不能包含路径分隔符", "error");
        return;
      }
      const parent = picker.selected;
      const newPath = joinProjectPath(parent, name);
      try {
        await api(`/api/v1/projects/${projectId}/files/folder`, {
          method: "POST",
          body: JSON.stringify({ path: newPath }),
        });
      } catch (error) {
        toast(error.message || "创建文件夹失败", "error");
        return;
      }
      picker.busy = true;
      renderPicker();
      const chain = [""];
      let accumulated = "";
      for (const segment of parent.split("/").filter(Boolean)) {
        accumulated = accumulated ? `${accumulated}/${segment}` : segment;
        chain.push(accumulated);
        picker.expanded.add(accumulated);
      }
      try {
        for (const path of chain) {
          try {
            const listing = await fetchListing(path);
            picker.folders.set(
              path,
              (listing.entries || []).filter((entry) => entry.kind === "dir"),
            );
            picker.errors.delete(path);
          } catch (error) {
            if (path === parent) throw error;
          }
        }
        picker.selected = newPath;
      } catch (error) {
        toast(error.message || "刷新文件夹失败", "error");
      } finally {
        picker.busy = false;
        renderPicker();
      }
    }

    async function confirmMove() {
      if (picker.busy) return;
      const destDir = picker.selected;
      const moves = [];
      for (const entry of items) {
        const name = entry.path.split("/").pop() || entry.path;
        const destination = destDir ? `${destDir}/${name}` : name;
        if (destination === entry.path) continue;
        moves.push({ source: entry.path, destination });
      }
      if (!moves.length) {
        close();
        toast("位置未变化");
        return;
      }
      picker.busy = true;
      renderPicker();
      let moved = 0;
      const failures = [];
      for (const move of moves) {
        try {
          await api(`/api/v1/projects/${projectId}/files/move`, {
            method: "POST",
            body: JSON.stringify({ path: move.source, destination: move.destination }),
          });
          moved += 1;
          removeSelectionForPath(move.source, true);
        } catch (error) {
          failures.push(`${move.source}：${error.message || "移动失败"}`);
        }
      }
      picker.busy = false;
      close();
      await refreshFiles().catch((error) => toast(error.message, "error"));
      if (failures.length) {
        toast(`已移动 ${moved} 项，失败 ${failures.length} 项：${failures[0]}`, "error");
      } else if (moved) {
        toast(moved === 1 ? "已移动" : `已移动 ${moved} 项`, "success");
      } else {
        toast("位置未变化");
      }
    }

    overlay.addEventListener("pointerdown", (event) => {
      if (event.target === overlay) close();
    });
    document.addEventListener("keydown", onKeyDown, true);
    activeMoveDialog = close;
    document.body.append(overlay);
    renderPicker();
    dialog.focus();
    ensureRootFolders();
  }

  async function fetchListing(path) {
    const listing = await api(`/api/v1/projects/${projectId}/files?path=${encodeURIComponent(path)}`);
    for (const entry of listing.entries || []) {
      fileView.kinds.set(entry.path, entry.kind);
    }
    return listing;
  }

  let openActionMenu = null;

  function closeActionMenu({ restoreFocus = false } = {}) {
    if (!openActionMenu) return;
    const current = openActionMenu;
    openActionMenu = null;
    document.removeEventListener("pointerdown", current.onPointerDown, true);
    document.removeEventListener("keydown", current.onKeyDown, true);
    window.removeEventListener("resize", current.onResize);
    const tree = current.explorer.querySelector(".file-tree");
    if (tree) tree.removeEventListener("scroll", current.onScroll);
    current.trigger.setAttribute("aria-expanded", "false");
    current.row.classList.remove("menu-open");
    current.menu.remove();
    if (restoreFocus) current.trigger.focus();
  }

  function buildActionMenu(entry) {
    const menu = el("div", {
      className: "file-action-menu",
      role: "menu",
      "aria-label": `${entry.name} 的操作`,
    });
    const addItem = (label, iconSvg, handler, danger = false) => {
      const button = el("button", {
        className: `file-action-item${danger ? " danger" : ""}`,
        type: "button",
        role: "menuitem",
        tabindex: "-1",
      });
      const icon = el("span", { className: "file-action-icon", "aria-hidden": "true" });
      icon.innerHTML = iconSvg;
      button.append(icon, el("span", { text: label }));
      button.addEventListener("click", (event) => {
        event.stopPropagation();
        closeActionMenu();
        handler();
      });
      menu.append(button);
    };
    if (entry.kind !== "dir") addItem("下载", ACTION_DOWNLOAD_SVG, () => downloadEntry(entry));
    addItem("重命名", ACTION_RENAME_SVG, () => renameEntry(entry));
    addItem("移动到", ACTION_MOVE_SVG, () => moveEntry(entry));
    menu.append(el("div", { className: "file-action-sep", role: "separator" }));
    addItem("删除", ACTION_DELETE_SVG, () => deleteEntry(entry), true);
    return menu;
  }

  function openActionMenuFor(entry, trigger, row) {
    const explorer = row.closest(".file-explorer");
    if (!explorer) return;
    const menu = buildActionMenu(entry);
    menu.hidden = true;
    explorer.append(menu);
    trigger.setAttribute("aria-expanded", "true");
    row.classList.add("menu-open");
    menu.hidden = false;

    const explorerRect = explorer.getBoundingClientRect();
    const rowRect = row.getBoundingClientRect();
    const menuRect = menu.getBoundingClientRect();
    const gap = 5;
    const belowTop = rowRect.bottom - explorerRect.top + gap;
    const aboveTop = rowRect.top - explorerRect.top - menuRect.height - gap;
    const fitsBelow = rowRect.bottom + gap + menuRect.height <= window.innerHeight - 8;
    menu.style.top = `${Math.round(Math.max(4, fitsBelow ? belowTop : aboveTop))}px`;
    menu.style.right = `${Math.round(Math.max(6, explorerRect.right - rowRect.right + 4))}px`;

    const items = () => Array.from(menu.querySelectorAll(".file-action-item"));
    const focusItem = (index) => {
      const list = items();
      if (!list.length) return;
      list[(index + list.length) % list.length].focus();
    };

    const onPointerDown = (event) => {
      if (menu.contains(event.target) || trigger.contains(event.target)) return;
      closeActionMenu();
    };
    const onKeyDown = (event) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      closeActionMenu({ restoreFocus: true });
    };
    const onResize = () => closeActionMenu();
    const tree = explorer.querySelector(".file-tree");
    const onScroll = () => closeActionMenu();

    menu.addEventListener("keydown", (event) => {
      const list = items();
      const index = list.indexOf(document.activeElement);
      if (event.key === "ArrowDown") {
        event.preventDefault();
        focusItem(index + 1);
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        focusItem(index - 1);
      } else if (event.key === "Home") {
        event.preventDefault();
        focusItem(0);
      } else if (event.key === "End") {
        event.preventDefault();
        focusItem(list.length - 1);
      } else if (event.key === "Tab") {
        closeActionMenu();
      }
    });

    openActionMenu = { menu, trigger, row, explorer, onPointerDown, onKeyDown, onResize, onScroll };
    document.addEventListener("pointerdown", onPointerDown, true);
    document.addEventListener("keydown", onKeyDown, true);
    window.addEventListener("resize", onResize);
    if (tree) tree.addEventListener("scroll", onScroll, { passive: true });
    focusItem(0);
  }

  function toggleActionMenu(entry, trigger, row) {
    if (openActionMenu && openActionMenu.trigger === trigger) {
      closeActionMenu({ restoreFocus: true });
      return;
    }
    closeActionMenu();
    openActionMenuFor(entry, trigger, row);
  }

  function pruneExpanded() {
    let changed = true;
    while (changed) {
      changed = false;
      for (const path of Array.from(fileView.expanded)) {
        const parent = path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : "";
        const listing = fileView.children.get(parent);
        const exists = Boolean(
          listing && listing.entries.some((entry) => entry.kind === "dir" && entry.path === path),
        );
        if (!exists) {
          fileView.expanded.delete(path);
          fileView.children.delete(path);
          fileView.errors.delete(path);
          changed = true;
        }
      }
    }
  }

  function renderTree() {
    closeActionMenu();
    clear(fileHost);
    const root = fileView.children.get("");
    if (!root) {
      fileHost.append(el("div", { className: "file-tree-placeholder", text: "正在加载项目文件…" }));
      renderBatchBar();
      return;
    }
    const tree = el("div", { className: "file-explorer" });
    if (!root.entries.length) {
      tree.append(
        el("div", {
          className: "file-tree-placeholder",
          text: "项目根目录为空。可以上传文件、新建文件/文件夹，或直接把文件拖到这里。",
        }),
      );
    } else {
      tree.append(buildTreeList(root.entries, true));
    }
    fileHost.append(tree);
    if (root.truncated) {
      fileHost.append(el("small", { className: "muted", text: "目录条目较多，仅显示前 2000 项。" }));
    }
    renderBatchBar();
  }

  function buildTreeList(entries, isRoot = false) {
    const list = el("ul", {
      className: isRoot ? "file-tree" : "file-tree-list",
      ...(isRoot ? { role: "tree", "aria-label": "项目文件" } : { role: "group" }),
    });
    for (const entry of entries) {
      list.append(buildTreeItem(entry));
    }
    return list;
  }

  function buildTreeItem(entry) {
    const isDir = entry.kind === "dir";
    const expanded = isDir && fileView.expanded.has(entry.path);
    const selected = isDir && selectedDir() === entry.path;
    const item = el("li", { className: "file-tree-item" });

    const row = el("div", {
      className: `file-row${selected ? " selected" : ""}`,
      role: "treeitem",
      tabindex: "0",
      "data-kind": entry.kind,
      ...(isDir ? { "aria-expanded": expanded ? "true" : "false" } : {}),
      ...(selected ? { "aria-selected": "true" } : {}),
      title: entry.path,
    });

    const checkbox = el("input", {
      className: "file-check",
      type: "checkbox",
      "aria-label": `选择 ${entry.name}`,
      title: "选择",
    });
    const checkStateValue = checkState(entry);
    checkbox.checked = checkStateValue === "checked";
    checkbox.indeterminate = checkStateValue === "indeterminate";
    checkbox.addEventListener("click", (event) => event.stopPropagation());
    checkbox.addEventListener("change", () => {
      toggleEntryCheck(entry).catch((error) => toast(error.message || "选择失败", "error"));
    });
    row.append(checkbox);

    if (isDir) {
      const toggle = el("button", {
        className: `tree-toggle${expanded ? " expanded" : ""}`,
        type: "button",
        tabindex: "-1",
        "aria-label": `${expanded ? "折叠" : "展开"}文件夹 ${entry.name}`,
        onclick: (event) => {
          event.stopPropagation();
          toggleFolder(entry);
        },
      });
      toggle.innerHTML = TREE_CHEVRON_SVG;
      row.append(toggle);
    } else {
      row.append(el("span", { className: "tree-spacer", "aria-hidden": "true" }));
    }
    row.append(projectFileIcon(entry, expanded));
    row.append(el("span", { className: "file-name", text: entry.name }));

    const children = isDir ? fileView.children.get(entry.path) : null;
    const metaText = isDir
      ? children
        ? `${children.entries.length} 项`
        : fileView.loading.has(entry.path)
          ? "加载中…"
          : ""
      : formatBytes(entry.size);
    row.append(el("span", { className: "file-meta", text: metaText }));

    const actions = el("span", { className: "file-actions" });
    const trigger = el("button", {
      className: "ghost small file-action-trigger",
      type: "button",
      "aria-haspopup": "menu",
      "aria-expanded": "false",
      "aria-label": `${entry.name} 的操作`,
      title: "操作",
    });
    trigger.append(el("span", { text: "操作" }));
    const caret = el("span", { className: "file-action-caret", "aria-hidden": "true" });
    caret.innerHTML = CARET_DOWN_SVG;
    trigger.append(caret);
    trigger.addEventListener("click", (event) => {
      event.stopPropagation();
      toggleActionMenu(entry, trigger, row);
    });
    actions.append(trigger);
    row.append(actions);

    const activate = () => {
      if (isDir) toggleFolder(entry);
      else downloadEntry(entry);
    };
    row.addEventListener("click", activate);
    row.addEventListener("keydown", (event) => {
      if (event.target !== row) return;
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        activate();
      } else if (isDir && event.key === "ArrowRight" && !expanded) {
        event.preventDefault();
        toggleFolder(entry);
      } else if (isDir && event.key === "ArrowLeft" && expanded) {
        event.preventDefault();
        toggleFolder(entry);
      }
    });
    item.append(row);

    if (isDir && expanded) {
      const branch = el("ul", { className: "file-tree-list", role: "group" });
      if (fileView.loading.has(entry.path)) {
        branch.append(el("li", { className: "file-tree-placeholder", text: "正在加载…" }));
      } else if (fileView.errors.has(entry.path)) {
        branch.append(
          el("li", {
            className: "file-tree-error",
            text: fileView.errors.get(entry.path) || "无法读取目录",
          }),
        );
      } else if (children) {
        if (children.entries.length) {
          for (const child of children.entries) {
            branch.append(buildTreeItem(child));
          }
        } else {
          branch.append(el("li", { className: "file-tree-placeholder", text: "空文件夹" }));
        }
        if (children.truncated) {
          branch.append(el("li", { className: "file-tree-placeholder", text: "仅显示前 2000 项" }));
        }
      }
      if (branch.childNodes.length) item.append(branch);
    }
    return item;
  }

  async function toggleFolder(entry) {
    const path = entry.path;
    if (fileView.expanded.has(path)) {
      fileView.expanded.delete(path);
      const current = selectedDir();
      if (current === path || current.startsWith(`${path}/`)) {
        state.projectDir = path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : "";
      }
      renderCrumbs();
      renderTree();
      return;
    }
    state.projectDir = path;
    fileView.expanded.add(path);
    renderCrumbs();
    if (!fileView.children.has(path) && !fileView.loading.has(path)) {
      fileView.loading.add(path);
      fileView.errors.delete(path);
      renderTree();
      try {
        const listing = await fetchListing(path);
        fileView.children.set(path, listing);
      } catch (error) {
        fileView.errors.set(path, error?.message || "无法读取目录");
        fileView.expanded.delete(path);
        state.projectDir = path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : "";
      } finally {
        fileView.loading.delete(path);
      }
    }
    renderCrumbs();
    renderTree();
  }

  let filesRequestSeq = 0;
  async function refreshFiles() {
    const requestSeq = ++filesRequestSeq;
    const paths = new Set([""]);
    for (const path of fileView.expanded) paths.add(path);
    const current = selectedDir();
    if (current) paths.add(current);
    const results = await Promise.all(
      Array.from(paths).map(async (path) => {
        try {
          return { path, listing: await fetchListing(path), error: null };
        } catch (error) {
          return { path, listing: null, error };
        }
      }),
    );
    // Ignore a stale response if the user already navigated elsewhere.
    if (requestSeq !== filesRequestSeq) return;
    const root = results.find((item) => item.path === "");
    if (!root || root.error) {
      throw root?.error || new Error("无法读取项目文件");
    }
    fileView.children.clear();
    fileView.errors.clear();
    for (const item of results) {
      if (item.listing) {
        fileView.children.set(item.path, item.listing);
      } else {
        fileView.errors.set(item.path, item.error?.message || "无法读取目录");
        if (item.path !== "") fileView.expanded.delete(item.path);
      }
    }
    if (state.projectDir && !fileView.children.has(state.projectDir)) {
      state.projectDir = "";
    }
    fileView.subtrees.clear();
    for (const path of Array.from(fileView.selected)) {
      const parent = path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : "";
      const listing = fileView.children.get(parent);
      if (listing && !listing.entries.some((entry) => entry.path === path)) {
        fileView.selected.delete(path);
      }
    }
    pruneExpanded();
    renderCrumbs();
    renderTree();
  }

  async function uploadTasks(tasks) {
    if (!tasks.length) return;
    let uploaded = 0;
    const failures = [];
    for (const [index, task] of tasks.entries()) {
      const file = task.file;
      const relPath = String(task.relPath || file.name);
      const segments = relPath.split("/").filter(Boolean);
      const fileName = segments.pop() || file.name;
      const targetDir = [state.projectDir, ...segments].filter(Boolean).join("/");
      try {
        if (tasks.length > 1) toast(`正在上传 ${index + 1}/${tasks.length}：${fileName}`);
        await api(
          `/api/v1/projects/${projectId}/files/upload?dir=${encodeURIComponent(targetDir)}&name=${encodeURIComponent(fileName)}`,
          { method: "POST", body: file },
        );
        uploaded += 1;
      } catch (error) {
        failures.push(`${relPath}：${error.message || "上传失败"}`);
      }
    }
    if (failures.length) {
      toast(`已上传 ${uploaded} 个，失败 ${failures.length} 个：${failures[0]}`, "error");
    } else {
      toast(`已上传 ${uploaded} 个文件`, "success");
    }
    await refreshFiles().catch((error) => toast(error.message, "error"));
  }

  async function createFolder() {
    const name = prompt("新建文件夹（可输入多级路径，如 docs/images）", "");
    if (name === null) return;
    const path = joinProjectPath(state.projectDir, name.trim());
    if (!path) return;
    try {
      await api(`/api/v1/projects/${projectId}/files/folder`, {
        method: "POST",
        body: JSON.stringify({ path }),
      });
      toast("文件夹已创建", "success");
      await refreshFiles();
    } catch (error) {
      toast(error.message || "创建失败", "error");
    }
  }

  async function createFile() {
    const name = prompt("新建文件名（不含路径）", "");
    if (name === null) return;
    const trimmed = name.trim();
    if (!trimmed) return;
    try {
      await api(
        `/api/v1/projects/${projectId}/files/upload?dir=${encodeURIComponent(state.projectDir || "")}&name=${encodeURIComponent(trimmed)}`,
        { method: "POST", body: new Blob([""], { type: "text/plain" }) },
      );
      toast("文件已创建", "success");
      await refreshFiles();
    } catch (error) {
      toast(error.message || "创建失败", "error");
    }
  }

  fileInput.addEventListener("change", async () => {
    const files = Array.from(fileInput.files || []);
    fileInput.value = "";
    if (!files.length) return;
    await uploadTasks(files.map((file) => ({ file, relPath: file.name })));
  });

  const setDropActive = (active) => dropzone.classList.toggle("dragover", active);
  ["dragenter", "dragover"].forEach((type) => {
    dropzone.addEventListener(type, (event) => {
      event.preventDefault();
      event.stopPropagation();
      setDropActive(true);
    });
  });
  dropzone.addEventListener("dragleave", (event) => {
    event.preventDefault();
    if (!dropzone.contains(event.relatedTarget)) setDropActive(false);
  });
  dropzone.addEventListener("drop", async (event) => {
    event.preventDefault();
    event.stopPropagation();
    setDropActive(false);
    try {
      const dropped = await collectDroppedItems(event.dataTransfer);
      if (!dropped.length) {
        toast("没有检测到可上传的文件", "error");
        return;
      }
      await uploadTasks(dropped);
    } catch (error) {
      toast(error.message || "上传失败", "error");
    }
  });


  const nameInput = el("input", { value: project.name, maxlength: "100", required: true });
  const descriptionInput = el("input", { value: project.description || "", maxlength: "500" });
  const infoForm = el(
    "form",
    { className: "form-grid compact" },
    el("label", {}, "项目名称", nameInput),
    el("label", {}, "项目说明", descriptionInput),
    el("button", { className: "primary small", type: "submit", text: "保存基本信息" }),
  );
  infoForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      await api(`/api/v1/projects/${projectId}`, {
        method: "PATCH",
        body: JSON.stringify({ name: nameInput.value.trim(), description: descriptionInput.value }),
      });
      toast("项目信息已保存", "success");
      await renderProjectDetail();
    } catch (error) {
      toast(error.message || "保存失败", "error");
    }
  });

  const deleteProjectButton = el("button", {
    className: "ghost small danger-text",
    type: "button",
    text: "删除项目",
    onclick: async () => {
      if (!confirm(`删除项目“${project.name}”？角色绑定、Session 记录和任务关联会一并删除（磁盘上的项目目录保留）。`)) return;
      try {
        await api(`/api/v1/projects/${projectId}`, { method: "DELETE" });
        toast("项目已删除", "success");
        await navigate("projects", { replace: true });
      } catch (error) {
        toast(error.message || "删除失败", "error");
      }
    },
  });

  const roleOptions = roles.map((role) => el("option", { value: role.id, text: role.name }));
  const bindForm = el(
    "form",
    { className: "form-grid compact" },
    el(
      "label",
      {},
      "绑定角色",
      el(
        "select",
        { name: "role_id", required: true },
        el("option", { value: "", text: roleOptions.length ? "选择角色" : "还没有角色" }),
        ...roleOptions.map((option) => option.cloneNode(true)),
      ),
    ),
    el(
      "label",
      {},
      "项目权限",
      el(
        "select",
        { name: "access" },
        el("option", { value: "read", text: "只读" }),
        el("option", { value: "write", text: "读写" }),
        el("option", { value: "operator", text: "读写 + 任务" }),
      ),
    ),
    el("label", { className: "checkbox" }, el("input", { type: "checkbox", name: "is_default" }), "设为默认项目"),
    el("button", {
      className: "secondary small",
      type: "submit",
      text: "绑定",
      disabled: roleOptions.length === 0,
    }),
  );
  bindForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(bindForm);
    try {
      await api(`/api/v1/projects/${projectId}/roles`, {
        method: "POST",
        body: JSON.stringify({
          role_id: String(data.get("role_id")),
          access: String(data.get("access") || "read"),
          is_default: data.get("is_default") === "on",
        }),
      });
      toast("角色已绑定到项目", "success");
      await renderProjectDetail();
    } catch (error) {
      toast(error.message || "绑定失败", "error");
    }
  });
  const bindingRows = bindings.map((binding) =>
    el(
      "tr",
      {},
      el("td", {}, el("strong", { text: binding.role_name })),
      el("td", {}, badge(binding.access, binding.access === "operator" ? "brand" : "neutral")),
      el("td", { text: binding.is_default ? "默认" : "—" }),
      el(
        "td",
        { className: "actions" },
        el("button", {
          className: "ghost small",
          type: "button",
          text: "解绑",
          onclick: async () => {
            if (!confirm(`从项目“${project.name}”解绑角色“${binding.role_name}”？`)) return;
            try {
              await api(`/api/v1/projects/${projectId}/roles/${binding.role_id}`, { method: "DELETE" });
              await renderProjectDetail();
            } catch (error) {
              toast(error.message || "解绑失败", "error");
            }
          },
        }),
      ),
    ),
  );
  const taskRows = tasks.map((task) =>
    el(
      "tr",
      {},
      el("td", {}, el("code", { text: shortId(task.id) })),
      el("td", { text: task.kind }),
      el("td", {}, badge(task.status, statusTone(task.status))),
      el("td", { text: task.error || (task.result ? JSON.stringify(task.result).slice(0, 160) : "—") }),
      el(
        "td",
        { className: "actions" },
        ["queued", "running"].includes(task.status)
          ? el("button", {
              className: "ghost small",
              type: "button",
              text: "取消",
              onclick: async () => {
                try {
                  await api(`/api/v1/tasks/${task.id}/cancel`, { method: "POST" });
                  await renderProjectDetail();
                } catch (error) {
                  toast(error.message || "取消失败", "error");
                }
              },
            })
          : el("span", { className: "muted", text: "—" }),
      ),
    ),
  );

  const overview = panel(
    project.name,
    project.description || "项目详情",
    el("div", { className: "actions" },
      el("button", {
        className: "secondary small",
        type: "button",
        text: "返回项目列表",
        onclick: () => navigate("projects", { replace: true }),
      }),
      el("button", {
        className: "secondary small",
        type: "button",
        text: "刷新",
        onclick: () => renderProjectDetail().catch((error) => handleError(error)),
      }),
      deleteProjectButton,
    ),
    infoForm,
  );

  const filesPanel = panel(
    "项目文件",
    "像本地文件管理器一样浏览：点击文件夹展开/折叠（也支持键盘 ←/→），不同文件类型带专属图标；勾选复选框可多选，勾选文件夹等同于选中其中全部文件，上方批量栏可一次下载、移动到或删除（移动通过文件夹树选择目标目录；批量下载会逐个文件进行，浏览器可能询问是否允许下载多个文件）。点击文件下载，行尾「操作」菜单中可下载、重命名、移动到或删除。上传、新建与拖拽上传作用于上方“当前目录”。也可在终端中使用 mkdir / touch / mv / rm 等命令。",
    el("div", { className: "files-toolbar" },
      el("button", {
        className: "file-add-button",
        type: "button",
        title: "上传文件",
        "aria-label": "上传文件",
        onclick: () => fileInput.click(),
      }, plusIcon()),
      el("button", { className: "secondary small", type: "button", text: "新建文件夹", onclick: createFolder }),
      el("button", { className: "secondary small", type: "button", text: "新建文件", onclick: createFile }),
      el("button", {
        className: "ghost small",
        type: "button",
        text: "刷新目录",
        onclick: () => refreshFiles().catch((error) => toast(error.message, "error")),
      }),
      fileInput,
    ),
    crumbs,
    dropzone,
    batchBar,
    fileHost,
  );

  const shellDevices = devices.filter((device) =>
    (device.capabilities || []).includes("shell.exec"),
  );
  const shellDeviceSelect = el(
    "select",
    { name: "device_id", required: true },
    el("option", {
      value: "",
      text: shellDevices.length ? "选择终端设备" : "没有支持 shell.exec 的终端",
    }),
    ...shellDevices.map((device) =>
      el("option", {
        value: device.id,
        text: `${device.name}${device.shared ? "（共享）" : ""}`,
      }),
    ),
  );
  const shellTaskForm = el(
    "form",
    { className: "form-grid compact" },
    el("label", {}, "终端设备", shellDeviceSelect),
    el("label", {}, "超时（秒）", el("input", {
      name: "timeout_seconds",
      type: "number",
      min: "1",
      max: "3600",
      value: "120",
    })),
    el("label", { className: "wide" }, "命令 / 脚本", el("textarea", {
      name: "command",
      required: true,
      maxlength: "20000",
      placeholder: "例如：python analyze.py --input data.csv",
    })),
    el("label", { className: "wide" }, "产出文件（每行一个，相对命令工作目录）", el("textarea", {
      name: "output_files",
      placeholder: "report.md",
    })),
    el("button", {
      className: "primary small",
      type: "submit",
      text: "派发终端脚本任务",
      disabled: shellDevices.length === 0,
    }),
  );
  shellTaskForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(shellTaskForm);
    const outputFiles = String(data.get("output_files") || "")
      .split(/\r?\n/)
      .map((item) => item.trim())
      .filter(Boolean);
    const timeoutSeconds = Number(data.get("timeout_seconds") || 120);
    try {
      await api("/api/v1/tasks", {
        method: "POST",
        headers: { "Idempotency-Key": idempotencyKey() },
        body: JSON.stringify({
          device_id: String(data.get("device_id")),
          project_id: projectId,
          kind: "shell.exec",
          payload: {
            command: String(data.get("command")),
            ...(Number.isFinite(timeoutSeconds) && timeoutSeconds > 0
              ? { timeout_seconds: timeoutSeconds }
              : {}),
            ...(outputFiles.length ? { output_files: outputFiles } : {}),
          },
        }),
      });
      toast("终端脚本任务已派发", "success");
      await renderProjectDetail();
    } catch (error) {
      toast(error.message || "派发失败", "error");
    }
  });

  const bindingsPanel = panel(
    "角色与任务",
    "一个项目可以绑定多个角色，角色在项目内按照权限范围工作。脚本任务由绑定的终端在本地执行，中枢只负责规划、排队与记录。",
    table(["角色", "权限", "默认", "操作"], bindingRows),
    bindForm,
    el("h4", { text: "项目任务" }),
    table(["任务", "类型", "状态", "结果/错误", "操作"], taskRows),
    el("h4", { text: "派发终端脚本任务（shell.exec）" }),
    el("p", {
      className: "muted",
      text: "命令在绑定终端本机执行；stdout / stderr、退出码回传任务记录，output_files 中的文件执行后上传到本项目 artifacts/<任务ID>/ 目录。",
    }),
    shellTaskForm,
  );

  els.view.replaceChildren(overview, filesPanel, bindingsPanel);
  expandAncestors(selectedDir());
  renderCrumbs();
  try {
    await refreshFiles();
  } catch (error) {
    fileHost.replaceChildren(el("div", { className: "notice", text: error.message || "无法读取项目文件" }));
  }
}

async function renderDevices() {
  const tab = groupTab("devices");
  const heading = {
    list: ["节点列表", "NODE LIST"],
    pair: ["终端绑定", "PAIR TERMINAL"],
    register: ["手动登记", "REGISTER NODE"],
  }[tab] || ["节点列表", "NODE LIST"];
  els.viewTitle.textContent = heading[0];
  els.viewKicker.textContent = heading[1];
  const devices = await api("/api/v1/devices");
  const pairingButton = el("button", {
    className: "primary",
    type: "button",
    text: "生成终端绑定码",
    onclick: async () => {
      try {
        const pairing = await api("/api/v1/devices/pairing-code", { method: "POST" });
        state.pairingCode = pairing.code;
        state.pairingExpiry = pairing.expires_at;
        await renderDevices();
      } catch (error) {
        if (error?.status === 401) await handleError(error);
        else toast(error.message, "error");
      }
    },
  });
  const pairingPanel = panel(
    "终端绑定",
    "在 DSH 终端插件中输入服务器网址和一次性绑定码；绑定码 10 分钟有效、只能使用一次。",
    el("div", { className: "actions" }, pairingButton),
    state.pairingCode
      ? el("div", { className: "notice success" },
          el("div", { text: "服务器网址：" }),
          el("code", { text: location.origin }),
          el("div", { text: "一次性绑定码：" }),
          el("strong", { className: "pairing-code", text: state.pairingCode }),
          el("p", { className: "muted", text: `有效至：${formatDate(state.pairingExpiry)}` }),
          el("div", { className: "actions" },
            el("button", { className: "secondary small", type: "button", text: "复制绑定码", onclick: () => copyText(state.pairingCode) }),
            el("button", { className: "ghost small", type: "button", text: "关闭", onclick: () => { state.pairingCode = null; renderDevices(); } }),
          ),
        )
      : null,
    el("p", { className: "muted", text: "角色本身不能生成绑定码、创建角色或登记新终端；这些操作只能由已登录的用户完成。" }),
  );
  const form = el(
    "form",
    { className: "form-grid" },
    el("label", {}, "名称", el("input", { name: "name", required: true, maxlength: "100" })),
    el("label", {}, "平台", el("input", { name: "platform", required: true, value: "linux", maxlength: "50" })),
    el("label", {}, "能力（逗号分隔）", el("input", { name: "capabilities", value: "dsh.run,shell.exec" })),
    state.me?.role === "admin"
      ? el("label", { className: "checkbox" }, el("input", { type: "checkbox", name: "shared" }), "全组共享")
      : null,
    el("button", { className: "primary", type: "submit", text: "登记设备" }),
  );
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(form);
    try {
      const created = await api("/api/v1/devices", {
        method: "POST",
        body: JSON.stringify({
          name: String(data.get("name")),
          platform: String(data.get("platform")),
          capabilities: String(data.get("capabilities") || "")
            .split(",")
            .map((item) => item.trim())
            .filter(Boolean),
          shared: data.get("shared") === "on",
        }),
      });
      state.newDeviceKey = created.device_key;
      await renderDevices();
    } catch (error) {
      await handleError(error);
    }
  });

  const rows = devices.map((device) =>
    el(
      "tr",
      {},
      el("td", {}, el("strong", { text: device.name }), el("br"), el("small", { text: shortId(device.id) })),
      el("td", { text: device.platform }),
      el("td", { text: (device.capabilities || []).join(", ") || "—" }),
      el("td", {}, device.shared ? badge("共享", "brand") : badge("私有", "neutral")),
      el("td", { text: device.last_seen_at ? formatDate(device.last_seen_at) : "从未连接" }),
      el("td", { className: "actions" }, el("button", {
        className: "danger small",
        type: "button",
        text: "撤销",
        onclick: async () => {
          if (!window.confirm(`确认撤销设备“${device.name}”？`)) return;
          try {
            await api(`/api/v1/devices/${device.id}/revoke`, { method: "POST" });
            toast("设备已撤销", "success");
            await renderDevices();
          } catch (error) {
            await handleError(error);
          }
        },
      })),
    ),
  );

  if (tab === "pair") {
    els.view.replaceChildren(pairingPanel);
    return;
  }
  if (tab === "register") {
    const parts = [
      panel("手动登记节点", "高级方式：直接创建长期设备密钥；普通终端应优先使用一次性绑定码。", form),
    ];
    if (state.newDeviceKey) {
      parts.push(
        el(
          "div",
          { className: "notice" },
          el("strong", { text: "新设备密钥（只显示一次）：" }),
          el("br"),
          el("code", { text: state.newDeviceKey }),
          el("div", { className: "actions" },
            el("button", { className: "secondary small", type: "button", text: "复制", onclick: () => copyText(state.newDeviceKey) }),
            el("button", { className: "ghost small", type: "button", text: "我已保存", onclick: () => { state.newDeviceKey = null; renderDevices(); } }),
          ),
        ),
      );
    }
    els.view.replaceChildren(...parts);
    return;
  }
  els.view.replaceChildren(panel("节点列表", null, table(["名称", "平台", "能力", "可见性", "最后连接", "操作"], rows)));
}

async function renderTasks() {
  const tab = groupTab("tasks");
  els.viewTitle.textContent = tab === "dispatch" ? "派发任务" : "任务列表";
  els.viewKicker.textContent = tab === "dispatch" ? "DISPATCH TASKS" : "TASK LIST";
  const [tasks, devices, projects] = await Promise.all([
    api("/api/v1/tasks"),
    api("/api/v1/devices"),
    api("/api/v1/projects"),
  ]);
  const usable = devices.filter((device) => (device.capabilities || []).includes("dsh.run"));
  const deviceSelect = el(
    "select",
    { name: "device_id", required: true },
    el("option", { value: "", text: usable.length ? "选择设备" : "没有支持 dsh.run 的设备" }),
    ...usable.map((device) => el("option", { value: device.id, text: `${device.name}${device.shared ? "（共享）" : ""}` })),
  );
  const form = el(
    "form",
    { className: "form-grid" },
    el("label", {}, "目标设备", deviceSelect),
    el("label", { className: "wide" }, "任务内容", el("textarea", { name: "prompt", required: true, maxlength: "100000" })),
    el("button", { className: "primary", type: "submit", text: "派发 dsh.run", disabled: usable.length === 0 }),
  );
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(form);
    try {
      await api("/api/v1/tasks", {
        method: "POST",
        headers: { "Idempotency-Key": idempotencyKey() },
        body: JSON.stringify({
          device_id: String(data.get("device_id")),
          kind: "dsh.run",
          payload: { prompt: String(data.get("prompt")) },
        }),
      });
      toast("任务已派发", "success");
      setGroupTab("tasks", "list");
      await navigate("tasks", { replace: true });
    } catch (error) {
      await handleError(error);
    }
  });

  const shellDevices = devices.filter((device) =>
    (device.capabilities || []).includes("shell.exec"),
  );
  const shellDeviceSelect = el(
    "select",
    { name: "device_id", required: true },
    el("option", {
      value: "",
      text: shellDevices.length ? "选择终端设备" : "没有支持 shell.exec 的终端",
    }),
    ...shellDevices.map((device) =>
      el("option", {
        value: device.id,
        text: `${device.name}${device.shared ? "（共享）" : ""}`,
      }),
    ),
  );
  const shellProjectSelect = el(
    "select",
    { name: "project_id" },
    el("option", { value: "", text: "不关联项目（不接收产出文件）" }),
    ...projects.map((project) => el("option", { value: project.id, text: project.name })),
  );
  const shellForm = el(
    "form",
    { className: "form-grid" },
    el("label", {}, "目标终端（shell.exec）", shellDeviceSelect),
    el("label", {}, "关联项目", shellProjectSelect),
    el("label", {}, "超时（秒）", el("input", {
      name: "timeout_seconds",
      type: "number",
      min: "1",
      max: "3600",
      value: "120",
    })),
    el("label", { className: "wide" }, "命令 / 脚本", el("textarea", {
      name: "command",
      required: true,
      maxlength: "20000",
      placeholder: "在终端本机工作目录执行，例如：python analyze.py",
    })),
    el("label", { className: "wide" }, "产出文件（每行一个，相对命令工作目录，上传到关联项目的 artifacts/<任务ID>/）", el("textarea", {
      name: "output_files",
      placeholder: "report.md",
    })),
    el("button", {
      className: "primary",
      type: "submit",
      text: "派发 shell.exec",
      disabled: shellDevices.length === 0,
    }),
  );
  shellForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(shellForm);
    const outputFiles = String(data.get("output_files") || "")
      .split(/\r?\n/)
      .map((item) => item.trim())
      .filter(Boolean);
    const timeoutSeconds = Number(data.get("timeout_seconds") || 120);
    const projectId = String(data.get("project_id") || "");
    try {
      await api("/api/v1/tasks", {
        method: "POST",
        headers: { "Idempotency-Key": idempotencyKey() },
        body: JSON.stringify({
          device_id: String(data.get("device_id")),
          ...(projectId ? { project_id: projectId } : {}),
          kind: "shell.exec",
          payload: {
            command: String(data.get("command")),
            ...(Number.isFinite(timeoutSeconds) && timeoutSeconds > 0
              ? { timeout_seconds: timeoutSeconds }
              : {}),
            ...(outputFiles.length ? { output_files: outputFiles } : {}),
          },
        }),
      });
      toast("终端脚本任务已派发", "success");
      setGroupTab("tasks", "list");
      await navigate("tasks", { replace: true });
    } catch (error) {
      await handleError(error);
    }
  });

  const summary = el("p", { className: "muted", text: "正在加载任务…" });
  const listHost = el("div", {});
  const detailHost = el("div", { className: "stack" });
  const showTaskDetail = async (taskId) => {
    try {
      const task = await api(`/api/v1/tasks/${taskId}`);
      const prompt = typeof task.payload?.prompt === "string" ? task.payload.prompt : JSON.stringify(task.payload || {}, null, 2);
      const result = task.result && typeof task.result === "object" ? task.result : {};
      const isShellResult =
        task.kind === "shell.exec" ||
        "stdout" in result ||
        "stderr" in result ||
        "exit_code" in result;
      const resultNodes = [el("h4", { text: "结果 / 错误" })];
      if (isShellResult && (task.result || task.error)) {
        const meta = [];
        if ("exit_code" in result) {
          meta.push(`退出码：${result.exit_code === null || result.exit_code === undefined ? "—" : result.exit_code}`);
        }
        if (result.timed_out) meta.push("已超时");
        if (typeof result.duration_ms === "number") meta.push(`终端耗时：${result.duration_ms} ms`);
        if (Array.isArray(result.artifacts) && result.artifacts.length) {
          meta.push(`产出文件：${result.artifacts.map((item) => item.path || item.name).join("、")}`);
        }
        if (meta.length) resultNodes.push(el("p", { className: "muted", text: meta.join(" · ") }));
        if (task.error) resultNodes.push(el("pre", { className: "chunk-text", text: `错误：${task.error}` }));
        resultNodes.push(el("h4", { text: "标准输出（stdout）" }));
        resultNodes.push(el("pre", {
          className: "chunk-text",
          text: typeof result.stdout === "string" && result.stdout ? result.stdout : "（空）",
        }));
        resultNodes.push(el("h4", { text: "标准错误（stderr）" }));
        resultNodes.push(el("pre", {
          className: "chunk-text",
          text: typeof result.stderr === "string" && result.stderr ? result.stderr : "（空）",
        }));
        if (Array.isArray(result.artifact_errors) && result.artifact_errors.length) {
          resultNodes.push(el("pre", {
            className: "chunk-text",
            text: `产出文件回传问题：\n${result.artifact_errors.join("\n")}`,
          }));
        }
      } else {
        const resultText = task.result ? JSON.stringify(task.result, null, 2) : task.error || "暂无结果";
        resultNodes.push(el("pre", { className: "chunk-text", text: resultText }));
      }
      clear(detailHost);
      detailHost.append(
        panel(
          `任务详情 ${shortId(task.id)}`,
          `${task.kind} · 创建于 ${formatDate(task.created_at)}`,
          el(
            "div",
            { className: "actions" },
            badge(task.status, statusTone(task.status)),
            el("span", { className: "muted", text: `耗时 ${taskDuration(task)}` }),
          ),
          el("h4", { text: "任务内容" }),
          el("pre", { className: "chunk-text", text: prompt }),
          ...resultNodes,
          el(
            "div",
            { className: "actions" },
            el("button", { className: "secondary small", type: "button", text: "刷新详情", onclick: () => showTaskDetail(task.id) }),
            ["queued", "running"].includes(task.status)
              ? el("button", {
                  className: "danger small",
                  type: "button",
                  text: "取消任务",
                  onclick: async () => {
                    try {
                      await api(`/api/v1/tasks/${task.id}/cancel`, { method: "POST" });
                      toast("任务已取消", "success");
                      await renderTasks();
                      await refreshActiveTaskBadge();
                    } catch (error) {
                      if (error?.status === 401) await handleError(error);
                      else toast(error.message, "error");
                    }
                  },
                })
              : null,
            el("button", { className: "ghost small", type: "button", text: "收起", onclick: () => clear(detailHost) }),
          ),
        ),
      );
    } catch (error) {
      if (error?.status === 401) await handleError(error);
      else toast(error.message, "error");
    }
  };
  const drawRows = (items) => {
    const counts = items.reduce((acc, item) => {
      acc[item.status] = (acc[item.status] || 0) + 1;
      return acc;
    }, {});
    const statusText = Object.entries(counts).map(([status, count]) => `${status} ${count}`).join(" · ");
    summary.textContent = `共 ${items.length} 个任务${statusText ? ` · ${statusText}` : ""}`;
    const active = items.filter((task) => ["queued", "running"].includes(task.status)).length;
    if (active !== state.activeTasks) {
      state.activeTasks = active;
      buildNav();
    }
    const rows = items.map((task) =>
      el("tr", {},
        el("td", {}, el("code", { text: shortId(task.id) })),
        el("td", { text: task.kind }),
        el("td", {}, badge(task.status, statusTone(task.status))),
        el("td", { text: formatDate(task.created_at) }),
        el("td", { text: taskDuration(task) }),
        el("td", { text: task.error || (task.result ? JSON.stringify(task.result).slice(0, 160) : "—") }),
        el("td", { className: "actions" }, el("button", {
          className: "secondary small",
          type: "button",
          text: "详情",
          onclick: () => showTaskDetail(task.id),
        })),
      ),
    );
    listHost.replaceChildren(table(["任务", "类型", "状态", "创建时间", "耗时", "结果/错误", "操作"], rows));
  };
  const scheduleRefresh = (items) => {
    if (state.taskTimer) {
      clearTimeout(state.taskTimer);
      state.taskTimer = null;
    }
    if (!items.some((task) => ["queued", "running"].includes(task.status))) return;
    state.taskTimer = setTimeout(async () => {
      state.taskTimer = null;
      if (state.view !== "tasks" || groupTab("tasks") !== "list") return;
      try {
        const fresh = await api("/api/v1/tasks");
        if (state.view !== "tasks" || groupTab("tasks") !== "list") return;
        drawRows(fresh);
        scheduleRefresh(fresh);
      } catch (error) {
        if (error?.status !== 401) scheduleRefresh(items);
      }
    }, 5000);
  };

  const dispatchPanels = [
    panel("派发任务（dsh.run）", "任务会交给已登记的设备或共享服务器 worker；中枢不会直接执行。", form),
    panel(
      "派发终端脚本任务（shell.exec）",
      "中枢只负责规划、排队与记录：绑定了 shell.exec 能力的终端设备领取任务后在本地执行，把 stdout / stderr、退出码和产出文件回传中枢。",
      shellForm,
    ),
  ];
  if (tab === "dispatch") {
    els.view.replaceChildren(...dispatchPanels);
    return;
  }
  drawRows(tasks);
  scheduleRefresh(tasks);
  els.view.replaceChildren(
    panel("任务列表", "排队或运行中的任务每 5 秒自动刷新耗时与状态；导航栏「自动化任务」会显示全站活动任务数，点击详情可查看完整内容与结果。", summary, listHost, detailHost),
  );
}

async function renderAdminUsers() {
  const tab = groupTab("admin-users");
  const heading = {
    members: ["成员列表", "MEMBERS"],
    create: ["创建成员", "CREATE MEMBER"],
    invite: ["邀请注册", "INVITE MEMBERS"],
  }[tab] || ["成员列表", "MEMBERS"];
  els.viewTitle.textContent = heading[0];
  els.viewKicker.textContent = heading[1];
  const [users, invites, notificationSettings] = await Promise.all([
    api("/api/v1/admin/users"),
    api("/api/v1/admin/invites"),
    api("/api/v1/admin/notifications/settings").catch(() => null),
  ]);
  const linkCandidates = notificationSettings?.link_candidates || [];
  const publicBase = (notificationSettings?.public_base_url || "").replace(/\/+$/, "");
  const candidateUrls = linkCandidates.map((item) => item.url);
  if (state.linkBase && !state.linkBaseCustom && !candidateUrls.includes(state.linkBase)) {
    state.linkBase = null;
  }
  const activeBase = (
    (state.linkBase && (state.linkBaseCustom || candidateUrls.includes(state.linkBase)) ? state.linkBase : "") ||
    publicBase ||
    linkCandidates.find((item) => item.kind === "request")?.url ||
    location.origin
  ).replace(/\/+$/, "");
  const baseOptions = linkCandidates.map((candidate) =>
    el("option", { value: candidate.url, text: `${candidate.label} · ${candidate.url}` }),
  );
  if (!candidateUrls.includes(activeBase)) {
    baseOptions.push(el("option", { value: activeBase, text: `自定义 · ${activeBase}` }));
  }
  const baseSelect = el(
    "select",
    {
      "aria-label": "链接访问基址",
      onchange: async (event) => {
        const value = event.currentTarget.value;
        state.linkBase = value;
        state.linkBaseCustom = !candidateUrls.includes(value);
        await renderAdminUsers();
      },
    },
    ...baseOptions,
  );
  baseSelect.value = activeBase;
  const customBaseInput = el("input", {
    value: state.linkBaseCustom ? activeBase : "",
    placeholder: "http://192.168.1.10:8787",
    "aria-label": "自定义链接基址",
    onchange: async (event) => {
      const value = event.currentTarget.value.trim().replace(/\/+$/, "");
      if (value) {
        state.linkBase = value;
        state.linkBaseCustom = true;
      } else {
        state.linkBase = null;
        state.linkBaseCustom = false;
      }
      await renderAdminUsers();
    },
  });
  const linkBaseForm = el(
    "div",
    { className: "form-grid" },
    el("label", {}, "链接访问基址（生成链接与转发用）", baseSelect),
    el("label", {}, "自定义基址", customBaseInput),
  );
  const linkBaseNote = el("p", {
    className: "notice",
    text: publicBase
      ? `公网域名已通过回源验证：${publicBase}；邮件与默认链接均以它为基础。`
      : "未配置公网域名：可按组网方式选择当前访问地址、本机回环、局域网地址或自定义基址生成链接，由管理员自行转发。",
  });
  const createForm = el(
    "form",
    { className: "form-grid" },
    el("label", {}, "用户名", el("input", { name: "username", required: true, pattern: "[a-zA-Z0-9_.\\-]{3,64}" })),
    el("label", {}, "显示名称", el("input", { name: "display_name", required: true, maxlength: "100" })),
    el("label", {}, "邮箱（可选）", el("input", { name: "email", type: "email" })),
    el("label", {}, "初始密码", el("input", { name: "password", type: "password", required: true, minlength: "12" })),
    el("button", { className: "primary", type: "submit", text: "创建成员" }),
  );
  createForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(createForm);
    try {
      await api("/api/v1/users", {
        method: "POST",
        body: JSON.stringify({
          username: String(data.get("username")),
          display_name: String(data.get("display_name")),
          email: String(data.get("email") || "").trim() || null,
          password: String(data.get("password")),
        }),
      });
      toast("用户已创建", "success");
      setGroupTab("admin-users", "members");
      await navigate("admin-users", { replace: true });
    } catch (error) {
      await handleError(error);
    }
  });

  const inviteForm = el(
    "form",
    { className: "form-grid" },
    el("label", {}, "受邀邮箱", el("input", { name: "email", type: "email", required: true })),
    el("label", {}, "有效期（小时）", el("input", { name: "expires_hours", type: "number", min: "1", max: "720", value: "72", required: true })),
    el("button", { className: "primary", type: "submit", text: "生成注册邀请" }),
  );
  inviteForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(inviteForm);
    try {
      const invite = await api("/api/v1/admin/invites", {
        method: "POST",
        body: JSON.stringify({
          email: String(data.get("email")),
          expires_hours: Number(data.get("expires_hours")),
        }),
      });
      state.inviteLink = `${activeBase}${invite.invite_path}`;
      state.inviteEmailSent = Boolean(invite.email_sent);
      state.recoveryLink = null;
      await renderAdminUsers();
    } catch (error) {
      await handleError(error);
    }
  });

  const rows = users.map((user) => {
    const input = el("input", {
      value: "",
      placeholder: user.dsh_web_configured ? "重新绑定工作区（原地址不显示）" : "绑定 DSH 公开入口 URL（不含令牌）",
      "aria-label": `${user.username} 的 DSH Web 重新绑定地址`,
    });
    return el(
      "tr",
      {},
      el(
        "td",
        {},
        el("strong", { text: user.display_name }),
        el("br"),
        el("small", { text: user.username }),
        el("br"),
        el("small", { text: user.email || "未绑定邮箱" }),
      ),
      el("td", {}, badge(user.role === "admin" ? "管理员" : "成员", user.role === "admin" ? "brand" : "neutral")),
      el("td", {}, badge(user.account_state || "active", user.account_state === "active" || !user.account_state ? "success" : "warning")),
      el("td", { className: "url-cell" },
        badge(user.dsh_web_configured ? "已绑定" : "未绑定", user.dsh_web_configured ? "success" : "warning"),
        input,
      ),
      el(
        "td",
        { className: "actions" },
        el("button", {
          className: "secondary small",
          type: "button",
          text: "重新绑定",
          onclick: async () => {
            if (!input.value.trim()) {
              toast("请输入新的 DSH 公开入口 URL", "error");
              return;
            }
            try {
              await api(`/api/v1/admin/users/${user.id}/dsh-web`, {
                method: "PATCH",
                body: JSON.stringify({ url: input.value.trim() }),
              });
              toast("DSH 工作区入口已重新绑定", "success");
              await renderAdminUsers();
            } catch (error) {
              await handleError(error);
            }
          },
        }),
        el("button", {
          className: "ghost small",
          type: "button",
          text: user.email ? "修改邮箱" : "绑定邮箱",
          onclick: async () => {
            const email = window.prompt("输入用户邮箱", user.email || "");
            if (!email || !email.trim()) return;
            try {
              await api(`/api/v1/admin/users/${user.id}/email`, {
                method: "PATCH",
                body: JSON.stringify({ email: email.trim() }),
              });
              toast("邮箱已保存", "success");
              await renderAdminUsers();
            } catch (error) {
              await handleError(error);
            }
          },
        }),
        el("button", {
          className: "danger small",
          type: "button",
          text: "生成恢复链接",
          onclick: async () => {
            try {
              const recovery = await api(`/api/v1/admin/users/${user.id}/password-reset`, {
                method: "POST",
              });
              state.recoveryLink = `${activeBase}${recovery.reset_path}`;
              state.inviteLink = null;
              await renderAdminUsers();
            } catch (error) {
              await handleError(error);
            }
          },
        }),
      ),
    );
  });

  const inviteRows = invites.map((invite) => {
    const expired = !invite.used_at && new Date(invite.expires_at).getTime() <= Date.now();
    return el(
      "tr",
      {},
      el("td", { text: invite.email }),
      el("td", {}, badge(invite.role === "admin" ? "管理员" : "成员", invite.role === "admin" ? "brand" : "neutral")),
      el("td", { text: formatDate(invite.expires_at) }),
      el("td", {}, invite.used_at ? badge("已使用", "success") : expired ? badge("已过期", "danger") : badge("待使用", "warning")),
      el("td", { text: formatDate(invite.created_at) }),
    );
  });

  const createPanel = panel("创建成员", "管理员可直接创建成员账号；注册用户也可通过一次性邀请自行设置密码。管理员唯一，不能在此创建第二个管理员。", createForm);
  const invitePanel = panel(
    "邀请注册",
    "邀请绑定邮箱且只能使用一次。配置 SMTP 后会自动发送，否则复制下方完整链接交给用户。DSH 启动 URL 含凭据，保存后不再向管理员回显。",
    linkBaseNote,
    linkBaseForm,
    inviteForm,
    state.inviteLink
      ? el(
          "div",
          { className: "notice success" },
          el("strong", { text: state.inviteEmailSent ? "邀请已发送：" : "邀请链接（只显示一次）：" }),
          el("br"),
          el("code", { text: state.inviteLink }),
          el("div", { className: "actions" },
            el("button", { className: "secondary small", type: "button", text: "复制", onclick: () => copyText(state.inviteLink) }),
            el("button", { className: "ghost small", type: "button", text: "关闭", onclick: () => { state.inviteLink = null; renderAdminUsers(); } }),
          ),
        )
      : null,
    table(["邮箱", "角色", "过期时间", "状态", "创建时间"], inviteRows),
  );
  const membersPanel = panel(
    "用户与独立 DSH Web",
    "每个用户必须对应独立 DSH 实例。将实例启动时打印的带 token 地址保存到此处，用户登录后即可打开自己的工作区与原生插件商店。",
    table(["用户", "角色", "账号状态", "DSH Web 入口", "操作"], rows),
  );
  clear(els.view);
  if (tab === "create") {
    els.view.append(createPanel);
    return;
  }
  if (tab === "invite") {
    els.view.append(invitePanel);
    return;
  }
  els.view.append(membersPanel);
  if (state.recoveryLink) {
    els.view.append(
      el(
        "div",
        { className: "notice success" },
        el("strong", { text: "一次性密码恢复链接（30 分钟内有效）：" }),
        el("br"),
        el("code", { text: state.recoveryLink }),
        el("div", { className: "actions" },
          el("button", { className: "secondary small", type: "button", text: "复制", onclick: () => copyText(state.recoveryLink) }),
          el("button", { className: "ghost small", type: "button", text: "关闭", onclick: () => { state.recoveryLink = null; renderAdminUsers(); } }),
        ),
      ),
    );
  }
  els.view.append(el("div", { className: "notice", text: "DSH Web 是单用户令牌认证，不能把同一个地址分配给多个账号；共享会破坏工作区和插件权限隔离。" }));
}

async function renderAdminModel() {
  const info = await api("/api/v1/admin/model-default");
  const sourceLabel = { database: "SicFAN 配置", environment: "环境变量", none: "未配置" }[info.source];
  const sourceTone = info.source === "database" ? "success" : info.source === "environment" ? "brand" : "warning";
  const form = el(
    "form",
    { className: "form-grid" },
    el("label", {},
      "默认 API Key",
      el("input", {
        name: "api_key",
        type: "password",
        minlength: "20",
        maxlength: "512",
        autocomplete: "off",
        spellcheck: "false",
        placeholder: info.key_configured ? "已配置，留空保持不变" : "sk-…",
      }),
    ),
    el("label", {},
      "默认接口 Base URL",
      el("input", {
        name: "base_url",
        type: "url",
        required: true,
        maxlength: "500",
        value: info.base_url,
        placeholder: "https://api.deepseek.com",
      }),
    ),
    el("button", { className: "primary", type: "submit", text: "保存默认方案" }),
  );
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(form);
    const apiKey = String(data.get("api_key") || "").trim();
    try {
      await api("/api/v1/admin/model-default", {
        method: "PUT",
        body: JSON.stringify({
          base_url: String(data.get("base_url") || ""),
          ...(apiKey ? { api_key: apiKey } : {}),
        }),
      });
      form.reset();
      toast("默认模型方案已保存", "success");
      await renderAdminModel();
    } catch (error) {
      if (error?.status === 401) await handleError(error);
      else toast(error.message, "error");
    }
  });

  const clearButton = info.source === "database"
    ? el("button", {
        className: "secondary small",
        type: "button",
        text: "清除默认 Key",
        onclick: async () => {
          if (!confirm("清除后会回退到环境变量中的 DEEPSEEK_API_KEY（如果存在），继续？")) return;
          try {
            await api("/api/v1/admin/model-default", {
              method: "PUT",
              body: JSON.stringify({ base_url: info.base_url, clear_key: true }),
            });
            toast("默认 Key 已清除", "success");
            await renderAdminModel();
          } catch (error) {
            if (error?.status === 401) await handleError(error);
            else toast(error.message, "error");
          }
        },
      })
    : null;

  els.view.replaceChildren(
    panel(
      "默认模型方案",
      "未设置个人 Key 的用户会使用这里的默认方案。",
      el("div", { className: "credential-status" },
        el("div", {},
          el("strong", { text: info.key_configured ? "默认方案已配置" : "默认方案未配置" }),
          el("p", { className: "muted", text: `接口：${info.base_url}` }),
        ),
        el("div", { className: "actions" },
          el("span", { className: `badge ${sourceTone}`, text: sourceLabel }),
          clearButton,
        ),
      ),
      form,
      el("p", { className: "muted" },
        "Key 加密后保存在 SicFAN 数据库，不会在页面回显。修改默认 Key、接口后，需要重启对应的 DSH 实例；个人 Key 仍然热加载并优先于默认方案。",
      ),
    ),
    panel(
      "生效规则",
      null,
      el("ol", { className: "steps" },
        el("li", { text: "用户保存自己的 Key：使用个人方案，立即生效。" }),
        el("li", { text: "用户没有个人 Key：使用这里的默认方案。" }),
        el("li", { text: "用户移除个人 Key：自动回退到默认方案。" }),
      ),
    ),
  );
}

async function renderAdminLifecycle() {
  const tab = groupTab("admin-lifecycle");
  const heading = {
    status: ["生命周期状态", "LIFECYCLE STATUS"],
    takeover: ["新管理员接管", "ADMIN TAKEOVER"],
    danger: ["危险操作", "DANGER ZONE"],
  }[tab] || ["生命周期状态", "LIFECYCLE STATUS"];
  els.viewTitle.textContent = heading[0];
  els.viewKicker.textContent = heading[1];
  const [preview, frozenUsers] = await Promise.all([
    api("/api/v1/admin/lifecycle/preview"),
    api("/api/v1/admin/lifecycle/users"),
  ]);
  const dangerForm = el(
    "form",
    { className: "form-grid" },
    el("label", {}, "当前管理员密码", el("input", { name: "password", type: "password", required: true, autocomplete: "current-password" })),
    el("label", {}, "输入 DELETE ADMIN", el("input", { name: "confirmation", required: true, placeholder: "DELETE ADMIN", autocomplete: "off" })),
    el("label", {}, "用户数据处理",
      el("select", { name: "retention_mode" },
        el("option", { value: "retain", text: "保留用户数据，等待新管理员接管" }),
        el("option", { value: "purge", text: "不保留，通知送达后 72 小时清理" }),
      ),
    ),
    el("button", { className: "danger", type: "submit", text: "注销管理员" }),
  );
  dangerForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!confirm("管理员注销不可撤销。管理数据会立即清理；选择不保留时，用户数据将在通知送达 72 小时后删除。继续？")) return;
    const data = new FormData(dangerForm);
    try {
      await api("/api/v1/admin/lifecycle/delete-admin", {
        method: "POST",
        body: JSON.stringify({
          password: String(data.get("password")),
          confirmation: String(data.get("confirmation")),
          retention_mode: String(data.get("retention_mode")),
        }),
      });
      clearSession();
      toast("管理员已注销，正在切换到初始化状态", "success");
      setTimeout(() => location.reload(), 500);
    } catch (error) {
      if (error?.status === 401) await handleError(error);
      else toast(error.message, "error");
    }
  });

  const selected = new Set();
  const rows = frozenUsers.map((user) => {
    const checkbox = el("input", {
      type: "checkbox",
      onchange: () => {
        if (checkbox.checked) selected.add(user.id);
        else selected.delete(user.id);
      },
      "aria-label": `选择 ${user.username}`,
    });
    return el("tr", {},
      el("td", {}, checkbox),
      el("td", {}, el("strong", { text: user.display_name }), el("br"), el("small", { text: user.username })),
      el("td", {}, badge(user.account_state, "warning")),
      el("td", { text: formatDate(user.created_at) }),
    );
  });
  const takeoverButton = el("button", {
    className: "primary",
    type: "button",
    text: "向选中用户发起接管申请",
    disabled: frozenUsers.length === 0,
    onclick: async () => {
      if (!selected.size) {
        toast("请先选择用户", "error");
        return;
      }
      try {
        await api("/api/v1/admin/lifecycle/takeover", {
          method: "POST",
          body: JSON.stringify({ user_ids: [...selected] }),
        });
        toast("接管申请已创建", "success");
        await renderAdminLifecycle();
      } catch (error) {
        if (error?.status === 401) await handleError(error);
        else toast(error.message, "error");
      }
    },
  });

  const statusPanel = panel(
    "生命周期状态",
    "管理员注销会立即注销当前管理员；不保留用户数据时必须先通知，通知送达后才开始 72 小时倒计时。",
    el("div", { className: "metric-grid" },
      metric("系统状态", preview.state, "当前生命周期"),
      metric("成员", preview.members, "全部成员"),
      metric("冻结成员", preview.frozen_members, "等待接管或导出"),
    ),
  );
  const takeoverPanel = panel(
    "新管理员接管",
    "接管只获得账号治理权，不能读取用户会话、文件或 Key。拒绝接管后用户长期冻结。",
    table(["选择", "用户", "状态", "创建时间"], rows),
    el("div", { className: "actions" }, takeoverButton),
  );
  const dangerPanel = panel(
    "危险操作",
    "注销唯一管理员会把系统切回无管理员状态。管理数据立即清理。",
    dangerForm,
    el("p", { className: "notice", text: "保留用户数据：进入 DORMANT，用户冻结，等待新管理员接管。不保留用户数据：进入 PURGE_GRACE；用户必须先在网页或 API 查看通知，才开始 72 小时倒计时。" }),
  );
  els.view.replaceChildren(
    tab === "takeover" ? takeoverPanel : tab === "danger" ? dangerPanel : statusPanel,
  );
}

const NOTIFICATION_KIND_LABELS = {
  invite: "注册邀请",
  password_reset: "密码重置",
  lifecycle: "账号生命周期",
  system: "系统配置",
};
const EMAIL_STATUS_META = {
  sent: ["已发送", "success"],
  failed: ["发送失败", "danger"],
  skipped: ["未发送", "warning"],
  info: ["站内通知", "brand"],
};

async function renderNotifications() {
  const data = await api("/api/v1/notifications?limit=200");
  const isAdmin = state.me?.role === "admin";
  const settings = isAdmin ? await api("/api/v1/admin/notifications/settings") : null;
  const parts = [];
  // 消息卡片：原顶部「通知」抽屉并入通知中心，统一在这里查看与标记已读。
  const cardListHost = el("div", { className: "cards-list" });
  const cardSummary = el("span", { className: "muted", text: "正在加载消息卡片…" });
  const readAllCardsBtn = el("button", {
    className: "secondary small",
    type: "button",
    text: "全部标为已读",
    disabled: true,
    onclick: async () => {
      readAllCardsBtn.disabled = true;
      try {
        const result = await api("/api/v1/cards/read-all", { method: "POST" });
        toast(`已标为已读 ${result.updated || 0} 条`, "success");
        await refreshCardsPanel();
      } catch (error) {
        toast(error.message || "操作失败", "error");
        readAllCardsBtn.disabled = false;
      }
    },
  });
  async function refreshCardsPanel() {
    try {
      const cards = await api("/api/v1/cards");
      const unread = cards.unread || 0;
      if (unread !== state.cardsUnread) {
        state.cardsUnread = unread;
        buildNav();
      }
      cardSummary.textContent = cards.items.length
        ? `共 ${cards.items.length} 条卡片 · 未读 ${unread} 条`
        : "暂无消息卡片";
      readAllCardsBtn.disabled = unread <= 0;
      cardListHost.replaceChildren(
        ...(cards.items.length
          ? cards.items.map((card) => cardItemElement(card, refreshCardsPanel))
          : [empty("暂无消息卡片")]),
      );
    } catch (error) {
      cardSummary.textContent = "消息卡片加载失败";
      readAllCardsBtn.disabled = true;
      cardListHost.replaceChildren(el("p", { className: "error", text: error.message || "加载失败" }));
    }
  }
  parts.push(
    panel(
      "消息卡片",
      "跨端同步的任务、导出与系统状态卡片（非聊天窗口）；未读数量同时显示在左侧「通知中心」菜单上。",
      el("div", { className: "cards-toolbar" }, cardSummary, readAllCardsBtn),
      cardListHost,
    ),
  );
  await refreshCardsPanel();
  if (settings) {
    const smtp = settings.smtp;
    const modeLabel = smtp.ssl ? "SSL/TLS" : smtp.starttls ? "STARTTLS" : "明文";
    const smtpStatus = smtp.configured
      ? `${smtp.source === "database" ? "控制台配置" : "环境变量配置"} · ${smtp.host}:${smtp.port} · 发件人 ${smtp.from_addr} · 账号 ${smtp.username} · ${modeLabel}${smtp.verified_at ? ` · 验证于 ${formatDate(smtp.verified_at)}` : ""}`
      : "未配置 SMTP：通知仅记录为未发送，无法投递邮件。";
    const smtpForm = el(
      "form",
      { className: "form-grid" },
      el("label", {}, "SMTP 主机", el("input", { name: "smtp_host", required: true, value: smtp.host || "", placeholder: "smtp.qq.com" })),
      el("label", {}, "端口", el("input", { name: "smtp_port", type: "number", min: "1", max: "65535", required: true, value: String(smtp.port || 587) })),
      el("label", {}, "SMTP 账号", el("input", { name: "smtp_username", type: "email", required: true, value: smtp.username || "" })),
      el("label", {}, "SMTP 授权码", el("input", { name: "smtp_password", type: "password", autocomplete: "off", placeholder: smtp.password_configured ? "已配置，留空保持不变" : "邮箱 SMTP 授权码" })),
      el("label", {}, "发件人邮箱", el("input", { name: "smtp_from", type: "email", required: true, value: smtp.from_addr || "" })),
      el("label", { className: "checkbox" }, el("input", { name: "smtp_starttls", type: "checkbox", checked: smtp.starttls !== false }), "STARTTLS"),
      el("label", { className: "checkbox" }, el("input", { name: "smtp_ssl", type: "checkbox", checked: Boolean(smtp.ssl) }), "SSL/TLS"),
      el("button", { className: "primary", type: "submit", text: "验证并保存 SMTP" }),
    );
    smtpForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const fd = new FormData(smtpForm);
      const password = String(fd.get("smtp_password") || "");
      const ssl = smtpForm.querySelector("input[name=smtp_ssl]").checked;
      const starttls = !ssl && smtpForm.querySelector("input[name=smtp_starttls]").checked;
      const button = smtpForm.querySelector("button[type=submit]");
      button.disabled = true;
      try {
        await api("/api/v1/admin/notifications/smtp", {
          method: "PUT",
          body: JSON.stringify({
            smtp_host: String(fd.get("smtp_host") || "").trim(),
            smtp_port: Number(fd.get("smtp_port") || 587),
            smtp_username: String(fd.get("smtp_username") || "").trim(),
            smtp_password: password ? password : null,
            smtp_from: String(fd.get("smtp_from") || "").trim(),
            smtp_starttls: starttls,
            smtp_ssl: ssl,
          }),
        });
        toast("SMTP 已通过连接验证并保存", "success");
        await renderNotifications();
      } catch (error) {
        toast(error.message || "SMTP 验证失败", "error");
      } finally {
        button.disabled = false;
      }
    });

    const domainValue = settings.public_base_url || "";
    const domainForm = el(
      "div",
      { className: "form-grid" },
      el(
        "label",
        { className: "wide" },
        "公网域名 / 基址",
        el("input", { name: "public_base_url", type: "url", value: domainValue, placeholder: "https://hub.example.com" }),
      ),
      el("button", { className: "primary", type: "button", text: "验证并保存域名" }),
      el("button", { className: "ghost", type: "button", text: "清除公网域名", disabled: !domainValue }),
    );
    const domainInput = domainForm.querySelector("input[name=public_base_url]");
    const saveDomainButton = domainForm.querySelector("button.primary");
    const clearDomainButton = domainForm.querySelector("button.ghost");
    async function savePublicBase(value, button) {
      button.disabled = true;
      try {
        await api("/api/v1/admin/notifications/public-base-url", {
          method: "PUT",
          body: JSON.stringify({ public_base_url: value }),
        });
        toast(value ? "公网域名验证通过并已保存" : "公网域名已清除", "success");
        await renderNotifications();
      } catch (error) {
        toast(error.message || "公网域名验证失败", "error");
      } finally {
        button.disabled = false;
      }
    }
    saveDomainButton.addEventListener("click", () => savePublicBase(domainInput.value.trim(), saveDomainButton));
    clearDomainButton.addEventListener("click", () => savePublicBase("", clearDomainButton));
    const candidates = settings.link_candidates || [];
    parts.push(
      panel(
        "SMTP 邮件配置",
        "SMTP 授权用于发送邀请、密码找回与账号生命周期邮件。保存前系统会实际连接服务器并验证加密方式与登录；授权码加密保存且不再回显。",
        el("p", { className: "notice", text: smtpStatus }),
        smtpForm,
      ),
      panel(
        "公网访问域名",
        "提供域名后，系统会从服务器回源请求 https://域名/api/v1/bootstrap/status，确认返回 200 且为本系统才保存；验证通过后所有邀请、恢复链接与邮件链接均以该域名生成。",
        el("p", { className: "notice", text: domainValue ? `当前公网域名：${domainValue}（已通过回源验证）` : "当前未配置公网域名，链接按所选组网基址生成，由管理员自行转发。" }),
        domainForm,
        candidates.length
          ? el("p", { className: "muted", text: `可用组网基址候选：${candidates.map((item) => `${item.label} ${item.url}`).join("；")}` })
          : null,
      ),
    );
  }
  const rows = (data.items || []).map((item) => {
    const [statusLabel, tone] = EMAIL_STATUS_META[item.email_status] || [item.email_status, "neutral"];
    return el(
      "tr",
      {},
      el("td", { text: formatDate(item.created_at) }),
      el("td", { text: NOTIFICATION_KIND_LABELS[item.kind] || item.kind }),
      el(
        "td",
        {},
        el("strong", { text: item.subject }),
        el("br"),
        el("small", { text: item.body || "—" }),
      ),
      el("td", { text: item.recipient || "—" }),
      el(
        "td",
        {},
        badge(statusLabel, tone),
        item.email_error ? el("small", { text: item.email_error }) : null,
      ),
    );
  });
  parts.push(
    panel(
      "通知记录",
      isAdmin
        ? "系统内全部邮件与站内通知记录（含发送状态与失败原因）；普通成员只能看到与自己相关的记录。"
        : "与你的账号相关的邮件与系统通知记录。",
      table(["时间", "类型", "主题与说明", "收件人", "邮件状态"], rows),
    ),
  );
  els.view.replaceChildren(...parts);
}

async function renderAdminServer() {
  const stats = await api("/api/v1/admin/stats");
  const cards = [
    metric("用户", stats.users, "全组账号"),
    metric("设备", stats.devices, `${stats.shared_devices} 个共享节点`),
    metric("任务队列", stats.tasks_queued, `${stats.tasks_running} 个执行中`),
    metric("已完成任务", stats.tasks_finished, "成功、失败或取消"),
    metric("数据库", formatBytes(stats.database_bytes), "SQLite 主文件"),
    metric("磁盘剩余", formatBytes(stats.disk_free_bytes), "中枢数据卷"),
  ];
  els.view.replaceChildren(
    el("div", { className: "metric-grid" }, ...cards),
    panel(
      "服务状态",
      "中枢只协调和记录，不直接执行 DSH 任务。",
      el("p", { className: "muted", text: `版本 ${stats.version} · 启动于 ${formatDate(stats.started_at)}` }),
    ),
    panel(
      "管理员操作",
      "用户、共享节点和任务分别在其他页面管理。",
      el("div", { className: "actions" },
        el("button", { className: "secondary", type: "button", text: "用户与工作区", onclick: () => navigate("admin-users") }),
        el("button", { className: "secondary", type: "button", text: "设备节点", onclick: () => navigate("devices") }),
        el("button", { className: "secondary", type: "button", text: "任务队列", onclick: () => navigate("tasks") }),
        el("button", { className: "ghost", type: "button", text: "API 文档", onclick: () => openUrl("/docs") }),
      ),
    ),
    el("div", { className: "notice", text: "服务器重启、升级和防火墙不对公网 Web 开放。请通过 SSH 或受控运维通道执行，并在升级前备份 SQLite。" }),
  );
}

async function fetchBootstrapStatus() {
  const response = await fetch("/api/v1/bootstrap/status", { headers: { Accept: "application/json" } });
  if (!response.ok) throw new Error("无法读取初始化状态");
  return response.json();
}

function showBootstrapAdmin(status) {
  els.loginView.hidden = true;
  els.appView.hidden = true;
  els.bootstrapView.hidden = false;
  els.bootstrapAdminPanel.hidden = false;
  els.bootstrapUserPanel.hidden = true;
  const notice = document.querySelector("#bootstrap-skip-message");
  notice.hidden = true;
  if (status && !status.bootstrap_token_configured) {
    notice.textContent = "服务器尚未配置 HUB_BOOTSTRAP_TOKEN，请先在服务器环境中设置初始化令牌。";
    notice.hidden = false;
  }
}

function showBootstrapUser() {
  els.loginView.hidden = true;
  els.appView.hidden = true;
  els.bootstrapView.hidden = false;
  els.bootstrapAdminPanel.hidden = true;
  els.bootstrapUserPanel.hidden = false;
}

function showLifecycleLogin(status) {
  showLogin();
  const notice = document.querySelector("#lifecycle-login-notice");
  notice.textContent = "当前没有管理员。原用户仍可登录查看通知、导出本人数据或响应接管申请。";
  notice.hidden = false;
  const bootstrapLink = document.querySelector("#bootstrap-link");
  bootstrapLink.hidden = false;
  bootstrapLink.onclick = () => {
    notice.hidden = true;
    bootstrapLink.hidden = true;
    showBootstrapAdmin(status);
  };
}

async function bootApp() {
  try {
    state.me = await api("/api/v1/auth/me");
    els.bootstrapView.hidden = true;
    els.loginView.hidden = true;
    els.appView.hidden = false;
    els.userLabel.textContent = state.me.display_name;
    els.roleLabel.textContent = state.me.role === "admin" ? "管理员" : "成员";
    startTaskWatcher();
    startCardsWatcher();
    if (state.me.account_state && state.me.account_state !== "active") {
      await navigate("lifecycle", { replace: true });
      return;
    }
    const route = parseRoute(location.hash) || defaultRoute();
    await navigate(route.key, { tab: route.tab, id: route.id, replace: true });
  } catch (error) {
    if (error?.status !== 401) toast(error.message, "error");
    clearSession();
    showLogin();
  }
}

async function publicJson(path, body) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  if (!response.ok) {
    let message = data?.detail;
    if (Array.isArray(message)) message = message.map((item) => item.msg).join("；");
    const error = new Error(typeof message === "string" ? message : `请求失败（${response.status}）`);
    error.status = response.status;
    throw error;
  }
  return data;
}

function cleanAuthQuery() {
  if (location.search) history.replaceState({}, "", `${location.pathname}${location.hash}`);
}

function setAuthError(element, message) {
  element.textContent = message;
  element.hidden = !message;
}

els.loginForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  els.loginError.hidden = true;
  const button = els.loginForm.querySelector("button[type=submit]");
  button.disabled = true;
  try {
    const tokens = await publicJson("/api/v1/auth/login", {
      username: document.querySelector("#username").value.trim(),
      password: document.querySelector("#password").value,
    });
    saveSession(tokens);
    cleanAuthQuery();
    await bootApp();
  } catch (error) {
    els.loginError.textContent = error.message || "登录失败";
    els.loginError.hidden = false;
  } finally {
    button.disabled = false;
  }
});

els.registerForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const errorBox = document.querySelector("#register-error");
  setAuthError(errorBox, "");
  const password = document.querySelector("#register-password").value;
  const confirmation = document.querySelector("#register-password-confirm").value;
  if (password !== confirmation) {
    setAuthError(errorBox, "两次输入的密码不一致");
    return;
  }
  const button = els.registerForm.querySelector("button[type=submit]");
  button.disabled = true;
  try {
    const tokens = await publicJson("/api/v1/auth/register", {
      invite_token: document.querySelector("#invite-token").value.trim(),
      username: document.querySelector("#register-username").value.trim(),
      display_name: document.querySelector("#register-display-name").value.trim(),
      password,
    });
    saveSession(tokens);
    cleanAuthQuery();
    toast("账号已创建", "success");
    await bootApp();
  } catch (error) {
    setAuthError(errorBox, error.message || "注册失败");
  } finally {
    button.disabled = false;
  }
});

els.forgotForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const message = document.querySelector("#forgot-message");
  const errorBox = document.querySelector("#forgot-error");
  message.hidden = true;
  setAuthError(errorBox, "");
  const button = els.forgotForm.querySelector("button[type=submit]");
  button.disabled = true;
  try {
    await publicJson("/api/v1/auth/password/forgot", {
      email: document.querySelector("#forgot-email").value.trim(),
    });
    message.textContent = "请求已受理。若该邮箱已绑定账号且服务器配置了邮件，重置链接会发送到邮箱；否则请联系管理员生成一次性恢复链接。";
    message.hidden = false;
  } catch (error) {
    setAuthError(errorBox, error.message || "提交失败");
  } finally {
    button.disabled = false;
  }
});

els.resetForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const errorBox = document.querySelector("#reset-error");
  setAuthError(errorBox, "");
  const password = document.querySelector("#reset-password").value;
  const confirmation = document.querySelector("#reset-password-confirm").value;
  if (password !== confirmation) {
    setAuthError(errorBox, "两次输入的密码不一致");
    return;
  }
  const button = els.resetForm.querySelector("button[type=submit]");
  button.disabled = true;
  try {
    const response = await fetch("/api/v1/auth/password/reset", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        token: document.querySelector("#reset-token").value.trim(),
        new_password: password,
      }),
    });
    if (!response.ok) {
      let message = `请求失败（${response.status}）`;
      try {
        const body = await response.json();
        if (typeof body.detail === "string") message = body.detail;
      } catch {
        // Keep the status-based message.
      }
      throw new Error(message);
    }
    clearSession();
    cleanAuthQuery();
    els.resetForm.reset();
    showAuthMode("login");
    toast("密码已更新，请重新登录", "success");
  } catch (error) {
    setAuthError(errorBox, error.message || "密码更新失败");
  } finally {
    button.disabled = false;
  }
});

document.querySelectorAll("[data-auth-mode]").forEach((button) => {
  button.addEventListener("click", () => {
    const mode = button.dataset.authMode;
    showAuthMode(mode);
    if (mode === "register") document.querySelector("#invite-token").focus();
    if (mode === "forgot") document.querySelector("#forgot-email").focus();
    if (mode === "reset") document.querySelector("#reset-token").focus();
  });
});

els.bootstrapForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const errorBox = document.querySelector("#bootstrap-error");
  setAuthError(errorBox, "");
  const password = document.querySelector("#bootstrap-password").value;
  const confirmation = document.querySelector("#bootstrap-password-confirm").value;
  if (password !== confirmation) {
    setAuthError(errorBox, "两次输入的密码不一致");
    return;
  }
  const button = els.bootstrapForm.querySelector("button[type=submit]");
  button.disabled = true;
  try {
    const sslEnabled = document.querySelector("#bootstrap-smtp-ssl").checked;
    const starttlsEnabled =
      !sslEnabled && document.querySelector("#bootstrap-smtp-starttls").checked;
    const smtpHost = document.querySelector("#bootstrap-smtp-host").value.trim();
    const smtpPort = Number(document.querySelector("#bootstrap-smtp-port").value || 587);
    const smtpUsername = document.querySelector("#bootstrap-smtp-username").value.trim();
    const smtpPassword = document.querySelector("#bootstrap-smtp-password").value;
    const smtpFrom = document.querySelector("#bootstrap-smtp-from").value.trim();
    const publicBaseUrl =
      document.querySelector("#bootstrap-public-base-url").value.trim() || null;
    const tokens = await publicJson("/api/v1/bootstrap/admin", {
      bootstrap_token: document.querySelector("#bootstrap-token").value.trim(),
      username: document.querySelector("#bootstrap-username").value.trim(),
      display_name: document.querySelector("#bootstrap-display-name").value.trim(),
      email: document.querySelector("#bootstrap-email").value.trim() || null,
      password,
      smtp_host: smtpHost,
      smtp_port: smtpPort,
      smtp_username: smtpUsername,
      smtp_password: smtpPassword,
      smtp_from: smtpFrom,
      smtp_starttls: starttlsEnabled,
      smtp_ssl: sslEnabled,
      public_base_url: publicBaseUrl,
    });
    saveSession(tokens);
    showBootstrapUser();
    toast("管理员已创建，SMTP 已验证", "success");
  } catch (error) {
    setAuthError(errorBox, error.message || "创建管理员失败");
  } finally {
    button.disabled = false;
  }
});

const bootstrapSslBox = document.querySelector("#bootstrap-smtp-ssl");
const bootstrapStarttlsBox = document.querySelector("#bootstrap-smtp-starttls");
const bootstrapSmtpPort = document.querySelector("#bootstrap-smtp-port");
if (bootstrapSslBox && bootstrapStarttlsBox && bootstrapSmtpPort) {
  bootstrapSslBox.addEventListener("change", () => {
    if (bootstrapSslBox.checked) {
      bootstrapStarttlsBox.checked = false;
      if (bootstrapSmtpPort.value === "587") bootstrapSmtpPort.value = "465";
    } else if (!bootstrapStarttlsBox.checked) {
      bootstrapStarttlsBox.checked = true;
      if (bootstrapSmtpPort.value === "465") bootstrapSmtpPort.value = "587";
    }
  });
  bootstrapStarttlsBox.addEventListener("change", () => {
    if (bootstrapStarttlsBox.checked) {
      bootstrapSslBox.checked = false;
      if (bootstrapSmtpPort.value === "465") bootstrapSmtpPort.value = "587";
    } else if (!bootstrapSslBox.checked) {
      bootstrapSslBox.checked = true;
      if (bootstrapSmtpPort.value === "587") bootstrapSmtpPort.value = "465";
    }
  });
}

document.querySelector("#bootstrap-skip").addEventListener("click", () => {
  const notice = document.querySelector("#bootstrap-skip-message");
  notice.textContent = "必须先创建管理员才能使用其他功能。此步骤可以暂时跳过，但系统会继续锁定。";
  notice.hidden = false;
});

els.bootstrapUserForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const errorBox = document.querySelector("#bootstrap-user-error");
  setAuthError(errorBox, "");
  const resultBox = document.querySelector("#bootstrap-invite-result");
  resultBox.hidden = true;
  const button = els.bootstrapUserForm.querySelector("button[type=submit]");
  button.disabled = true;
  try {
    const invite = await api("/api/v1/admin/invites", {
      method: "POST",
      body: JSON.stringify({
        email: document.querySelector("#bootstrap-user-email").value.trim(),
        expires_hours: 72,
      }),
    });
    const link = invite.invite_url || `${location.origin}${invite.invite_path}`;
    state.inviteLink = link;
    resultBox.textContent = invite.email_sent
      ? `邀请已生成并发送邮件：${link}`
      : `邀请已生成（邮件未发送，请复制转发）：${link}`;
    resultBox.hidden = false;
  } catch (error) {
    setAuthError(errorBox, error.message || "生成邀请失败");
  } finally {
    button.disabled = false;
  }
});

document.querySelector("#bootstrap-enter").addEventListener("click", () => bootApp());
document.querySelector("#bootstrap-user-skip").addEventListener("click", () => bootApp());

els.logout.addEventListener("click", async () => {
  try {
    if (state.session?.refresh_token) {
      await api("/api/v1/auth/logout", {
        method: "POST",
        body: JSON.stringify({ refresh_token: state.session.refresh_token }),
      });
    }
  } catch {
    // Local logout still proceeds if the server is unavailable.
  }
  clearSession();
  state.navTabs = {};
  state.navExpanded = {};
  state.projectId = null;
  state.projectDir = "";
  state.roleId = null;
  state.view = "overview";
  appliedRouteHash = "";
  try {
    history.replaceState({}, "", `${location.pathname}${location.search}`);
  } catch {
    /* history may be unavailable; the next login still boots to the default page. */
  }
  showLogin();
});

els.refresh.addEventListener("click", async () => {
  try {
    if (state.me && !els.appView.hidden) {
      if (state.view === "projects" && state.projectId) await renderProjectDetail();
      else if (state.view === "roles" && state.roleId) await renderRoleDetail();
      else await navigate(state.view);
    } else await bootApp();
  } catch (error) {
    await handleError(error);
  }
});

els.sidebarToggle.addEventListener("click", toggleSidebar);
window.addEventListener("popstate", () => {
  applyLocationRoute().catch((error) => handleError(error));
});
window.addEventListener("hashchange", () => {
  applyLocationRoute().catch((error) => handleError(error));
});
if (sidebarMobileQuery) {
  const onSidebarViewportChange = () => applySidebarState();
  if (typeof sidebarMobileQuery.addEventListener === "function") {
    sidebarMobileQuery.addEventListener("change", onSidebarViewportChange);
  } else if (typeof sidebarMobileQuery.addListener === "function") {
    sidebarMobileQuery.addListener(onSidebarViewportChange);
  }
}
try {
  state.sidebarCollapsed = localStorage.getItem(SIDEBAR_STORAGE_KEY) === "1";
} catch {
  state.sidebarCollapsed = false;
}
applySidebarState();

async function renderAdminPlugins() {
  const data = await api("/api/v1/admin/plugins");
  const tab = groupTab("admin-plugins");
  const heading = {
    installed: ["已安装插件", "INSTALLED PLUGINS"],
    "trust-keys": ["可信公钥", "TRUSTED KEYS"],
    allowlist: ["来源白名单", "SOURCE ALLOWLIST"],
  }[tab] || ["已安装插件", "INSTALLED PLUGINS"];
  els.viewTitle.textContent = heading[0];
  els.viewKicker.textContent = heading[1];
  clear(els.view);

  if (tab === "installed") els.view.append(
    panel(
      "第三方插件供应链治理（P2）",
      "Ed25519 签名验证 + 精确白名单（包名+版本+哈希）+ 权限上限审批。SicFAN 中枢不执行任何插件代码；变更后自动同步 DSH profile 清单并滚动重启运行中的实例。",
      el("p", { className: "muted", text: "安装包由 scripts/plugin_sign.py 在离线环境打包签名。普通用户无权限访问此页。" }),
    ),
  );

  // Trust keys
  const trustForm = el(
    "form",
    {
      className: "form-grid",
      onsubmit: async (event) => {
        event.preventDefault();
        const fd = new FormData(event.target);
        try {
          await api("/api/v1/admin/plugins/trust-keys", {
            method: "POST",
            body: JSON.stringify({ name: fd.get("name"), public_key: fd.get("public_key") }),
          });
          toast("信任公钥已保存");
          await navigate("admin-plugins");
        } catch (error) {
          toast(error.message, "error");
        }
      },
    },
    el("label", {}, "名称", el("input", { name: "name", required: true, placeholder: "发布方标识" })),
    el("label", { className: "wide" }, "Ed25519 公钥 (base64 32字节)", el("input", { name: "public_key", required: true, placeholder: "base64..." })),
    el("button", { type: "submit", className: "primary", text: "添加信任公钥" }),
  );
  if (tab === "trust-keys") els.view.append(
    panel(
      "可信签名公钥",
      "仅非吊销公钥签名的制品包可通过验签",
      table(
        ["名称", "key_id", "状态", "操作"],
        data.trust_keys.map((k) =>
          el(
            "tr",
            {},
            el("td", { text: k.name }),
            el("td", { text: k.key_id }),
            el("td", {}, badge(k.revoked ? "已吊销" : "有效", k.revoked ? "danger" : "success")),
            el(
              "td",
              {},
              k.revoked
                ? null
                : el("button", {
                    type: "button",
                    className: "secondary",
                    text: "吊销",
                    onclick: async () => {
                      try {
                        await api(`/api/v1/admin/plugins/trust-keys/${encodeURIComponent(k.key_id)}`, { method: "DELETE" });
                        toast("公钥已吊销");
                        await navigate("admin-plugins");
                      } catch (error) {
                        toast(error.message, "error");
                      }
                    },
                  }),
            ),
          ),
        ),
      ),
      trustForm,
    ),
  );

  // Allowlist
  const allowForm = el(
    "form",
    {
      className: "form-grid",
      onsubmit: async (event) => {
        event.preventDefault();
        const fd = new FormData(event.target);
        const perms = String(fd.get("perms") || "")
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean);
        try {
          await api("/api/v1/admin/plugins/allowlist", {
            method: "POST",
            body: JSON.stringify({
              name: fd.get("name"),
              version: fd.get("version"),
              tree_sha256: fd.get("tree_sha256"),
              allowed_permissions: perms,
              note: fd.get("note") || "",
            }),
          });
          toast("白名单条目已添加");
          await navigate("admin-plugins");
        } catch (error) {
          toast(error.message, "error");
        }
      },
    },
    el("label", {}, "包名", el("input", { name: "name", required: true, placeholder: "acme-tool" })),
    el("label", {}, "精确版本", el("input", { name: "version", required: true, placeholder: "0.1.0" })),
    el("label", { className: "wide" }, "tree_sha256", el("input", { name: "tree_sha256", required: true })),
    el("label", {}, "允许权限(逗号分隔)", el("input", { name: "perms", placeholder: "network,fs.read" })),
    el("label", {}, "备注", el("input", { name: "note" })),
    el("button", { type: "submit", className: "primary", text: "加入白名单" }),
  );
  if (tab === "allowlist") els.view.append(
    panel(
      "来源白名单与权限上限",
      "必须精确匹配 (包名, 版本, tree_sha256)，且安装申请的权限不能超过白名单允许权限",
      table(
        ["包名", "版本", "tree(前16)", "允许权限", "备注", "操作"],
        data.allowlist.map((a) =>
          el(
            "tr",
            {},
            el("td", { text: a.name }),
            el("td", { text: a.version }),
            el("td", { text: a.tree_sha256.slice(0, 16) }),
            el("td", { text: (a.allowed_permissions || []).join(", ") || "无" }),
            el("td", { text: a.note }),
            el(
              "td",
              {},
              el("button", {
                type: "button",
                className: "secondary",
                text: "移除",
                onclick: async () => {
                  try {
                    await api(`/api/v1/admin/plugins/allowlist/${encodeURIComponent(a.id)}`, { method: "DELETE" });
                    toast("白名单条目已移除");
                    await navigate("admin-plugins");
                  } catch (error) {
                    toast(error.message, "error");
                  }
                },
              }),
            ),
          ),
        ),
      ),
      allowForm,
    ),
  );

  // Install from link (server-side download + preview)
  let linkPreview = null;
  const linkResult = el("div", { id: "plugin-link-result" });
  const linkButton = el("button", { type: "submit", className: "primary", text: "解析并检查" });
  const linkForm = el(
    "form",
    {
      className: "form-grid",
      onsubmit: async (event) => {
        event.preventDefault();
        const fd = new FormData(event.target);
        const url = String(fd.get("url") || "").trim();
        if (!url) return;
        linkButton.disabled = true;
        linkButton.textContent = "解析中…";
        try {
          linkPreview = await api("/api/v1/admin/plugins/preview-url", {
            method: "POST",
            body: JSON.stringify({ url }),
          });
          renderLinkPreview();
        } catch (error) {
          linkPreview = null;
          linkResult.replaceChildren(el("div", { className: "notice", text: error.message || "链接解析失败" }));
        } finally {
          linkButton.disabled = false;
          linkButton.textContent = "解析并检查";
        }
      },
    },
    el("label", { className: "wide" }, "插件包直链（http / https，由中枢服务端下载）", el("input", { id: "plugin-url", name: "url", required: true, placeholder: "https://example.com/acme-tool-0.1.0.bundle.json" })),
    el("div", {}, linkButton),
  );
  const renderLinkPreview = () => {
    if (!linkPreview) return;
    const p = linkPreview;
    const trustStatus = p.trust?.status || "unknown";
    const trustTone = trustStatus === "trusted" ? "success" : trustStatus === "revoked" ? "danger" : "neutral";
    const trustLabel = trustStatus === "trusted"
      ? `公钥已信任${p.trust?.name ? `（${p.trust.name}）` : ""}`
      : trustStatus === "revoked" ? "公钥已吊销" : "公钥未信任";
    const allowMatched = Boolean(p.allowlist?.matched);
    const extraPerms = p.allowlist?.extra_permissions || [];
    const allowLabel = !allowMatched
      ? "未命中白名单（确认后自动添加）"
      : extraPerms.length ? `权限超出白名单：${extraPerms.join(", ")}` : "已命中白名单";
    const needs = [];
    if (p.needs?.trust_key) needs.push("信任公钥");
    if (p.needs?.allowlist) needs.push("加入来源白名单");
    const confirmLabel = !p.can_install ? "无法安装" : (needs.length ? `${needs.join("、")}并安装` : (p.is_upgrade ? "升级安装" : "安装"));
    const confirmButton = el("button", {
      type: "button",
      className: "primary",
      text: confirmLabel,
      disabled: !p.can_install,
      onclick: async () => {
        if (!p.can_install) return;
        confirmButton.disabled = true;
        confirmButton.textContent = "安装中…";
        try {
          if (p.needs?.trust_key) {
            await api("/api/v1/admin/plugins/trust-keys", {
              method: "POST",
              body: JSON.stringify({
                name: p.key_name || `link-${String(p.key_id || "").slice(0, 8) || "publisher"}`,
                public_key: p.public_key,
              }),
            });
            p.needs.trust_key = false;
          }
          if (p.needs?.allowlist) {
            await api("/api/v1/admin/plugins/allowlist", {
              method: "POST",
              body: JSON.stringify({
                name: p.name,
                version: p.version,
                tree_sha256: p.tree_sha256,
                allowed_permissions: p.permissions || [],
                note: `链接安装：${String(p.source_url || "").slice(0, 200)}`.slice(0, 500),
              }),
            });
            p.needs.allowlist = false;
          }
          const installPayload = {
            ...p.bundle,
            source_url: p.requested_url || p.source_url,
          };
          if (!p.installed || p.installed.auto_update) installPayload.auto_update = true;
          await api("/api/v1/admin/plugins/install", {
            method: "POST",
            body: JSON.stringify(installPayload),
          });
          toast("插件已安装并完成滚动同步");
          await navigate("admin-plugins");
        } catch (error) {
          toast(error.message || "安装失败", "error");
          confirmButton.disabled = false;
          confirmButton.textContent = confirmLabel;
        }
      },
    });
    const rows = [
      ["权限", (p.permissions || []).join(", ") || "无"],
      ["文件数 / 解压后大小", `${p.file_count} 个 / ${formatBytes(p.total_bytes || 0)}`],
      ["tree_sha256", `${String(p.tree_sha256 || "").slice(0, 16)}…`],
      ["key_id", p.key_id || "—"],
      ["来源链接", p.source_url || "—"],
    ];
    if (p.installed) rows.push(["当前安装", `${p.installed.version}（${p.installed.status}）`]);
    linkResult.replaceChildren(
      el(
        "div",
        { className: "stack", id: "plugin-link-card" },
        el(
          "div",
          { className: "header-actions" },
          el("strong", { text: `${p.name}@${p.version}` }),
          badge(trustLabel, trustTone),
          badge(allowLabel, allowMatched && !extraPerms.length ? "success" : "neutral"),
        ),
        table(["检查项", "结果"], rows.map(([label, value]) => el("tr", {}, el("td", { text: label }), el("td", { text: value })))),
        p.can_install
          ? el("div", {
              className: "notice success",
              text: needs.length
                ? `签名校验通过。点击确认后依次自动执行：${needs.join("、")}，随后安装并滚动同步运行中的实例。`
                : "签名校验通过，白名单已命中。点击确认后直接安装/升级并滚动同步运行中的实例。",
            })
          : el("div", { className: "notice", text: `无法安装：${(p.blocking_reasons || []).join("；") || "预检未通过"}` }),
        el(
          "div",
          { className: "header-actions" },
          confirmButton,
          el("button", {
            type: "button",
            className: "secondary",
            text: "清除",
            onclick: () => {
              linkPreview = null;
              linkResult.replaceChildren();
            },
          }),
        ),
      ),
    );
  };
  if (tab === "installed") els.view.append(
    panel(
      "从链接安装",
      "由中枢服务端下载并解析插件包（支持任意 http/https 直链）；预检通过后确认一次即自动补齐信任公钥、来源白名单并安装。服务端拒绝回环/私网/元数据地址，限制重定向与 28MB 体积，仅接受 JSON。",
      linkForm,
      linkResult,
    ),
  );

  // Install + installations
  const installForm = el(
    "form",
    {
      className: "stack",
      onsubmit: async (event) => {
        event.preventDefault();
        try {
          const raw = JSON.parse(document.querySelector("#plugin-bundle-json").value);
          const payload = { ...raw };
          delete payload.public_key;
          await api("/api/v1/admin/plugins/install", { method: "POST", body: JSON.stringify(payload) });
          toast("插件已安装并完成滚动同步");
          await navigate("admin-plugins");
        } catch (error) {
          toast(error.message || "安装失败", "error");
        }
      },
    },
    el("label", {}, "粘贴 plugin_sign.py pack 输出的 bundle.json", el("textarea", { id: "plugin-bundle-json", className: "code-input", required: true })),
    el("div", {}, el("button", { type: "submit", className: "primary", text: "验签并安装/升级" })),
  );
  const formatSourceUrl = (value) => {
    try {
      const parsed = new URL(value);
      const path = parsed.pathname.length > 32 ? `…${parsed.pathname.slice(-31)}` : parsed.pathname;
      return `${parsed.host}${path}`;
    } catch {
      return value;
    }
  };
  const prefillLinkForm = (url) => {
    const input = document.querySelector("#plugin-url");
    if (!input) return;
    input.value = url;
    input.scrollIntoView({ block: "center", behavior: "smooth" });
    input.closest("form")?.requestSubmit();
  };
  const checkUpdatesButton = el("button", {
    type: "button",
    className: "secondary",
    text: "检查全部更新",
    onclick: async () => {
      checkUpdatesButton.disabled = true;
      checkUpdatesButton.textContent = "检查中…";
      try {
        const result = await api("/api/v1/admin/plugins/check-updates", {
          method: "POST",
          body: JSON.stringify({}),
        });
        const items = result.results || [];
        const updated = items.filter((item) => item.status === "updated").length;
        const blocked = items.filter((item) => item.status === "blocked" || item.status === "error").length;
        toast(items.length ? `已检查 ${items.length} 个插件：自动更新 ${updated}，需确认或失败 ${blocked}` : "没有配置来源链接的插件");
        await navigate("admin-plugins");
      } catch (error) {
        toast(error.message, "error");
        checkUpdatesButton.disabled = false;
        checkUpdatesButton.textContent = "检查全部更新";
      }
    },
  });
  const updateCheckCell = (inst) => {
    const statusMap = {
      "": ["未检查", "neutral"],
      up_to_date: ["已是最新", "success"],
      update_available: [`发现新版本${inst.available_version ? ` ${inst.available_version}` : ""}`, "warning"],
      blocked: ["需人工确认", "danger"],
      updated: ["已自动更新", "success"],
      error: ["检查失败", "danger"],
    };
    const [label, tone] = statusMap[inst.last_check_status || ""] || [inst.last_check_status, "neutral"];
    const content = [badge(label, tone)];
    if (inst.last_checked_at) content.push(el("div", { className: "muted", text: formatDate(inst.last_checked_at) }));
    if (inst.last_check_error) content.push(el("div", { className: "muted", title: inst.last_check_error, text: inst.last_check_error }));
    if (inst.source_url && inst.status === "installed" && ["update_available", "blocked", "error"].includes(inst.last_check_status || "")) {
      content.push(
        el("button", {
          type: "button",
          className: "secondary",
          text: inst.last_check_status === "update_available" ? "立即更新" : "去确认",
          onclick: async () => {
            if (inst.last_check_status === "update_available") {
              try {
                await api(`/api/v1/admin/plugins/${encodeURIComponent(inst.name)}/apply-update`, { method: "POST" });
                toast("插件已更新并完成滚动同步");
                await navigate("admin-plugins");
              } catch (error) {
                toast(error.message, "error");
              }
            } else {
              prefillLinkForm(inst.source_url);
            }
          },
        }),
      );
    }
    return el("td", {}, el("div", { className: "stack" }, ...content));
  };
  const sourceCell = (inst) => {
    if (!inst.source_url) return el("td", {}, el("span", { className: "muted", text: "手动上传" }));
    return el(
      "td",
      {},
      el(
        "div",
        { className: "stack" },
        el("span", { className: "muted", title: inst.source_url, text: formatSourceUrl(inst.source_url) }),
        el(
          "label",
          { className: "header-actions" },
          el("input", {
            type: "checkbox",
            checked: Boolean(inst.auto_update),
            onchange: async (event) => {
              const enabled = event.target.checked;
              try {
                await api(`/api/v1/admin/plugins/${encodeURIComponent(inst.name)}/settings`, {
                  method: "POST",
                  body: JSON.stringify({ auto_update: enabled }),
                });
                toast(enabled ? "已开启自动更新" : "已关闭自动更新");
                await navigate("admin-plugins");
              } catch (error) {
                event.target.checked = !enabled;
                toast(error.message, "error");
              }
            },
          }),
          el("span", { className: "muted", text: "自动更新" }),
        ),
      ),
    );
  };
  if (tab === "installed") els.view.append(
    panel(
      "已安装插件",
      "撤销 = 从所有用户 DSH profile 移除 bundle 并滚动重启进程；回滚切换回上一个保留版本。从链接安装的插件会记录来源链接并自动检查更新：新版本须由同一已信任公钥签名且权限不扩大时才自动升级，否则标记需人工确认。",
      el("div", { className: "header-actions" }, checkUpdatesButton),
      table(
        ["包名", "当前版本", "上一版本", "来源 / 自动更新", "更新检查", "状态", "权限", "操作"],
        data.installations.map((inst) =>
          el(
            "tr",
            {},
            el("td", { text: inst.name }),
            el("td", { text: inst.version }),
            el("td", { text: inst.previous_version || "—" }),
            sourceCell(inst),
            updateCheckCell(inst),
            el("td", {}, badge(inst.status, inst.status === "installed" ? "success" : "danger")),
            el("td", { text: (inst.permissions || []).join(", ") || "无" }),
            el(
              "td",
              {},
              el("div", { className: "header-actions" },
                el("button", {
                  type: "button",
                  className: "secondary",
                  text: "回滚",
                  disabled: !inst.previous_version,
                  onclick: async () => {
                    try {
                      await api(`/api/v1/admin/plugins/${encodeURIComponent(inst.name)}/rollback`, { method: "POST" });
                      toast("已回滚");
                      await navigate("admin-plugins");
                    } catch (error) {
                      toast(error.message, "error");
                    }
                  },
                }),
                el("button", {
                  type: "button",
                  className: "secondary",
                  text: "撤销/卸载",
                  onclick: async () => {
                    try {
                      await api(`/api/v1/admin/plugins/${encodeURIComponent(inst.name)}/revoke`, { method: "POST" });
                      toast("已撤销并从实例移除");
                      await navigate("admin-plugins");
                    } catch (error) {
                      toast(error.message, "error");
                    }
                  },
                }),
              ),
            ),
          ),
        ),
      ),
      installForm,
    ),
  );
}

const authParams = new URLSearchParams(location.search);
const inviteFromLink = authParams.get("invite");
const resetFromLink = authParams.get("reset");

async function startApp() {
  let bootstrap = null;
  try {
    bootstrap = await fetchBootstrapStatus();
  } catch {
    // Fall back to the login screen if bootstrap status is temporarily unavailable.
  }
  if (bootstrap && !bootstrap.initialized) {
    if (bootstrap.user_access_allowed) {
      clearSession();
      showLifecycleLogin(bootstrap);
    } else {
      showBootstrapAdmin(bootstrap);
    }
    return;
  }
  readSession();
  if (resetFromLink) {
    document.querySelector("#reset-token").value = resetFromLink;
    showAuthMode("reset");
  } else if (inviteFromLink) {
    document.querySelector("#invite-token").value = inviteFromLink;
    showAuthMode("register");
  } else if (state.session) {
    bootApp();
  } else {
    showLogin();
  }
}

startApp();
