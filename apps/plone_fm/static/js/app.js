/* plone-fm frontend: a small single-page file browser for a remote Plone site. */

"use strict";

const state = {
  connected: false,
  uri: "",
  username: "",
  path: "",
  items: [],
  breadcrumbs: [],
  selected: new Set(), // paths of selected downloadable items
};

// ---------------------------------------------------------------------------
// helpers
// ---------------------------------------------------------------------------

function esc(value) {
  return String(value == null ? "" : value).replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
  );
}

function iconFor(item) {
  if (item.is_folderish) return "📁";
  if (item.type === "Image") return "🖼️";
  return "📄";
}

async function api(path, options = {}) {
  const opts = { ...options, headers: { ...(options.headers || {}) } };
  if (typeof opts.body === "string" && !opts.headers["Content-Type"]) {
    opts.headers["Content-Type"] = "application/json";
  }
  const res = await fetch(path, opts);
  const ct = res.headers.get("content-type") || "";
  let data = null;
  if (ct.includes("application/json")) data = await res.json();
  if (!res.ok) {
    let msg = (data && data.error) || "";
    if (!msg) {
      try {
        msg = (await res.text()).trim().slice(0, 500) || "";
      } catch (_) {}
    }
    if (!msg) msg = `Request failed (HTTP ${res.status})`;
    throw new Error(msg);
  }
  return data;
}

function el(id) {
  return document.getElementById(id);
}

// ---------------------------------------------------------------------------
// rendering: top-level
// ---------------------------------------------------------------------------

function render() {
  const app = el("app");
  if (state.connected) {
    app.innerHTML = browserViewHtml();
    bindBrowser();
  } else {
    app.innerHTML = loginViewHtml();
    bindLogin();
    loadSavedConnections();
  }
}

function loginViewHtml() {
  return `
    <div class="login-wrap">
      <h1>plone-fm</h1>
      <p class="subtitle">Browse and transfer files on a remote Plone site.</p>
      <div>
        <label for="login-uri">Plone site URL</label>
        <input id="login-uri" type="url" placeholder="https://example.com/Plone" autocomplete="url">
        <label for="login-user">Username</label>
        <input id="login-user" type="text" autocomplete="username">
        <label for="login-pass">Password</label>
        <input id="login-pass" type="password" autocomplete="current-password">
        <div class="checkbox-row">
          <input id="login-save" type="checkbox">
          <label for="login-save">Save this connection (URL and username only)</label>
        </div>
        <div id="login-name-wrap" class="hidden" style="margin-top:8px">
          <label for="login-name">Connection name</label>
          <input id="login-name" type="text" placeholder="my site">
        </div>
      </div>
      <div id="login-error" class="error-box"></div>
      <div style="margin-top:16px">
        <button id="login-btn" class="primary" style="width:100%">Connect</button>
      </div>
      <div id="saved-connections" class="saved-list"></div>
    </div>`;
}

function browserViewHtml() {
  return `
    <div class="topbar">
      <div class="row">
        <h1>plone-fm</h1>
        <span class="conn">${esc(state.username)} @ ${esc(state.uri)}</span>
      </div>
      <button id="disconnect-btn" class="danger">Disconnect</button>
    </div>
    <div class="toolbar">
      <button id="upload-files-btn">Upload files…</button>
      <button id="upload-folder-btn">Upload folder…</button>
      <button id="create-folder-btn">New folder…</button>
      <span class="spacer"></span>
      <button id="download-selected-btn" disabled>Download selected</button>
      <button id="download-folder-btn">Download this folder…</button>
    </div>
    <nav id="crumbs" class="crumbs"></nav>
    <div class="panel">
      <table>
        <thead>
          <tr>
            <th class="check"><input id="select-all" type="checkbox"></th>
            <th></th>
            <th>Name</th>
            <th class="type">Type</th>
          </tr>
        </thead>
        <tbody id="items-body"></tbody>
      </table>
      <div id="empty-msg" class="empty hidden">This folder is empty.</div>
    </div>
    <div class="transfers">
      <h2>Transfers</h2>
      <div id="jobs"></div>
    </div>
    <input id="file-input" type="file" multiple class="hidden">`;
}

// ---------------------------------------------------------------------------
// login
// ---------------------------------------------------------------------------

function bindLogin() {
  el("login-save").addEventListener("change", () => {
    el("login-name-wrap").classList.toggle("hidden", !el("login-save").checked);
  });
  el("login-btn").addEventListener("click", doConnect);
  el("login-pass").addEventListener("keydown", (e) => {
    if (e.key === "Enter") doConnect();
  });
}

function showLoginError(message) {
  const box = el("login-error");
  box.textContent = message;
  box.classList.add("visible");
}

async function doConnect() {
  const uri = el("login-uri").value.trim();
  const username = el("login-user").value.trim();
  const password = el("login-pass").value;
  const save = el("login-save").checked;
  const name = save ? el("login-name").value.trim() : "";
  const btn = el("login-btn");
  btn.disabled = true;
  btn.textContent = "Connecting…";
  const box = el("login-error");
  box.textContent = "";
  box.classList.remove("visible");
  try {
    const data = await api("/api/connect", {
      method: "POST",
      body: JSON.stringify({ uri, username, password, save, name }),
    });
    state.connected = true;
    state.uri = data.uri;
    state.username = data.username;
    state.path = "";
    state.selected = new Set();
    render();
    await loadContents("");
  } catch (err) {
    showLoginError(err.message);
    btn.disabled = false;
    btn.textContent = "Connect";
  }
}

async function loadSavedConnections() {
  let connections = [];
  try {
    const data = await api("/api/saved-connections");
    connections = data.connections || [];
  } catch (_) {
    return;
  }
  const wrap = el("saved-connections");
  if (!connections.length) {
    wrap.innerHTML = "";
    return;
  }
  wrap.innerHTML =
    `<h2>Saved connections</h2>` +
    connections
      .map(
        (c) => `
        <div class="saved-item">
          <div class="info">
            <div class="uri">${esc(c.name)}</div>
            <div class="user">${esc(c.username)} · ${esc(c.uri)}</div>
          </div>
          <button class="use" data-use="${esc(c.name)}">Use</button>
          <button class="del" data-del="${esc(c.name)}">✕</button>
        </div>`
      )
      .join("");
  wrap.querySelectorAll("[data-use]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const found = connections.find((c) => c.name === btn.dataset.use);
      if (found) {
        el("login-uri").value = found.uri || "";
        el("login-user").value = found.username || "";
        el("login-pass").focus();
      }
    })
  );
  wrap.querySelectorAll("[data-del]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      try {
        await api("/api/saved-connections/" + encodeURIComponent(btn.dataset.del), {
          method: "DELETE",
        });
      } catch (_) {}
      loadSavedConnections();
    })
  );
}

// ---------------------------------------------------------------------------
// browser
// ---------------------------------------------------------------------------

function bindBrowser() {
  el("disconnect-btn").addEventListener("click", async () => {
    try {
      await api("/api/disconnect", { method: "POST" });
    } catch (_) {}
    state.connected = false;
    state.selected = new Set();
    render();
  });
  el("upload-files-btn").addEventListener("click", () => el("file-input").click());
  el("file-input").addEventListener("change", (e) => {
    if (e.target.files.length) uploadFiles(e.target.files);
    e.target.value = "";
  });
  el("upload-folder-btn").addEventListener("click", () => doUploadFolder());
  el("create-folder-btn").addEventListener("click", () => doCreateFolder());
  el("download-selected-btn").addEventListener("click", () => downloadSelected());
  el("download-folder-btn").addEventListener("click", () => doDownloadFolder());
  el("select-all").addEventListener("change", (e) => {
    if (e.target.checked) {
      state.items.forEach((it) => {
        if (it.downloadable) state.selected.add(it.path);
      });
    } else {
      state.selected.clear();
    }
    renderItems();
    updateSelectedButton();
  });
}

function updateSelectedButton() {
  el("download-selected-btn").disabled = state.selected.size === 0;
}

async function loadContents(path) {
  let data;
  try {
    data = await api("/api/contents?path=" + encodeURIComponent(path || ""));
  } catch (err) {
    const rowEl = addJobRow("browse", err.message);
    setJobRow(rowEl, "error", err.message);
    return;
  }
  state.path = data.path;
  state.items = data.items || [];
  state.breadcrumbs = data.breadcrumbs || [];
  state.selected = new Set();
  renderCrumbs();
  renderItems();
  updateSelectedButton();
}

function renderCrumbs() {
  const nav = el("crumbs");
  const HOME_ICON =
    '<svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor" aria-hidden="true"><path d="M12 3 2 12h3v9h6v-6h2v6h6v-9h3L12 3z"/></svg>';
  // Always start with a "Home" crumb pointing to the site root.
  const crumbs = [{ title: "Home", path: "" }];
  for (const c of state.breadcrumbs || []) {
    if (c.path) crumbs.push({ title: c.title, path: c.path });
  }
  const parts = [];
  crumbs.forEach((c, i) => {
    if (i > 0) parts.push(`<span class="sep">/</span>`);
    if (c.path === "") {
      parts.push(
        `<a href="#" class="home" data-path="" title="Home" aria-label="Home">${HOME_ICON}</a>`
      );
    } else {
      const label = c.title || c.path.split("/").pop();
      parts.push(`<a href="#" data-path="${esc(c.path)}">${esc(label)}</a>`);
    }
  });
  nav.innerHTML = parts.join("");
  nav.querySelectorAll("a").forEach((a) =>
    a.addEventListener("click", (e) => {
      e.preventDefault();
      loadContents(a.dataset.path);
    })
  );
}

function renderItems() {
  const body = el("items-body");
  const empty = el("empty-msg");
  if (!state.items.length) {
    body.innerHTML = "";
    empty.classList.remove("hidden");
    return;
  }
  empty.classList.add("hidden");
  body.innerHTML = state.items
    .map((item) => {
      const checkCell = item.downloadable
        ? `<input type="checkbox" data-path="${esc(item.path)}" ${
            state.selected.has(item.path) ? "checked" : ""
          }>`
        : "";
      const nameCell = item.is_folderish
        ? `<a href="#" data-open="${esc(item.path)}">${esc(item.title)}</a>`
        : esc(item.title);
      return `
        <tr>
          <td class="check">${checkCell}</td>
          <td class="icon">${iconFor(item)}</td>
          <td class="name">${nameCell}</td>
          <td class="type">${esc(item.type || "")}</td>
        </tr>`;
    })
    .join("");
  body.querySelectorAll("input[data-path]").forEach((cb) =>
    cb.addEventListener("change", () => {
      if (cb.checked) state.selected.add(cb.dataset.path);
      else state.selected.delete(cb.dataset.path);
      updateSelectedButton();
    })
  );
  body.querySelectorAll("[data-open]").forEach((a) =>
    a.addEventListener("click", (e) => {
      e.preventDefault();
      loadContents(a.dataset.open);
    })
  );
  el("select-all").checked = false;
}

// ---------------------------------------------------------------------------
// direct transfers
// ---------------------------------------------------------------------------

function downloadFile(path, filename) {
  // Fetch as a blob and trigger a download via a temporary anchor with the
  // ``download`` attribute; this works in embedded browsers where a plain
  // link click (relying on Content-Disposition) does not.
  return fetch("/api/download?path=" + encodeURIComponent(path))
    .then((res) => {
      if (!res.ok) {
        return res.json().then((d) => {
          throw new Error((d && d.error) || `HTTP ${res.status}`);
        });
      }
      return res.blob();
    })
    .then((blob) => {
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename || path.split("/").pop();
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    })
    .catch((err) => {
      const rowEl = addJobRow("download", err.message);
      setJobRow(rowEl, "error", err.message);
    });
}

async function downloadSelected() {
  const downloadable = state.items.filter(
    (it) => state.selected.has(it.path) && it.downloadable
  );
  for (let i = 0; i < downloadable.length; i++) {
    await downloadFile(downloadable[i].path, downloadable[i].title);
    if (i < downloadable.length - 1) {
      await new Promise((resolve) => setTimeout(resolve, 300));
    }
  }
}

async function uploadFiles(files) {
  const rowEl = addJobRow("upload", `${files.length} file(s) → ${state.path || "/"}`);
  const form = new FormData();
  form.append("path", state.path);
  for (const f of files) form.append("file", f);
  try {
    const res = await fetch("/api/upload", { method: "POST", body: form });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `Upload failed (HTTP ${res.status})`);
    const results = data.results || [];
    const failed = results.filter((r) => !r.ok);
    const message =
      failed.length === 0
        ? `${results.length} file(s) uploaded`
        : `${results.length - failed.length} uploaded, ${failed.length} failed`;
    setJobRow(
      rowEl,
      failed.length ? "error" : "done",
      message,
      failed.map((r) => r.error)
    );
    await loadContents(state.path);
  } catch (err) {
    setJobRow(rowEl, "error", err.message);
  }
}

async function doDownloadFolder() {
  const destination = await pickDirectory("Choose destination directory", "Select here");
  if (!destination) return;
  const rowEl = addJobRow(
    "download folder",
    `${state.path || "/"} → ${destination}`
  );
  try {
    const data = await api("/api/download-folder", {
      method: "POST",
      body: JSON.stringify({ path: state.path, destination }),
    });
    pollJob(data.job_id, rowEl);
  } catch (err) {
    setJobRow(rowEl, "error", err.message);
  }
}

async function doUploadFolder() {
  const source = await pickDirectory("Choose source folder", "Upload this folder");
  if (!source) return;
  const rowEl = addJobRow("upload folder", `${source} → ${state.path || "/"}`);
  try {
    const data = await api("/api/upload-folder", {
      method: "POST",
      body: JSON.stringify({ path: state.path, source }),
    });
    pollJob(data.job_id, rowEl);
  } catch (err) {
    setJobRow(rowEl, "error", err.message);
  }
}

async function doCreateFolder() {
  const name = await promptText("New folder name", "Folder name");
  if (!name) return;
  try {
    await api("/api/create-folder", {
      method: "POST",
      body: JSON.stringify({ path: state.path, name }),
    });
    await loadContents(state.path);
  } catch (err) {
    const rowEl = addJobRow("create folder", err.message);
    setJobRow(rowEl, "error", err.message);
  }
}

// ---------------------------------------------------------------------------
// transfer / job panel
// ---------------------------------------------------------------------------

function addJobRow(kind, detail) {
  const container = el("jobs");
  const rowEl = document.createElement("div");
  rowEl.className = "job";
  rowEl.innerHTML = `
    <div class="label">
      <div class="kind">${esc(kind)}</div>
      <div class="detail">${esc(detail)}</div>
      <div class="errors"></div>
    </div>
    <div class="state running">running</div>`;
  container.prepend(rowEl);
  return rowEl;
}

function setJobRow(rowEl, jobState, detail, errors = []) {
  const stateEl = rowEl.querySelector(".state");
  stateEl.textContent = jobState;
  stateEl.className = "state " + jobState;
  if (detail != null) rowEl.querySelector(".detail").textContent = detail;
  renderJobErrors(rowEl, errors);
}

function renderJobErrors(rowEl, errors) {
  const wrap = rowEl.querySelector(".errors");
  if (errors && errors.length) {
    wrap.innerHTML = errors.map((e) => `<div>${esc(e)}</div>`).join("");
  }
}

function pollJob(serverJobId, rowEl) {
  const timer = setInterval(async () => {
    let job;
    try {
      job = await api("/api/jobs/" + serverJobId);
    } catch (_) {
      clearInterval(timer);
      return;
    }
    const detail =
      (job.current ? job.current + " · " : "") +
      `${job.done} file(s)` +
      (job.total != null ? ` / ${job.total}` : "");
    rowEl.querySelector(".detail").textContent = detail;
    if (job.state === "done" || job.state === "error") {
      clearInterval(timer);
      setJobRow(rowEl, job.state, detail, job.errors);
      if (job.kind === "upload_folder") loadContents(state.path);
    }
  }, 800);
}

// ---------------------------------------------------------------------------
// directory picker
// ---------------------------------------------------------------------------

function promptText(title, placeholder) {
  return new Promise((resolve) => {
    const root = el("modal-root");
    root.innerHTML = `
      <div class="modal-backdrop">
        <div class="modal" style="width:420px">
          <header>${esc(title)}</header>
          <div class="body">
            <input id="prompt-input" type="text" placeholder="${esc(placeholder)}">
          </div>
          <footer>
            <button id="prompt-cancel">Cancel</button>
            <button id="prompt-ok" class="primary">Create</button>
          </footer>
        </div>
      </div>`;
    let closed = false;
    function close(value) {
      if (closed) return;
      closed = true;
      root.innerHTML = "";
      resolve(value);
    }
    const input = el("prompt-input");
    input.focus();
    el("prompt-cancel").addEventListener("click", () => close(null));
    el("prompt-ok").addEventListener("click", () => close(input.value.trim() || null));
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") close(input.value.trim() || null);
      else if (e.key === "Escape") close(null);
    });
  });
}

function pickDirectory(title, confirmLabel) {
  return new Promise((resolve) => {
    const root = el("modal-root");
    root.innerHTML = `
      <div class="modal-backdrop">
        <div class="modal">
          <header>${esc(title)}</header>
          <div class="body">
            <input id="picker-path" type="text" style="margin-bottom:10px">
            <div class="row" style="margin-bottom:10px">
              <button id="picker-up">↑ Up</button>
            </div>
            <ul id="picker-list" class="dir-list"></ul>
          </div>
          <footer>
            <button id="picker-cancel">Cancel</button>
            <button id="picker-select" class="primary">${esc(confirmLabel)}</button>
          </footer>
        </div>
      </div>`;

    let current = "";
    let currentParent = null;
    let closed = false;

    function close(value) {
      if (closed) return;
      closed = true;
      root.innerHTML = "";
      resolve(value);
    }

    async function load(path) {
      try {
        const data = await api("/api/local-dirs?path=" + encodeURIComponent(path || ""));
        current = data.path;
        currentParent = data.parent;
        el("picker-path").value = data.path;
        const list = el("picker-list");
        list.innerHTML = "";
        data.dirs.forEach((d) => {
          const li = document.createElement("li");
          const btn = document.createElement("button");
          btn.textContent = "📁 " + d.name;
          btn.addEventListener("click", () => load(d.path));
          li.appendChild(btn);
          list.appendChild(li);
        });
        if (!data.dirs.length) {
          list.innerHTML = `<li style="padding:12px;color:var(--muted)">No subdirectories.</li>`;
        }
      } catch (err) {
        el("picker-path").value = path || "";
        el("picker-list").innerHTML =
          `<li style="padding:12px;color:var(--danger)">${esc(err.message)}</li>`;
        current = path || "";
        currentParent = null;
      }
    }

    el("picker-up").addEventListener("click", () => {
      if (currentParent) load(currentParent);
    });
    el("picker-cancel").addEventListener("click", () => close(null));
    el("picker-select").addEventListener("click", () => close(el("picker-path").value));
    el("picker-path").addEventListener("keydown", (e) => {
      if (e.key === "Enter") load(el("picker-path").value);
    });

    api("/api/local-home")
      .then((d) => load(d.home))
      .catch(() => load("/"));
  });
}

// ---------------------------------------------------------------------------
// boot
// ---------------------------------------------------------------------------

async function init() {
  try {
    const status = await api("/api/status");
    if (status.connected) {
      state.connected = true;
      state.uri = status.uri;
      state.username = status.username;
    }
  } catch (_) {}
  render();
  if (state.connected) await loadContents("");
}

document.addEventListener("DOMContentLoaded", init);
