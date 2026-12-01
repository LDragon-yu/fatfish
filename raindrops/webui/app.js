const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const ADMIN_HEADER = { "X-Raindrops-Admin": "1" };
const ROUTES = ["chat", "overview", "users", "roles", "roleedit", "voices", "knowledge", "claude", "plugins"];
const LEGACY_ROUTES = {
  userconfig: "users",
  memory: "users",
  library: "knowledge",
  memewiki: "knowledge",
  settings: "overview",
  prompts: "roles",
};
const appState = { defaultBotName: "" };

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

function fmtBytes(bytes) {
  const n = Number(bytes || 0);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  return `${(n / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

let toastTimer = null;
function toast(message, isError = false) {
  const node = $("#toast");
  node.textContent = message;
  node.className = `toast show${isError ? " error" : ""}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { node.className = "toast"; }, 2600);
}

async function api(path, options = {}) {
  const method = options.method || (options.form ? "POST" : "GET");
  const headers = {};
  if (!options.form) headers["Content-Type"] = "application/json";
  if (method !== "GET") Object.assign(headers, ADMIN_HEADER);
  const body = options.form ?? (options.body !== undefined ? JSON.stringify(options.body) : undefined);
  const response = await fetch(path, { method, headers, body });
  const text = await response.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!response.ok) {
    const detail = data && data.detail ? data.detail : (typeof data === "string" ? data : response.statusText);
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return data;
}

async function fillUserSelect(select, preferredId) {
  const data = await api("/api/admin/users");
  const items = data.items || [];
  select.innerHTML = items
    .map((user) => {
      const name = user.display_name || "QQ " + user.platform_id;
      const role = user.role === "owner" ? " · owner" : "";
      const botName = user.effective_bot_name || user.bot_name || "";
      const bot = botName ? ` · ${botName}` : "";
      return `<option value="${user.id}">${esc(name)}${esc(bot)}（${esc(user.status)}${role}）</option>`;
    })
    .join("");
  const chosen =
    items.find((user) => user.id === preferredId) ||
    items.find((user) => user.role === "owner") ||
    items[0] ||
    null;
  if (!chosen) return null;
  select.value = String(chosen.id);
  return chosen.id;
}

function openModal(html) {
  $("#modalBody").innerHTML = html;
  $("#modal").classList.remove("hidden");
  const box = $("#modalBody").closest(".modal-box");
  if (box) box.scrollTop = 0;
}
function closeModal() { $("#modal").classList.add("hidden"); }
$("#modalClose").addEventListener("click", closeModal);
$("#modal").addEventListener("click", (event) => {
  if (event.target === $("#modal")) closeModal();
});

/* ---------------- navigation ---------------- */

function navigate() {
  const raw = location.hash.replace(/^#\/?/, "") || "chat";
  const normalized = LEGACY_ROUTES[raw] || raw;
  const page = ROUTES.includes(normalized) ? normalized : "chat";
  $$(".page").forEach((node) => node.classList.toggle("active", node.id === `page-${page}`));
  $$("#nav a").forEach((node) => node.classList.toggle("active", node.dataset.page === page));
  if (page === "overview") loadOverview();
  if (page === "users") loadUsersPage();
  if (page === "roles") loadRolesPage();
  if (page === "roleedit") loadRoleEditor();
  if (page === "voices") loadVoices();
  if (page === "knowledge") loadKnowledgePage();
  if (page === "claude") loadClaudePage();
  if (page === "plugins") loadPlugins();
}
window.addEventListener("hashchange", navigate);

/* ---------------- health badge ---------------- */

async function updateHealthBadge() {
  try {
    const health = await api("/api/health");
    const badge = $("#modelBadge");
    badge.textContent = health.mock ? "mock 模型" : health.model;
    badge.className = `badge ${health.mock ? "warn" : "ok"}`;
    if (health.bot_name) {
      appState.defaultBotName = health.bot_name;
    }
  } catch {
    const badge = $("#modelBadge");
    badge.textContent = "core 未连接";
    badge.className = "badge danger";
  }
}

/* ---------------- chat ---------------- */

const chat = {
  ws: null,
  timer: null,
  userId: null,
  botNames: {},
  init() {
    this.messages = $("#chatMessages");
    this.input = $("#chatInput");
    this.form = $("#chatForm");
    this.status = $("#chatStatus");
    this.userSelect = $("#chatUser");
    this.userSelect.addEventListener("change", () => {
      const value = Number(this.userSelect.value);
      if (!value || value === this.userId) return;
      this.userId = value;
      this.messages.innerHTML = "";
      this.connect();
    });
    this.form.addEventListener("submit", (event) => {
      event.preventDefault();
      this.send();
    });
    this.input.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        this.send();
      }
    });
    $("#stateBtn").addEventListener("click", () => this.showState());
    this.loadUsers();
  },
  async loadUsers() {
    try {
      const data = await api("/api/admin/users");
      const active = (data.items || []).filter((user) => user.status === "active");
      this.botNames = Object.fromEntries(
        active.map((user) => [user.id, user.effective_bot_name || user.bot_name || ""])
      );
      this.userSelect.innerHTML = active
        .map((user) => {
          const label =
            (user.display_name || user.platform_id) +
            (user.role === "owner" ? "（owner）" : "");
          return `<option value="${user.id}">${esc(label)}</option>`;
        })
        .join("");
      const current = active.find((user) => user.id === this.userId);
      const fallback =
        active.find((user) => user.role === "owner") || active[0] || null;
      const chosen = current || fallback;
      if (chosen) {
        this.userId = chosen.id;
        this.userSelect.value = String(chosen.id);
      }
    } catch (error) {
      toast(error.message, true);
    }
    this.connect();
  },
  connect() {
    if (this.ws) {
      try { this.ws.close(); } catch { /* ignore */ }
    }
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const query = this.userId ? `?user_id=${this.userId}` : "";
    this.ws = new WebSocket(`${proto}://${location.host}/ws${query}`);
    this.ws.addEventListener("open", () => this.setStatus(true));
    this.ws.addEventListener("close", () => {
      this.setStatus(false);
      clearTimeout(this.timer);
      this.timer = setTimeout(() => this.connect(), 3000);
    });
    this.ws.addEventListener("message", (event) => {
      let data;
      try { data = JSON.parse(event.data); } catch { return; }
      if (data.type === "history") {
        this.messages.innerHTML = "";
        data.messages.forEach((row) => this.add(row.role, row.text, row.channel, row.ts, row.audio_url));
      } else if (data.type === "assistant") {
        const msg = data.message || {};
        this.add("assistant", msg.text || "", msg.kind === "voice" ? "voice" : "text", Date.now() / 1000, msg.audio_url);
      } else if (data.type === "notice") {
        this.notice(data.message || "");
      } else if (data.type === "error") {
        this.notice(data.message || "出错了", true);
      }
    });
  },
  async refreshNames() {
    try {
      const data = await api("/api/admin/users");
      this.botNames = Object.fromEntries(
        (data.items || [])
          .filter((user) => user.status === "active")
          .map((user) => [user.id, user.effective_bot_name || user.bot_name || ""])
      );
    } catch { /* names are cosmetic */ }
  },
  setStatus(ok) {
    this.status.className = `status-dot ${ok ? "ok" : "bad"}`;
    this.status.innerHTML = `<i></i>${ok ? "已连接" : "已断开"}`;
  },
  send() {
    const text = this.input.value.trim();
    if (!text || !this.ws || this.ws.readyState !== WebSocket.OPEN) return;
    this.ws.send(JSON.stringify({ type: "message", text, id: crypto.randomUUID?.() || String(Date.now()) }));
    this.input.value = "";
  },
  add(role, text, channel, ts, audioUrl) {
    const wrap = document.createElement("div");
    wrap.className = `msg ${role}` + (channel === "voice" ? " voice" : "");
    const meta = document.createElement("span");
    meta.className = "meta";
    const who = role === "user" ? "你" : (this.botNames[this.userId] || appState.defaultBotName || "她");
    meta.textContent = who + (ts ? " · " + new Date(ts * 1000).toLocaleTimeString() : "");
    wrap.appendChild(meta);
    if (channel === "voice") {
      const tag = document.createElement("span");
      tag.className = "voice-tag";
      tag.textContent = "🎙 语音";
      wrap.appendChild(tag);
    }
    const body = document.createElement("span");
    body.textContent = text;
    wrap.appendChild(body);
    if (channel === "voice" && audioUrl) {
      const player = document.createElement("audio");
      player.className = "voice-player";
      player.controls = true;
      player.preload = "none";
      player.src = audioUrl;
      wrap.appendChild(player);
    }
    this.messages.appendChild(wrap);
    this.messages.scrollTop = this.messages.scrollHeight;
  },
  notice(text, isError = false) {
    const node = document.createElement("div");
    node.className = isError ? "error" : "notice";
    node.textContent = text;
    this.messages.appendChild(node);
    this.messages.scrollTop = this.messages.scrollHeight;
  },
  async showState() {
    try {
      const query = this.userId ? `?user_id=${this.userId}` : "";
      const data = await api(`/api/state${query}`);
      openModal(`<h2 style="margin-top:0">当前状态</h2><pre>${esc(JSON.stringify(data, null, 2))}</pre>`);
    } catch (error) {
      toast(error.message, true);
    }
  },
};

/* ---------------- overview ---------------- */

let overviewTab = "status";

function setOverviewTab(tab) {
  overviewTab = tab;
  $$("#overviewTabs button[data-opanel]").forEach((button) =>
    button.classList.toggle("active", button.dataset.opanel === tab)
  );
  $$(".opanel[data-opanel]").forEach((panel) =>
    panel.classList.toggle("hidden", panel.dataset.opanel !== tab)
  );
}

async function loadOverview() {
  const root = $("#overviewContent");
  root.innerHTML = `<div class="card"><p class="hint">加载中…</p></div>`;
  try {
    const data = await api("/api/admin/overview");
    const services = data.services;
    const onebot = services.onebot || {};
    const voice = services.tts_voice;
    const usage = data.usage || {};
    const usageValue = (key) => Number(usage?.[key]?.total_tokens || 0).toLocaleString();
    root.innerHTML = `
      <div class="subtabs" id="overviewTabs">
        <button type="button" data-opanel="status">状态</button>
        <button type="button" data-opanel="usage">Token 用量</button>
        <button type="button" data-opanel="settings">全局默认值</button>
        <button type="button" data-opanel="logs">日志</button>
      </div>
      <div class="opanel" data-opanel="status">
        <div class="stats-grid">
          <div class="stat-card">
            <h3>Token 用量（全局）</h3>
            <div class="stat-line"><span>今天</span><span>${usageValue("today")}</span></div>
            <div class="stat-line"><span>近 7 天</span><span>${usageValue("7d")}</span></div>
            <div class="stat-line"><span>近 30 天</span><span>${usageValue("30d")}</span></div>
            <div class="stat-line"><span>全部</span><span>${usageValue("all")}</span></div>
            <button class="btn small" id="overviewUsageShortcut" type="button" style="margin-top:8px">查看用量明细</button>
          </div>
          <div class="stat-card">
            <h3>服务</h3>
            <div class="stat-line"><span>聊天模型</span><span>${esc(data.settings.model)}${data.settings.mock ? "（mock）" : ""}</span></div>
            <div class="stat-line"><span>视觉模型</span><span>${esc(data.settings.vision_model)}</span></div>
            <div class="stat-line"><span>TTS</span><span>${services.tts ? "可用" : "未配置"}</span></div>
            <div class="stat-line"><span>当前音色</span><span>${voice ? esc(`${voice.name}（${voice.provider}/${voice.mode}）`) : "无"}</span></div>
            <div class="stat-line"><span>ASR</span><span>${services.asr ? "可用" : "未配置"}</span></div>
          </div>
          <div class="stat-card">
            <h3>QQ / OneBot</h3>
            <div class="stat-line"><span>启用</span><span>${onebot.enabled ? "是" : "否"}</span></div>
            <div class="stat-line"><span>连接</span><span>${onebot.connected ? "已连接" : "未连接"}</span></div>
            <div class="stat-line"><span>登录小号</span><span>${esc(onebot.self_id || "—")}</span></div>
            <div class="stat-line"><span>主人 QQ</span><span>${esc(onebot.owner_qq || "—")}</span></div>
            <div class="stat-line"><span>活跃用户</span><span>${data.users ? data.users.active : "—"}</span></div>
            <div class="stat-line"><span>待批准</span><span>${data.users ? data.users.pending : "—"}</span></div>
          </div>
          <div class="stat-card">
            <h3>数据</h3>
            <div class="stat-line"><span>消息总数</span><span>${data.db.messages}</span></div>
            <div class="stat-line"><span>今日消息</span><span>${data.db.today}</span></div>
            <div class="stat-line"><span>数据库</span><span>${fmtBytes(data.db.bytes)}</span></div>
            <div class="stat-line"><span>媒体文件</span><span>${fmtBytes(data.media.bytes)}</span></div>
            <div class="stat-line"><span>待触发思考</span><span>${data.scheduler.pending_thoughts}</span></div>
          </div>
          <div class="stat-card">
            <h3>运行与错误</h3>
            <div class="stat-line"><span>主动消息</span><span>${data.scheduler.proactive ? "开启" : "关闭"}</span></div>
            <div class="stat-line"><span>最近错误</span><span>${esc(data.last_error || "无")}</span></div>
          </div>
        </div>
      </div>
      <div class="opanel hidden" data-opanel="usage">
        <div id="overviewUsage" class="stack"><div class="card"><p class="hint">加载 Token 用量…</p></div></div>
      </div>
      <div class="opanel hidden" data-opanel="settings">
        <div id="overviewSettings" class="stack"><div class="card"><p class="hint">加载全局默认值…</p></div></div>
      </div>
      <div class="opanel hidden" data-opanel="logs">
        <div class="card">
          <div class="row" style="justify-content:space-between;margin-bottom:10px">
            <h2 style="margin:0">最近日志</h2>
            <button class="btn small" id="overviewLogRefresh" type="button">刷新日志</button>
          </div>
          <div class="log-box" id="overviewLogs">${esc((data.logs || []).join("\n") || "（暂无日志）")}</div>
        </div>
      </div>`;
    $$("#overviewTabs button[data-opanel]").forEach((button) => {
      button.addEventListener("click", () => setOverviewTab(button.dataset.opanel));
    });
    $("#overviewUsageShortcut").addEventListener("click", () => setOverviewTab("usage"));
    $("#overviewLogRefresh").addEventListener("click", async () => {
      try {
        const logs = await api("/api/admin/logs?lines=120");
        $("#overviewLogs").textContent = logs.text || "（暂无日志）";
      } catch (error) { toast(error.message, true); }
    });
    setOverviewTab(overviewTab);
    await Promise.all([
      loadSettings("#overviewSettings"),
      loadGlobalUsage(),
    ]);
  } catch (error) {
    root.innerHTML = `<div class="card"><p class="error">${esc(error.message)}</p></div>`;
  }
}

/* ---------------- users ---------------- */

const USER_STATUS_LABEL = {
  active: ["已启用", "ok"],
  pending: ["待批准", "warn"],
  blocked: ["已禁用", "danger"],
};

async function loadUsersPage() {
  const root = $("#usersContent");
  const detail = $("#userDetail");
  if (detail) {
    detail.classList.add("hidden");
    $("#page-users").appendChild(detail);
  }
  root.innerHTML = `<div class="card"><p class="hint">加载中…</p></div>`;
  try {
    const data = await api("/api/admin/users");
    renderUsersPage(data.items || []);
  } catch (error) {
    root.innerHTML = `<div class="card"><p class="error">${esc(error.message)}</p></div>`;
  }
}

function positionUserDetail() {
  const detail = $("#userDetail");
  if (!detail) return;
  if (!userConfigUserId) {
    detail.classList.add("hidden");
    return;
  }
  const card = document.querySelector(`[data-user-card="${userConfigUserId}"]`);
  if (!card) {
    detail.classList.add("hidden");
    return;
  }
  card.insertAdjacentElement("afterend", detail);
  detail.classList.remove("hidden");
}

function renderUsersPage(items) {
  const root = $("#usersContent");
  const list = items.length
    ? items.map((user) => {
        const [statusLabel, statusClass] = USER_STATUS_LABEL[user.status] || [user.status, ""];
        const last = user.last_contact_at
          ? new Date(user.last_contact_at * 1000).toLocaleString()
          : "—";
        const badges = [
          `<span class="badge ${statusClass}">${statusLabel}</span>`,
          user.role === "owner" ? `<span class="badge accent">owner</span>` : "",
          user.persona_role_name ? `<span class="badge">角色 ${esc(user.persona_role_name)}</span>` : "",
          user.voice_profile_name ? `<span class="badge">音色 ${esc(user.voice_profile_name)}</span>` : "",
          `<span class="badge">QQ ${esc(user.platform_id)}</span>`,
        ].join("");
        return `
          <section class="card user-card" data-user-card="${user.id}">
            <div class="voice-head">
              <div>
                <h2>${esc(user.display_name || "QQ " + user.platform_id)}</h2>
                <div class="voice-meta">${badges}</div>
                <p class="hint" style="margin-top:6px">
                  消息 ${user.message_count} 条 · 待触发 ${user.pending_thoughts} 条 · 最近联系 ${esc(last)}
                </p>
              </div>
              <span class="badge accent">点击展开</span>
            </div>
          </section>`;
      }).join("")
    : `<div class="card"><p class="hint">还没有用户。未知 QQ 发来私聊后会自动出现在这里（pending）；也可以点右上角「添加用户」。</p></div>`;

  root.innerHTML = `<div class="stack" id="userList">${list}</div>`;
  positionUserDetail();

  root.onclick = async (event) => {
    if (event.target.closest("#userDetail")) return;
    const card = event.target.closest("[data-user-card]");
    if (!card) return;
    const userId = Number(card.dataset.userCard);
    const detail = $("#userDetail");
    if (userConfigUserId === userId && detail && !detail.classList.contains("hidden")) {
      userConfigUserId = null;
      detail.classList.add("hidden");
      return;
    }
    openUserDetail(userId, "config");
  };
}

function openAddUserModal() {
  openModal(`
    <h2 style="margin-top:0">添加用户</h2>
    <p class="hint">只有启用状态的 QQ 私聊才会被回复；未知 QQ 会先进入 pending，不会自动回复。</p>
    <form id="addUserForm">
      <div class="create-grid">
        <label class="field"><span>QQ 号</span><input name="platform_id" inputmode="numeric" placeholder="纯数字"></label>
        <label class="field"><span>备注</span><input name="display_name" placeholder="可选"></label>
      </div>
      <div class="row" style="margin-top:14px">
        <button class="btn primary" type="submit">添加并启用</button>
      </div>
    </form>
  `);
  $("#addUserForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const formData = new FormData(form);
    const platformId = String(formData.get("platform_id") || "").trim();
    if (!/^\d+$/.test(platformId)) {
      toast("QQ 号必须是纯数字", true);
      return;
    }
    const submit = form.querySelector('button[type="submit"]');
    submit.disabled = true;
    try {
      await api("/api/admin/users", {
        method: "POST",
        body: {
          platform_id: platformId,
          display_name: String(formData.get("display_name") || ""),
          status: "active",
        },
      });
      toast("用户已添加");
      closeModal();
      await loadUsersPage();
      await chat.loadUsers();
    } catch (error) {
      toast(error.message, true);
    } finally {
      submit.disabled = false;
    }
  });
}

function openDeleteUserModal(user) {
  const name = user.display_name || "QQ " + user.platform_id;
  openModal(`
    <h2 style="margin-top:0">删除用户及全部数据</h2>
    <p class="sync-meta">将删除 ${esc(name)}（QQ ${esc(user.platform_id)}）的消息、长期记忆、标签、话题、待触发、知识笔记、用户级功能开关/数值、模型设置、token 用量和提示词目录。删除前会先写入 private/archive 的 JSON 归档。</p>
    <p class="sync-meta">这个操作不可在界面里撤销。</p>
    <label class="field"><span>输入 QQ 号确认</span><input id="deleteUserConfirm" autocomplete="off" inputmode="numeric" placeholder="${esc(user.platform_id)}"></label>
    <div class="row wrap" style="margin-top:16px">
      <button class="btn danger" id="deleteUserConfirmBtn" type="button">删除该用户及数据</button>
    </div>
  `);
  $("#deleteUserConfirmBtn").addEventListener("click", async () => {
    const button = $("#deleteUserConfirmBtn");
    const confirm = $("#deleteUserConfirm").value.trim();
    if (confirm !== String(user.platform_id)) {
      toast("QQ 号不匹配", true);
      return;
    }
    button.disabled = true;
    try {
      const data = await api(`/api/admin/users/${user.id}`, {
        method: "DELETE",
        body: { confirm },
      });
      const counts = data.result?.counts || {};
      toast(`已删除用户，消息 ${counts.messages || 0} 条已清理`);
      closeModal();
      if (userConfigUserId === user.id) userConfigUserId = null;
      if (memoryPreferredUserId === user.id) memoryPreferredUserId = null;
      if (knowledgeUserId === user.id) knowledgeUserId = null;
      await chat.loadUsers();
      if (location.hash === "#/users") {
        await loadUsersPage();
      } else {
        location.hash = "#/users";
        await loadUsersPage();
      }
    } catch (error) {
      toast(error.message, true);
      button.disabled = false;
    }
  });
}

/* ---------------- roles ---------------- */

let roleData = { items: [], default_modules: [] };
let roleEditId = null;
let roleModules = [];

async function loadRolesPage() {
  const root = $("#rolesContent");
  root.innerHTML = `<div class="card"><p class="sync-meta">加载中…</p></div>`;
  try {
    roleData = await api("/api/admin/roles");
    renderRolesPage();
    await loadPromptReviews();
  } catch (error) {
    root.innerHTML = `<div class="card"><p class="error">${esc(error.message)}</p></div>`;
  }
}

async function loadPromptReviews() {
  const root = $("#rolesContent");
  if (!root) return;
  let data;
  try {
    data = await api("/api/admin/prompt-reviews?status=pending");
  } catch (error) {
    return;
  }
  const items = data.items || [];
  if (!items.length) return;
  const cards = items.map((item) => {
    const user = item.display_name || item.platform_id || `用户 ${item.user_id}`;
    const changes = (item.changes || []).map((text) => `<span class="badge">${esc(text)}</span>`).join("");
    const evidence = (item.evidence || []).map((text) => `<span class="badge">${esc(text)}</span>`).join("");
    return `
      <div class="memory-item">
        <div class="memory-item-head">
          <div>
            <div class="row wrap" style="gap:8px">
              <strong>${esc(user)} · 关系复盘</strong>
              <span class="badge accent">置信度 ${Math.round(Number(item.confidence || 0) * 100)}%</span>
              <span class="badge">${esc(formatTs(item.ts))}</span>
            </div>
            ${changes ? `<div class="row wrap" style="gap:6px;margin-top:6px">${changes}</div>` : ""}
          </div>
          <div class="memory-actions">
            <button class="btn small primary" data-review-apply="${item.id}" type="button">应用建议</button>
            <button class="btn small" data-review-dismiss="${item.id}" type="button">忽略</button>
          </div>
        </div>
        ${item.proposed_notes ? `<p class="sync-meta" style="margin:8px 0 2px">关系近况建议</p><div class="memory-text" style="white-space:pre-wrap">${esc(item.proposed_notes)}</div>` : ""}
        ${item.proposed_persona ? `<p class="sync-meta" style="margin:10px 0 2px">「近期人设」建议</p><div class="memory-text" style="white-space:pre-wrap">${esc(item.proposed_persona)}</div>` : ""}
        ${item.proposed_content ? `<p class="sync-meta" style="margin:10px 0 2px">「长期关系与相处」提示块建议</p><div class="memory-text" style="white-space:pre-wrap">${esc(item.proposed_content)}</div>` : ""}
        ${evidence ? `<div class="row wrap" style="gap:6px;margin-top:8px">${evidence}</div>` : ""}
      </div>`;
  }).join("");
  const section = document.createElement("section");
  section.className = "card";
  section.innerHTML = `
    <div class="row wrap" style="justify-content:space-between;align-items:flex-start">
      <div>
        <h2>待确认的关系复盘</h2>
        <p class="sync-meta">定期任务更新关系近况、「长期关系与相处」提示块，并增量维护角色模块「近期人设」；核心人设、原则和边界不会被自动修改。</p>
      </div>
    </div>
    <div class="memory-list" style="margin-top:12px">${cards}</div>`;
  root.appendChild(section);
  $$("[data-review-apply]", section).forEach((button) => {
    button.addEventListener("click", async () => {
      if (!confirm("应用这次关系复盘建议？")) return;
      try {
        await api(`/api/admin/prompt-reviews/${button.dataset.reviewApply}/apply`, { method: "POST", body: {} });
        toast("已应用关系复盘");
        await loadRolesPage();
      } catch (error) {
        toast(error.message, true);
      }
    });
  });
  $$("[data-review-dismiss]", section).forEach((button) => {
    button.addEventListener("click", async () => {
      try {
        await api(`/api/admin/prompt-reviews/${button.dataset.reviewDismiss}/dismiss`, { method: "POST", body: {} });
        toast("已忽略");
        await loadRolesPage();
      } catch (error) {
        toast(error.message, true);
      }
    });
  });
}

function renderRolesPage() {
  const root = $("#rolesContent");
  const items = roleData.items || [];
  if (!items.length) {
    root.innerHTML = `<div class="card"><p class="sync-meta">还没有角色。点右上角「新建角色」，按模块搭建人设和提示词。</p></div>`;
    return;
  }
  const rows = items.map((role) => `
    <div class="memory-item">
      <div class="memory-item-head">
        <div>
          <div class="row wrap" style="gap:8px">
            <strong>${esc(role.name)}</strong>
            <span class="badge accent">${esc(role.bot_name || role.name)}</span>
            <span class="badge">${role.module_count || 0} 个模块</span>
            <span class="badge">${role.user_count || 0} 个用户</span>
          </div>
          <p class="sync-meta" style="margin-top:4px">${esc(role.description || "没有说明")}</p>
        </div>
        <div class="memory-actions">
          <button class="btn small primary" data-role-edit="${role.id}" type="button">编辑</button>
          <button class="btn small" data-role-copy="${role.id}" type="button">复制</button>
          <button class="btn small danger" data-role-delete="${role.id}" type="button">删除</button>
        </div>
      </div>
    </div>`).join("");
  root.innerHTML = `<section class="card"><div class="memory-list">${rows}</div></section>`;
  $$("[data-role-edit]", root).forEach((button) => {
    button.addEventListener("click", () => openRoleEditor(Number(button.dataset.roleEdit)));
  });
  $$("[data-role-copy]", root).forEach((button) => {
    button.addEventListener("click", () => copyRole(button.dataset.roleCopy));
  });
  $$("[data-role-delete]", root).forEach((button) => {
    button.addEventListener("click", () => deleteRole(button.dataset.roleDelete));
  });
}

function openRoleEditor(roleId) {
  roleEditId = roleId || null;
  location.hash = "#/roleedit";
}

async function loadRoleEditor() {
  const root = $("#roleEditContent");
  $("#roleEditSave").disabled = false;
  root.innerHTML = `<div class="card"><p class="sync-meta">加载中…</p></div>`;
  try {
    if (!roleData.default_modules || !roleData.default_modules.length) {
      roleData = await api("/api/admin/roles");
    }
    if (roleEditId) {
      const data = await api(`/api/admin/roles/${roleEditId}`);
      const role = data.role || {};
      $("#roleEditTitle").textContent = `编辑角色：${role.name || ""}`;
      roleModules = (role.modules || []).map((module) => ({
        title: module.title || "",
        content: module.content || "",
      }));
      renderRoleEditor(role);
    } else {
      $("#roleEditTitle").textContent = "新建角色";
      roleModules = (roleData.default_modules || []).map((module) => ({
        title: module.title || "",
        content: module.content || "",
      }));
      renderRoleEditor({ name: "", bot_name: "", description: "" });
    }
  } catch (error) {
    root.innerHTML = `<div class="card"><p class="error">${esc(error.message)}</p></div>`;
  }
}

function renderRoleEditor(role) {
  const root = $("#roleEditContent");
  root.innerHTML = `
    <section class="card">
      <h2>角色信息</h2>
      <div class="settings-grid">
        <label class="field"><span>角色名（管理用）</span><input id="roleName" maxlength="40" value="${esc(role.name || "")}" placeholder="例如：doki"></label>
        <label class="field"><span>角色名（聊天里显示）</span><input id="roleBotName" maxlength="32" value="${esc(role.bot_name || "")}" placeholder="例如：doki"></label>
        <label class="field full"><span>说明</span><input id="roleDescription" maxlength="300" value="${esc(role.description || "")}" placeholder="可选"></label>
      </div>
    </section>
    <section class="card">
      <div class="row wrap" style="justify-content:space-between;align-items:flex-start">
        <div>
          <h2>提示词模块</h2>
          <p class="sync-meta">按顺序拼接成角色 system prompt；可用占位符 {bot_name}、{user_name}。工具与发消息协议由系统自动追加。</p>
        </div>
        <button class="btn" id="roleAddModule" type="button">新增模块</button>
      </div>
      <div id="roleModuleList" class="stack" style="margin-top:12px"></div>
    </section>
    <div class="row wrap" style="justify-content:flex-end">
      <button class="btn primary" id="roleEditorSave" type="button">保存角色</button>
    </div>
  `;
  renderRoleModules();
  $("#roleAddModule").addEventListener("click", () => {
    collectRoleModules();
    roleModules.push({ title: `模块 ${roleModules.length + 1}`, content: "" });
    renderRoleModules();
  });
  $("#roleEditorSave").addEventListener("click", saveRoleEditor);
}

function moduleBlockHtml(module, index) {
  return `
    <section class="role-module" data-index="${index}">
      <div class="row wrap" style="justify-content:space-between;gap:8px">
        <input class="role-module-title" data-module-title maxlength="80" value="${esc(module.title || "")}" placeholder="模块名称，例如：人设 / 说话风格 / 背景">
        <div class="row" style="gap:6px">
          <button class="btn small" data-module-up type="button" ${index === 0 ? "disabled" : ""}>上移</button>
          <button class="btn small" data-module-down type="button" ${index === roleModules.length - 1 ? "disabled" : ""}>下移</button>
          <button class="btn small danger" data-module-remove type="button">删除</button>
        </div>
      </div>
      <textarea data-module-content rows="8" spellcheck="false" placeholder="这个模块的提示词内容…">${esc(module.content || "")}</textarea>
    </section>`;
}

function renderRoleModules() {
  const list = $("#roleModuleList");
  list.innerHTML = roleModules.length
    ? roleModules.map((module, index) => moduleBlockHtml(module, index)).join("")
    : `<p class="sync-meta">还没有模块。角色会退回内置默认人设；建议至少保留一个「人设」模块。</p>`;
  $$("[data-module-up]", list).forEach((button) => {
    button.addEventListener("click", () => moveModule(Number(button.closest("[data-index]").dataset.index), -1));
  });
  $$("[data-module-down]", list).forEach((button) => {
    button.addEventListener("click", () => moveModule(Number(button.closest("[data-index]").dataset.index), 1));
  });
  $$("[data-module-remove]", list).forEach((button) => {
    button.addEventListener("click", () => removeModule(Number(button.closest("[data-index]").dataset.index)));
  });
}

function collectRoleModules() {
  roleModules = $$("#roleModuleList [data-index]").map((block) => ({
    title: block.querySelector("[data-module-title]").value.trim(),
    content: block.querySelector("[data-module-content]").value,
  }));
}

function moveModule(index, delta) {
  collectRoleModules();
  const target = index + delta;
  if (target < 0 || target >= roleModules.length) return;
  const [item] = roleModules.splice(index, 1);
  roleModules.splice(target, 0, item);
  renderRoleModules();
}

function removeModule(index) {
  collectRoleModules();
  roleModules.splice(index, 1);
  renderRoleModules();
}

async function saveRoleEditor() {
  collectRoleModules();
  const name = $("#roleName").value.trim();
  const botName = $("#roleBotName").value.trim();
  const description = $("#roleDescription").value.trim();
  if (!name) { toast("角色名不能为空", true); return; }
  const modules = roleModules
    .map((module) => ({ title: module.title.trim(), content: module.content.trim() }))
    .filter((module) => module.content);
  if (!modules.length) { toast("至少给一个模块写提示词内容", true); return; }
  const buttons = [$("#roleEditSave"), $("#roleEditorSave")].filter(Boolean);
  buttons.forEach((button) => { button.disabled = true; });
  try {
    const payload = { name, bot_name: botName, description, modules };
    if (roleEditId) {
      await api(`/api/admin/roles/${roleEditId}`, { method: "PUT", body: payload });
      toast("角色已保存，下一轮生效");
    } else {
      await api("/api/admin/roles", { method: "POST", body: payload });
      toast("角色已创建");
    }
    roleEditId = null;
    location.hash = "#/roles";
  } catch (error) {
    toast(error.message, true);
    buttons.forEach((button) => { button.disabled = false; });
  }
}

async function copyRole(roleId) {
  const role = (roleData.items || []).find((item) => item.id === Number(roleId));
  if (!role) return;
  try {
    await api("/api/admin/roles", {
      method: "POST",
      body: {
        name: `${role.name} 副本`,
        bot_name: role.bot_name || role.name,
        description: role.description || "",
        copy_from_role_id: role.id,
      },
    });
    toast("角色已复制");
    await loadRolesPage();
  } catch (error) { toast(error.message, true); }
}

async function deleteRole(roleId) {
  const role = (roleData.items || []).find((item) => item.id === Number(roleId));
  if (!role) return;
  if (!confirm(`删除角色「${role.name}」？如果有用户正在使用，需要先改派。`)) return;
  try {
    await api(`/api/admin/roles/${role.id}`, { method: "DELETE" });
    toast("角色已删除");
    await loadRolesPage();
  } catch (error) { toast(error.message, true); }
}

$("#roleNew").addEventListener("click", () => openRoleEditor(null));
$("#roleEditBack").addEventListener("click", () => { roleEditId = null; location.hash = "#/roles"; });
$("#roleEditSave").addEventListener("click", saveRoleEditor);

/* ---------------- user config ---------------- */

let userConfigUserId = null;
let userDetailTab = "config";
let userConfigSubTab = "base";

function openUserDetail(userId, tab = "config") {
  const nextId = Number(userId) || null;
  if (nextId !== userConfigUserId) userConfigSubTab = "base";
  userConfigUserId = nextId;
  if (!userConfigUserId) {
    $("#userDetail").classList.add("hidden");
    return;
  }
  memoryPreferredUserId = userConfigUserId;
  userDetailTab = tab;
  positionUserDetail();
  $("#userDetail").classList.remove("hidden");
  $$("#userTabs button[data-utab]").forEach((button) =>
    button.classList.toggle("active", button.dataset.utab === tab)
  );
  $("#userConfigContent").classList.toggle("hidden", tab !== "config");
  $("#memoryContent").classList.toggle("hidden", tab !== "memory");
  $("#usageContent").classList.toggle("hidden", tab !== "usage");
  $("#userDetail").scrollIntoView({ behavior: "smooth", block: "start" });
  if (tab === "config") loadUserConfigData(userConfigUserId);
  if (tab === "memory") loadMemoryData(userConfigUserId);
  if (tab === "usage") loadUsageData(userConfigUserId);
}

function setUserConfigSubTab(tab) {
  userConfigSubTab = tab || "base";
  $$("#userConfigTabs button[data-uctab]").forEach((button) =>
    button.classList.toggle("active", button.dataset.uctab === userConfigSubTab)
  );
  $$("[data-ucpanel]").forEach((panel) =>
    panel.classList.toggle("hidden", panel.dataset.ucpanel !== userConfigSubTab)
  );
}

async function loadUserConfigData(userId) {
  const root = $("#userConfigContent");
  try {
    const data = await api(`/api/admin/users/${userId}/config`);
    if (userConfigUserId !== Number(userId)) return;
    renderUserConfig(data);
  } catch (error) {
    root.innerHTML = `<div class="card"><p class="error">${esc(error.message)}</p></div>`;
  }
}

function renderUserConfig(data) {
  const root = $("#userConfigContent");
  const user = data.user || {};
  const role = (data.roles || []).find((item) => item.id === user.persona_role_id);
  const explicitVoice = user.voice_profile_id || 0;
  const effectiveVoiceName = data.effective_voice_name || "";
  const roleOptions = [
    `<option value="0">不分配（使用内置默认人设和默认角色名）</option>`,
    ...(data.roles || []).map((item) => `<option value="${item.id}" ${item.id === user.persona_role_id ? "selected" : ""}>${esc(item.name)} · ${esc(item.bot_name || item.name)}</option>`),
  ].join("");
  const voiceOptions = [
    `<option value="0" ${explicitVoice ? "" : "selected"}>使用默认音色${effectiveVoiceName && !explicitVoice ? `（当前：${esc(effectiveVoiceName)}）` : ""}</option>`,
    ...(data.voices || []).map((item) => `<option value="${item.id}" ${item.id === explicitVoice ? "selected" : ""}>${esc(item.name)} · ${esc(item.provider)}/${esc(item.mode)}${item.assigned_users ? ` · ${item.assigned_users} 人` : ""}</option>`),
  ].join("");
  const rolePlugin = (data.plugins || []).find((plugin) => plugin.id === "role");
  const voicePlugin = (data.plugins || []).find((plugin) => plugin.id === "voice");
  const roleFeatureOff = rolePlugin && !rolePlugin.effective;
  const voiceFeatureOff = voicePlugin && !voicePlugin.effective;
  const roleName = role ? `${role.name}（${role.bot_name || role.name}）` : "未分配";
  const featureRows = (data.plugins || []).map((plugin) => {
    const globalOff = !plugin.global_enabled;
    const disabled = globalOff || !plugin.available ? "disabled" : "";
    const status = globalOff
      ? (plugin.started ? "全局缺少配置" : "全局未启用")
      : plugin.available
        ? "全局已启用"
        : "缺少配置";
    const override = plugin.override === null || plugin.override === undefined
      ? "跟随全局"
      : plugin.override ? "单独启用" : "单独停用";
    return `
      <div class="plugin-row" data-config-plugin="${esc(plugin.id)}">
        <div class="plugin-main">
          <div class="plugin-title"><h3>${esc(plugin.name)}</h3><span class="badge ${plugin.effective ? "ok" : "warn"}">${plugin.effective ? "生效" : "不生效"}</span><span class="badge">${status}</span></div>
          <p class="plugin-desc">${esc(plugin.description || "")}</p>
          <p class="plugin-meta">${override}</p>
        </div>
        <div class="plugin-side">
          <label class="switch"><input type="checkbox" data-user-plugin="${esc(plugin.id)}" ${plugin.effective ? "checked" : ""} ${disabled}><span>启用</span></label>
          <button class="btn small" data-user-plugin-settings="${esc(plugin.id)}" type="button">数值</button>
          ${plugin.override === null || plugin.override === undefined ? "" : `<button class="btn small" data-user-plugin-inherit="${esc(plugin.id)}" type="button">跟随全局</button>`}
        </div>
      </div>`;
  }).join("");
  root.innerHTML = `
    <section class="card">
      <div class="row wrap" style="justify-content:space-between;align-items:flex-start">
        <div>
          <h2>${esc(user.display_name || "QQ " + user.platform_id)}</h2>
          <p class="sync-meta">QQ ${esc(user.platform_id)} · 当前角色 ${esc(roleName)} · 当前显示名 ${esc(data.effective_bot_name || "—")}</p>
        </div>
        <div class="row wrap" style="gap:8px">
          <span class="badge ${user.status === "active" ? "ok" : "warn"}">${esc(user.status)}</span>
          ${user.status !== "active" ? `<button class="btn small primary" data-user-status="active" type="button">启用</button>` : ""}
          ${user.role !== "owner" && user.status !== "blocked" ? `<button class="btn small danger" data-user-status="blocked" type="button">禁用</button>` : ""}
          ${user.role !== "owner" && user.status === "blocked" ? `<button class="btn small" data-user-status="pending" type="button">转为待批准</button>` : ""}
          ${user.role === "owner" ? "" : '<button class="btn small danger" id="userConfigDelete" type="button">删除用户</button>'}
        </div>
      </div>
    </section>
    <div class="subtabs" id="userConfigTabs">
      <button type="button" data-uctab="base">角色与音色</button>
      <button type="button" data-uctab="plugins">功能与数值</button>
      <button type="button" data-uctab="model">模型与 API</button>
      <button type="button" data-uctab="knowledge">知识预设</button>
    </div>
    <section class="card uc-panel" data-ucpanel="base">
      <h2>角色</h2>
      <p class="sync-meta">角色的人设、提示词模块和聊天显示名都由角色库决定；用户只分配角色，不再单独编辑提示词。</p>
      <div class="settings-grid">
        <label class="field"><span>分配角色</span><select id="userConfigRole">${roleOptions}</select></label>
      </div>
      ${role ? `<p class="sync-meta" style="margin-top:8px">当前角色 ${esc(role.name)} · ${role.module_count || 0} 个提示词模块 · 显示名 ${esc(role.bot_name || role.name)}</p>` : ""}
      ${roleFeatureOff ? '<p class="sync-meta">该用户的角色插件已关闭：分配的角色暂不生效，恢复角色插件后生效。</p>' : ""}
      <div class="row wrap" style="margin-top:12px">
        <button class="btn primary" id="userConfigSaveRole" type="button">保存角色</button>
        <button class="btn" id="userConfigOpenRoles" type="button">打开角色库</button>
      </div>
    </section>
    <section class="card uc-panel" data-ucpanel="base">
      <h2>音色</h2>
      <p class="sync-meta">音色库由管理员维护；这里给用户选择一套。选择“使用默认音色”时取音色库最早的一套。</p>
      ${voiceFeatureOff ? '<p class="sync-meta">该用户的语音插件已关闭：不会合成语音，入站语音也不会转写。恢复语音插件后生效。</p>' : ""}
      <div class="settings-grid">
        <label class="field"><span>分配音色</span><select id="userConfigVoice">${voiceOptions}</select></label>
      </div>
      <div class="row wrap" style="margin-top:12px">
        <button class="btn primary" id="userConfigSaveVoice" type="button">保存音色</button>
        <button class="btn" id="userConfigVoiceLibrary" type="button">打开音色库</button>
      </div>
    </section>
    <section class="card uc-panel hidden" data-ucpanel="plugins">
      <h2>功能开关</h2>
      <p class="sync-meta">全局停用是硬上限；全局启用时，可以按用户关闭记忆、语音、联网、角色、主动、自习、梗百科。关闭角色插件后该用户使用内置默认人设。</p>
      <div class="plugin-list">${featureRows}</div>
    </section>
    <section class="card uc-panel hidden" data-ucpanel="model" id="userCoreSettings">
      <h2>模型 API 与生成参数</h2>
      <p class="sync-meta">留空的文本/密钥继承全局默认；数值项会覆盖全局默认。保存后下一轮对话生效。</p>
      <div id="userCoreSettingsBody"><p class="hint">加载中…</p></div>
    </section>
    <section class="card uc-panel hidden" data-ucpanel="knowledge" id="userKnowledgePreset">
      <div class="row wrap" style="justify-content:space-between;align-items:flex-start">
        <div>
          <h2>知识预设</h2>
          <p class="sync-meta">从全局知识库挑选条目，复制为该用户的知识；新用户可以先预设一批背景知识。</p>
        </div>
        <button class="btn" id="userKnowledgePresetOpen" type="button">选择知识条目</button>
      </div>
    </section>
  `;

  $("#userConfigSaveRole").addEventListener("click", async () => {
    const button = $("#userConfigSaveRole");
    button.disabled = true;
    try {
      await api(`/api/admin/users/${user.id}/config`, {
        method: "PUT",
        body: {
          persona_role_id: Number($("#userConfigRole").value || 0),
        },
      });
      toast("角色分配已保存");
      await loadUserConfigData(user.id);
      await chat.refreshNames();
    } catch (error) {
      toast(error.message, true);
      button.disabled = false;
    }
  });
  $("#userConfigOpenRoles").addEventListener("click", () => { location.hash = "#/roles"; });
  const deleteUserBtn = $("#userConfigDelete");
  if (deleteUserBtn) deleteUserBtn.addEventListener("click", () => openDeleteUserModal(user));
  $("#userConfigSaveVoice").addEventListener("click", async () => {
    const button = $("#userConfigSaveVoice");
    button.disabled = true;
    try {
      await api(`/api/admin/users/${user.id}/config`, {
        method: "PUT",
        body: { voice_profile_id: Number($("#userConfigVoice").value || 0) },
      });
      toast("音色分配已保存");
      await loadUserConfigData(user.id);
    } catch (error) {
      toast(error.message, true);
      button.disabled = false;
    }
  });
  $("#userConfigVoiceLibrary").addEventListener("click", () => { location.hash = "#/voices"; });
  $("#userKnowledgePresetOpen").addEventListener("click", () =>
    openKnowledgePreset(user.id)
  );
  $$("[data-user-plugin-settings]", root).forEach((button) => {
    button.addEventListener("click", () => {
      const plugin = (data.plugins || []).find(
        (item) => item.id === button.dataset.userPluginSettings
      );
      openUserPluginSettings(user.id, plugin);
    });
  });
  loadUserCoreSettings(user.id);
  setUserConfigSubTab(userConfigSubTab);
  $$("#userConfigTabs button[data-uctab]").forEach((button) => {
    button.addEventListener("click", () => setUserConfigSubTab(button.dataset.uctab));
  });
  $$("[data-user-status]", root).forEach((button) => {
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        await api(`/api/admin/users/${user.id}/status`, {
          method: "POST",
          body: { status: button.dataset.userStatus },
        });
        toast("用户状态已更新");
        await chat.loadUsers();
        await loadUsersPage();
        await loadUserConfigData(user.id);
      } catch (error) {
        toast(error.message, true);
        button.disabled = false;
      }
    });
  });
  $$("[data-user-plugin]", root).forEach((input) => {
    input.addEventListener("change", async () => {
      const pluginId = input.dataset.userPlugin;
      input.disabled = true;
      try {
        await api(`/api/admin/users/${user.id}/features/${encodeURIComponent(pluginId)}`, {
          method: "PUT",
          body: { enabled: input.checked },
        });
        toast("功能开关已保存");
        if (pluginId === "role") await chat.refreshNames();
        await loadUserConfigData(user.id);
      } catch (error) {
        toast(error.message, true);
        input.checked = !input.checked;
        input.disabled = false;
      }
    });
  });
  $$("[data-user-plugin-inherit]", root).forEach((button) => {
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        await api(`/api/admin/users/${user.id}/features/${encodeURIComponent(button.dataset.userPluginInherit)}`, {
          method: "PUT",
          body: { enabled: "inherit" },
        });
        toast("已恢复跟随全局");
        if (button.dataset.userPluginInherit === "role") await chat.refreshNames();
        await loadUserConfigData(user.id);
      } catch (error) {
        toast(error.message, true);
        button.disabled = false;
      }
    });
  });
}

/* ---------------- per-user settings / plugin values / usage ---------------- */

function userSettingFieldHtml(field) {
  const key = esc(field.key);
  const label = esc(field.label || field.key);
  const override = field.overridden
    ? `<span class="badge accent">已覆盖</span>`
    : `<span class="badge">继承全局</span>`;
  let input = "";
  if (field.type === "bool") {
    input = `<label class="switch"><input type="checkbox" data-us-key="${key}" data-us-type="bool" data-us-original="${field.value ? "1" : "0"}" ${field.value ? "checked" : ""}><span>${label}</span></label>`;
  } else if (field.type === "secret") {
    const placeholder = field.has_value
      ? `已设置：${esc(field.value)}（留空继承全局）`
      : "未设置（留空继承全局）";
    input = `<input type="password" autocomplete="new-password" data-us-key="${key}" data-us-type="secret" placeholder="${placeholder}">`;
  } else if (field.type === "int" || field.type === "float") {
    const step = field.step ?? (field.type === "int" ? 1 : 0.05);
    input = `<input type="number" data-us-key="${key}" data-us-type="${field.type}" value="${esc(field.value)}" data-us-original="${esc(field.value)}" min="${field.min ?? ""}" max="${field.max ?? ""}" step="${step}">`;
  } else {
    input = `<input type="text" data-us-key="${key}" data-us-type="text" value="${esc(field.value)}" data-us-original="${esc(field.value)}">`;
  }
  return `
    <div class="field">
      ${field.type === "bool" ? "" : `<span>${label} ${override}</span>`}
      ${input}
      ${field.help ? `<div class="field-help">${esc(field.help)}</div>` : ""}
    </div>`;
}

async function loadUserCoreSettings(userId) {
  const root = $("#userCoreSettingsBody");
  if (!root) return;
  root.innerHTML = `<p class="hint">加载中…</p>`;
  try {
    const data = await api(`/api/admin/users/${userId}/settings`);
    if (userConfigUserId !== Number(userId)) return;
    root.innerHTML = `
      ${(data.groups || []).map((group) => `
        <h3 style="margin:14px 0 6px;font-size:13px;color:var(--muted)">${esc(group.name)}</h3>
        <div class="settings-grid">${(group.fields || []).map(userSettingFieldHtml).join("")}</div>
      `).join("")}
      <div class="row wrap" style="margin-top:14px">
        <button class="btn primary" id="userSettingsSave" type="button">保存用户设置</button>
        <button class="btn danger ghost" id="userSettingsReset" type="button">全部恢复全局</button>
      </div>`;
    $("#userSettingsSave").addEventListener("click", () =>
      saveUserCoreSettings(userId)
    );
    $("#userSettingsReset").addEventListener("click", async () => {
      if (!confirm("清除这个用户的全部覆盖设置？会恢复使用全局默认值。")) return;
      try {
        await api(`/api/admin/users/${userId}/settings`, { method: "DELETE" });
        toast("已恢复全局默认值");
        await loadUserCoreSettings(userId);
      } catch (error) { toast(error.message, true); }
    });
  } catch (error) {
    root.innerHTML = `<p class="error">${esc(error.message)}</p>`;
  }
}

async function saveUserCoreSettings(userId) {
  const values = {};
  $$("[data-us-key]", $("#userCoreSettingsBody")).forEach((input) => {
    const key = input.dataset.usKey;
    const type = input.dataset.usType;
    const original = input.dataset.usOriginal;
    if (type === "secret") {
      const value = input.value.trim();
      if (value) values[key] = value;
      return;
    }
    if (type === "bool") {
      const current = input.checked ? "1" : "0";
      if (current !== original) values[key] = input.checked;
      return;
    }
    if (input.value !== original) values[key] = input.value;
  });
  if (!Object.keys(values).length) {
    toast("没有修改");
    return;
  }
  const button = $("#userSettingsSave");
  button.disabled = true;
  try {
    await api(`/api/admin/users/${userId}/settings`, {
      method: "PUT",
      body: { values },
    });
    toast("用户设置已保存");
    await loadUserCoreSettings(userId);
  } catch (error) {
    toast(error.message, true);
  } finally {
    button.disabled = false;
  }
}

function pluginSettingFieldHtml(field) {
  const key = esc(field.key);
  const label = esc(field.label || field.key);
  const override = field.from_overlay
    ? `<span class="badge accent">已覆盖</span>`
    : "";
  let input = "";
  if (field.type === "bool") {
    input = `<label class="switch"><input type="checkbox" data-ps-key="${key}" data-ps-type="bool" data-ps-original="${field.value ? "1" : "0"}" ${field.value ? "checked" : ""}><span>${label}</span></label>`;
  } else if (field.type === "secret") {
    const placeholder = field.has_value ? "已设置（留空继承全局/不修改）" : "留空继承全局";
    input = `<input type="password" autocomplete="new-password" data-ps-key="${key}" data-ps-type="secret" placeholder="${placeholder}">`;
  } else if (field.type === "select") {
    input = `<select data-ps-key="${key}" data-ps-type="select" data-ps-original="${esc(field.value)}">${(field.options || []).map((opt) => `<option value="${esc(opt)}" ${String(field.value) === String(opt) ? "selected" : ""}>${esc(opt)}</option>`).join("")}</select>`;
  } else if (field.type === "int" || field.type === "float") {
    const step = field.step ?? (field.type === "int" ? 1 : 0.05);
    input = `<input type="number" data-ps-key="${key}" data-ps-type="${field.type}" value="${esc(field.value)}" data-ps-original="${esc(field.value)}" min="${field.min ?? ""}" max="${field.max ?? ""}" step="${step}">`;
  } else {
    input = `<input type="text" data-ps-key="${key}" data-ps-type="text" value="${esc(field.value)}" data-ps-original="${esc(field.value)}">`;
  }
  return `
    <div class="field">
      ${field.type === "bool" ? "" : `<span>${label} ${override}</span>`}
      ${input}
      ${field.help ? `<div class="field-help">${esc(field.help)}</div>` : ""}
    </div>`;
}

async function openUserPluginSettings(userId, plugin) {
  if (!plugin) return;
  try {
    const data = await api(
      `/api/admin/users/${userId}/plugin-settings/${encodeURIComponent(plugin.id)}`
    );
    const fields = (data.settings || []).filter(
      (field) => !(plugin.id === "study" && field.key === "scope")
    );
    openModal(`
      <h2 style="margin-top:0">${esc(plugin.name)} · 用户数值</h2>
      <p class="sync-meta">这里的值只对该用户生效；留空的文本/密钥继承全局默认。自习范围（scope）是全局调度项，不在此处设置。</p>
      <div class="settings-grid">${fields.map(pluginSettingFieldHtml).join("")}</div>
      <div class="row wrap" style="margin-top:16px">
        <button class="btn primary" id="userPluginSettingsSave" type="button">保存</button>
        <button class="btn ghost" id="userPluginSettingsReset" type="button">恢复跟随全局</button>
      </div>
    `);
    $("#userPluginSettingsSave").addEventListener("click", async () => {
      const values = {};
      $$("[data-ps-key]", $("#modalBody")).forEach((input) => {
        const key = input.dataset.psKey;
        const type = input.dataset.psType;
        const original = input.dataset.psOriginal;
        if (type === "secret") {
          const value = input.value.trim();
          if (value) values[key] = value;
          return;
        }
        if (type === "bool") {
          const current = input.checked ? "1" : "0";
          if (current !== original) values[key] = input.checked;
          return;
        }
        if (input.value !== original) values[key] = input.value;
      });
      try {
        await api(
          `/api/admin/users/${userId}/plugin-settings/${encodeURIComponent(plugin.id)}`,
          { method: "PUT", body: { values } }
        );
        toast(`${plugin.name} 用户数值已保存`);
        closeModal();
      } catch (error) { toast(error.message, true); }
    });
    $("#userPluginSettingsReset").addEventListener("click", async () => {
      try {
        await api(
          `/api/admin/users/${userId}/plugin-settings/${encodeURIComponent(plugin.id)}`,
          { method: "DELETE" }
        );
        toast(`${plugin.name} 已恢复跟随全局`);
        closeModal();
      } catch (error) { toast(error.message, true); }
    });
  } catch (error) {
    toast(error.message, true);
  }
}

async function openKnowledgePreset(userId) {
  try {
    const data = await api("/api/admin/knowledge/library?limit=300");
    const items = data.items || [];
    const body = items.length
      ? items.map((entry) => `
        <label class="memory-item" style="display:flex;gap:10px;align-items:flex-start;cursor:pointer">
          <input type="checkbox" data-preset-id="${entry.id}" style="margin-top:4px">
          <div>
            <div class="row wrap" style="gap:6px">
              ${String(entry.tags || "").split(/[,、]/).filter(Boolean).slice(0, 4).map((tag) => `<span class="badge accent">${esc(tag)}</span>`).join("")}
            </div>
            <div class="memory-text" style="margin-top:4px"><strong>${esc(entry.title)}</strong><br>${esc(entry.summary)}</div>
          </div>
        </label>`).join("")
      : `<p class="hint">全局知识库还是空的；自习笔记会自动写一份到这里。</p>`;
    openModal(`
      <h2 style="margin-top:0">从全局知识库预设</h2>
      <p class="sync-meta">勾选条目后复制到该用户的知识；已存在相同标题和来源的条目会跳过。</p>
      <div class="row wrap" style="margin-bottom:10px">
        <input type="text" id="presetSearch" placeholder="搜索标题/摘要/标签" style="min-width:200px">
        <button class="btn small" id="presetSearchBtn" type="button">搜索</button>
      </div>
      <div class="stack" id="presetList" style="max-height:50vh;overflow:auto">${body}</div>
      <div class="row wrap" style="margin-top:14px">
        <button class="btn primary" id="presetConfirm" type="button">复制勾选条目</button>
      </div>
    `);
    const search = async () => {
      const query = $("#presetSearch").value.trim();
      const result = await api(`/api/admin/knowledge/library?limit=300&query=${encodeURIComponent(query)}`);
      $("#presetList").innerHTML = (result.items || []).length
        ? result.items.map((entry) => `
          <label class="memory-item" style="display:flex;gap:10px;align-items:flex-start;cursor:pointer">
            <input type="checkbox" data-preset-id="${entry.id}" style="margin-top:4px">
            <div>
              <div class="row wrap" style="gap:6px">${String(entry.tags || "").split(/[,、]/).filter(Boolean).slice(0, 4).map((tag) => `<span class="badge accent">${esc(tag)}</span>`).join("")}</div>
              <div class="memory-text" style="margin-top:4px"><strong>${esc(entry.title)}</strong><br>${esc(entry.summary)}</div>
            </div>
          </label>`).join("")
        : `<p class="hint">没有匹配的条目。</p>`;
    };
    $("#presetSearchBtn").addEventListener("click", () => search().catch((error) => toast(error.message, true)));
    $("#presetConfirm").addEventListener("click", async () => {
      const ids = $$("[data-preset-id]", $("#presetList"))
        .filter((input) => input.checked)
        .map((input) => Number(input.dataset.presetId));
      if (!ids.length) {
        toast("先勾选要预设的条目", true);
        return;
      }
      try {
        const result = await api(`/api/admin/users/${userId}/knowledge/preset`, {
          method: "POST",
          body: { ids },
        });
        toast(`已复制 ${result.added || 0} 条到该用户`);
        closeModal();
      } catch (error) { toast(error.message, true); }
    });
  } catch (error) {
    toast(error.message, true);
  }
}

async function loadGlobalUsage() {
  const root = $("#overviewUsage");
  if (!root) return;
  try {
    const data = await api("/api/admin/usage");
    const windows = data.windows || {};
    const labels = { today: "今天", "7d": "近 7 天", "30d": "近 30 天", all: "全部" };
    const cards = Object.entries(labels).map(([key, label]) => {
      const item = windows[key] || {};
      return `
        <div class="usage-card">
          <h3>${label}</h3>
          <strong>${Number(item.total_tokens || 0).toLocaleString()}</strong>
          <p class="sync-meta">输入 ${Number(item.prompt_tokens || 0).toLocaleString()} · 输出 ${Number(item.completion_tokens || 0).toLocaleString()} · ${item.calls || 0} 次调用</p>
        </div>`;
    }).join("");
    const rows = (data.by_user || []).slice(0, 10);
    const list = rows.length
      ? rows.map((row) => `
        <div class="memory-item">
          <div class="memory-item-head">
            <span class="badge accent">${esc(row.display_name || "QQ " + row.platform_id || row.user_id)}</span>
            <span class="badge">输入 ${Number(row.prompt_tokens || 0).toLocaleString()}</span>
            <span class="badge">输出 ${Number(row.completion_tokens || 0).toLocaleString()}</span>
            <span class="badge ok">合计 ${Number(row.total_tokens || 0).toLocaleString()}</span>
          </div>
        </div>`).join("")
      : `<p class="hint">近 30 天还没有 token 记录。</p>`;
    root.innerHTML = `
      <section class="card">
        <h2>Token 用量（全局）</h2>
        <p class="sync-meta">按真实模型调用累计；不估算费用。单个用户的用量在「用户 → 用量」里看。</p>
        <div class="usage-grid">${cards}</div>
      </section>
      <section class="card">
        <h2>近 30 天按用户</h2>
        <div class="memory-list">${list}</div>
      </section>`;
  } catch (error) {
    root.innerHTML = `<div class="card"><p class="error">${esc(error.message)}</p></div>`;
  }
}


async function loadUsageData(userId) {
  const root = $("#usageContent");
  root.innerHTML = `<div class="card"><p class="hint">加载中…</p></div>`;
  try {
    const data = await api(`/api/admin/users/${userId}/usage`);
    if (userConfigUserId !== Number(userId)) return;
    const windows = data.windows || {};
    const labels = { today: "今天", "7d": "近 7 天", "30d": "近 30 天", all: "全部" };
    const cards = Object.entries(labels).map(([key, label]) => {
      const item = windows[key] || {};
      return `
        <div class="usage-card">
          <h3>${label}</h3>
          <strong>${Number(item.total_tokens || 0).toLocaleString()}</strong>
          <p class="sync-meta">输入 ${Number(item.prompt_tokens || 0).toLocaleString()} · 输出 ${Number(item.completion_tokens || 0).toLocaleString()} · ${item.calls || 0} 次调用</p>
        </div>`;
    }).join("");
    const daily = (data.daily || []).slice(0, 30);
    const dailyHtml = daily.length
      ? daily.map((row) => `
        <div class="memory-item">
          <div class="memory-item-head">
            <span class="badge accent">${esc(row.day)}</span>
            <span class="badge">输入 ${Number(row.prompt_tokens || 0).toLocaleString()}</span>
            <span class="badge">输出 ${Number(row.completion_tokens || 0).toLocaleString()}</span>
            <span class="badge ok">合计 ${Number(row.total_tokens || 0).toLocaleString()}</span>
          </div>
        </div>`).join("")
      : `<p class="hint">还没有 token 记录；真实模型调用后会自动累计。</p>`;
    root.innerHTML = `
      <section class="card">
        <h2>${esc(data.user?.display_name || "QQ " + (data.user?.platform_id || ""))} · Token 用量</h2>
        <p class="sync-meta">只统计这个用户的模型调用；不估算费用。</p>
        <div class="usage-grid">${cards}</div>
      </section>
      <section class="card">
        <h2>近 30 天每日用量</h2>
        <div class="memory-list">${dailyHtml}</div>
      </section>`;
  } catch (error) {
    root.innerHTML = `<div class="card"><p class="error">${esc(error.message)}</p></div>`;
  }
}


$("#userDetailClose").addEventListener("click", () => {
  userConfigUserId = null;
  $("#userDetail").classList.add("hidden");
});
$$("#userTabs button[data-utab]").forEach((button) => {
  button.addEventListener("click", () => {
    if (userConfigUserId) openUserDetail(userConfigUserId, button.dataset.utab);
  });
});

/* ---------------- settings ---------------- */

let settingsData = null;
let settingsGroupIndex = 0;

async function loadSettings(rootSelector = "#overviewSettings") {
  const root = $(rootSelector);
  if (!root) return;
  root.innerHTML = `<div class="card"><p class="hint">加载中…</p></div>`;
  try {
    settingsData = await api("/api/admin/settings");
    renderSettings(rootSelector);
  } catch (error) {
    root.innerHTML = `<div class="card"><p class="error">${esc(error.message)}</p></div>`;
  }
}

function inputForField(field) {
  const value = field.value;
  const data = `data-key="${esc(field.key)}" data-type="${esc(field.type)}"`;
  if (field.type === "secret") {
    const placeholder = field.has_value ? `已设置：${field.value}（留空不修改）` : "未设置（留空不修改）";
    return `<input type="password" autocomplete="new-password" ${data} placeholder="${esc(placeholder)}">`;
  }
  if (field.type === "bool") {
    return `<label class="switch"><input type="checkbox" ${data} ${value ? "checked" : ""} data-original="${value ? "1" : "0"}"><span>${esc(field.label)}</span></label>`;
  }
  if (field.type === "select") {
    const options = (field.options || []).map((opt) =>
      `<option value="${esc(opt)}" ${String(value) === String(opt) ? "selected" : ""}>${esc(opt)}</option>`
    ).join("");
    return `<select ${data} data-original="${esc(value)}">${options}</select>`;
  }
  if (field.type === "int" || field.type === "float") {
    const step = field.step ?? (field.type === "int" ? 1 : 0.05);
    return `<input type="number" ${data} value="${esc(value)}" min="${field.min ?? ""}" max="${field.max ?? ""}" step="${step}" data-original="${esc(value)}">`;
  }
  const listId = field.suggestions ? `list-${esc(field.key)}` : "";
  const list = field.suggestions
    ? `<datalist id="${listId}">${field.suggestions.map((s) => `<option value="${esc(s)}">`).join("")}</datalist>`
    : "";
  return `<input type="text" ${data} value="${esc(value)}" ${listId ? `list="${listId}"` : ""} data-original="${esc(value)}">${list}`;
}

function renderSettings(rootSelector = "#overviewSettings") {
  const root = $(rootSelector);
  if (!root) return;
  root.innerHTML = "";
  const bar = document.createElement("section");
  bar.className = "card";
  bar.innerHTML = `
    <div class="row wrap" style="justify-content:space-between;align-items:flex-start">
      <div>
        <h2 style="margin:0">全局默认值</h2>
        <p class="sync-meta">模型 / API 默认值、QQ / OneBot 和其他服务参数；每个用户可以在「用户 → 配置」里覆盖模型 API 与生成参数。</p>
      </div>
      <button class="btn primary" id="settingsSaveInline" type="button">保存全局默认值</button>
    </div>`;
  root.appendChild(bar);
  bar.querySelector("#settingsSaveInline").addEventListener("click", () =>
    saveSettings(rootSelector)
  );
  const tabs = document.createElement("div");
  tabs.className = "subtabs";
  tabs.dataset.settingsTabs = "1";
  const panels = document.createElement("div");
  panels.className = "stack";
  settingsGroupIndex = Math.min(
    Math.max(0, settingsGroupIndex),
    Math.max(0, settingsData.groups.length - 1)
  );
  settingsData.groups.forEach((group, index) => {
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.sgroup = String(index);
    button.textContent = group.name;
    button.classList.toggle("active", index === settingsGroupIndex);
    tabs.appendChild(button);

    const card = document.createElement("section");
    card.className = "card sgroup-panel";
    card.dataset.sgroup = String(index);
    card.classList.toggle("hidden", index !== settingsGroupIndex);
    const title = document.createElement("h2");
    title.textContent = group.name;
    card.appendChild(title);
    const grid = document.createElement("div");
    grid.className = "settings-grid";
    for (const field of group.fields) {
      const wrap = document.createElement("div");
      wrap.className = `field${field.from_overlay ? " is-overlay" : ""}`;
      if (field.type !== "bool") {
        const label = document.createElement("span");
        label.textContent = field.label + (field.restart ? "（重启生效）" : "");
        wrap.appendChild(label);
      }
      const holder = document.createElement("div");
      holder.innerHTML = inputForField(field);
      wrap.appendChild(holder.firstElementChild);
      if (field.help) {
        const help = document.createElement("div");
        help.className = "field-help";
        help.textContent = field.help;
        wrap.appendChild(help);
      }
      grid.appendChild(wrap);
    }
    card.appendChild(grid);
    panels.appendChild(card);
  });
  root.appendChild(tabs);
  root.appendChild(panels);
  tabs.querySelectorAll("button[data-sgroup]").forEach((button) => {
    button.addEventListener("click", () => {
      const group = button.dataset.sgroup;
      settingsGroupIndex = Number(group) || 0;
      tabs.querySelectorAll("button[data-sgroup]").forEach((item) =>
        item.classList.toggle("active", item === button)
      );
      panels.querySelectorAll(".sgroup-panel").forEach((panel) =>
        panel.classList.toggle("hidden", panel.dataset.sgroup !== group)
      );
    });
  });
}

async function saveSettings(rootSelector = "#overviewSettings") {
  const values = {};
  $$("[data-key]", $(rootSelector)).forEach((input) => {
    const key = input.dataset.key;
    const type = input.dataset.type;
    if (type === "secret") {
      const value = input.value.trim();
      if (value) values[key] = value;
      return;
    }
    if (type === "bool") {
      const value = input.checked ? "1" : "0";
      if (value !== input.dataset.original) values[key] = value;
      return;
    }
    if (input.value !== input.dataset.original) values[key] = input.value;
  });
  if (!Object.keys(values).length) {
    toast("没有修改");
    return;
  }
  try {
    await api("/api/admin/settings", { method: "PUT", body: { values } });
    toast("已保存并生效");
    await loadSettings(rootSelector);
    updateHealthBadge();
  } catch (error) {
    toast(error.message, true);
  }
}

/* ---------------- plugins ---------------- */

let pluginData = null;

async function loadPlugins() {
  const root = $("#pluginsContent");
  root.innerHTML = `<div class="card"><p class="sync-meta">加载中…</p></div>`;
  try {
    pluginData = await api("/api/admin/plugins");
    renderPlugins();
  } catch (error) {
    root.innerHTML = `<div class="card"><p class="error">${esc(error.message)}</p></div>`;
  }
}

function pluginFieldInput(field) {
  const value = field.value;
  const data = `data-plugin-key="${esc(field.key)}" data-type="${esc(field.type)}"`;
  if (field.type === "bool") {
    return `<label class="switch"><input type="checkbox" ${data} ${value ? "checked" : ""}><span>${esc(field.label)}</span></label>`;
  }
  if (field.type === "secret") {
    const placeholder = field.has_value ? `已设置：${field.value}（留空不修改）` : "未设置（留空不修改）";
    return `<input type="password" autocomplete="new-password" ${data} placeholder="${esc(placeholder)}">`;
  }
  if (field.type === "select") {
    const options = (field.options || []).map((opt) =>
      `<option value="${esc(opt)}" ${String(value) === String(opt) ? "selected" : ""}>${esc(opt)}</option>`
    ).join("");
    return `<select ${data}>${options}</select>`;
  }
  if (field.type === "int" || field.type === "float") {
    const step = field.step ?? (field.type === "int" ? 1 : 0.05);
    return `<input type="number" ${data} value="${esc(value)}" min="${field.min ?? ""}" max="${field.max ?? ""}" step="${step}">`;
  }
  return `<input type="text" ${data} value="${esc(value)}">`;
}

function pluginFieldHtml(field) {
  const label = field.type === "bool" ? "" : `<span>${esc(field.label)}</span>`;
  const help = field.help ? `<div class="field-help">${esc(field.help)}</div>` : "";
  return `<div class="field${field.from_overlay ? " is-overlay" : ""}">${label}${pluginFieldInput(field)}${help}</div>`;
}

function pluginStatusHtml(plugin) {
  const badges = [`<span class="badge">v${esc(plugin.version)}</span>`];
  badges.push(plugin.started ? '<span class="badge ok">运行中</span>' : '<span class="badge warn">未运行</span>');
  if (plugin.started && plugin.available === false) badges.push('<span class="badge warn">缺少配置</span>');
  return badges.join("");
}

function renderPlugins() {
  const root = $("#pluginsContent");
  const items = (pluginData && pluginData.items) || [];
  if (!items.length) {
    root.innerHTML = `<div class="card"><p class="sync-meta">没有可用插件。</p></div>`;
    return;
  }
  root.innerHTML = `
    <section class="card">
      <div class="row wrap" style="justify-content:space-between;align-items:flex-start">
        <div>
          <h2>全部插件</h2>
          <p class="sync-meta">共 ${items.length} 个 · 列表只保留全局开关和配置；各数据页面在左侧独立入口</p>
        </div>
      </div>
      <div class="plugin-list">
        ${items.map((plugin) => `
          <div class="plugin-row" data-plugin-row="${esc(plugin.id)}">
            <div class="plugin-main">
              <div class="plugin-title">
                <h3>${esc(plugin.name)}</h3>
                ${pluginStatusHtml(plugin)}
              </div>
              <p class="plugin-desc">${esc(plugin.description || "")}</p>
              <p class="plugin-meta">${(plugin.settings || []).length} 项配置</p>
              ${plugin.last_error ? `<p class="error">${esc(plugin.last_error)}</p>` : ""}
            </div>
            <div class="plugin-side">
              <label class="switch"><input type="checkbox" data-plugin-toggle ${plugin.enabled ? "checked" : ""}><span>启用</span></label>
              <div class="plugin-actions">
                <button class="btn small primary" type="button" data-plugin-settings>配置</button>
              </div>
            </div>
          </div>
        `).join("")}
      </div>
    </section>`;

  root.querySelectorAll("[data-plugin-row]").forEach((row) => {
    const plugin = items.find((entry) => entry.id === row.dataset.pluginRow);
    if (!plugin) return;

    row.querySelector("[data-plugin-toggle]").addEventListener("change", async (event) => {
      const enabled = event.target.checked;
      event.target.disabled = true;
      try {
        await api(`/api/admin/plugins/${encodeURIComponent(plugin.id)}/toggle`, {
          method: "POST",
          body: { enabled },
        });
        toast(enabled ? "插件已启用" : "插件已停用");
        if (plugin.id === "role") await chat.refreshNames();
        await loadPlugins();
      } catch (error) {
        toast(error.message, true);
        event.target.checked = !enabled;
        event.target.disabled = false;
      }
    });

    row.querySelector("[data-plugin-settings]").addEventListener("click", () => {
      openPluginSettings(plugin);
    });
  });
}

async function runPlugin(plugin, button, closeAfter = false) {
  button.disabled = true;
  try {
    const data = await api(`/api/admin/plugins/${encodeURIComponent(plugin.id)}/run`, {
      method: "POST",
      body: {},
    });
    const added = data.result && Number(data.result.added);
    toast(Number.isFinite(added) ? `运行完成，新增 ${added} 条` : "运行完成");
    if (closeAfter) closeModal();
    await loadPlugins();
  } catch (error) {
    toast(error.message, true);
    button.disabled = false;
  }
}

function openPluginSettings(plugin) {
  const fields = (plugin.settings || []).map(pluginFieldHtml).join("");
  openModal(`
    <div class="plugin-modal-head">
      <h2>${esc(plugin.name)} ${pluginStatusHtml(plugin)}</h2>
      <p class="sync-meta">${esc(plugin.description || "")}</p>
    </div>
    <div class="settings-grid" id="pluginSettingsGrid">${fields || '<p class="hint">这个插件没有可配置项。</p>'}</div>
    <div class="row wrap" style="margin-top:18px;justify-content:space-between;gap:10px">
      <span class="sync-meta plugin-settings-path">配置：${esc(plugin.settings_path || "")}</span>
      <div class="row wrap">
        ${plugin.runnable ? '<button class="btn" id="pluginSettingsRun" type="button">立即运行</button>' : ""}
        <button class="btn primary" id="pluginSettingsSave" type="button" ${fields ? "" : "disabled"}>保存配置</button>
      </div>
    </div>
  `);
  $("#pluginSettingsSave")?.addEventListener("click", () => savePluginSettings(plugin));
  const runBtn = $("#pluginSettingsRun");
  if (runBtn) runBtn.addEventListener("click", () => runPlugin(plugin, runBtn, true));
}

async function savePluginSettings(plugin) {
  const grid = $("#pluginSettingsGrid");
  const button = $("#pluginSettingsSave");
  if (!grid || !button) return;
  const values = {};
  grid.querySelectorAll("[data-plugin-key]").forEach((input) => {
    const key = input.dataset.pluginKey;
    const type = input.dataset.type;
    if (type === "secret") {
      const value = input.value.trim();
      if (value) values[key] = value;
      return;
    }
    if (type === "bool") {
      values[key] = input.checked;
      return;
    }
    values[key] = input.value;
  });
  button.disabled = true;
  try {
    await api(`/api/admin/plugins/${encodeURIComponent(plugin.id)}/settings`, {
      method: "PUT",
      body: { values },
    });
    toast("插件配置已保存");
    closeModal();
    await loadPlugins();
  } catch (error) {
    toast(error.message, true);
    button.disabled = false;
  }
}

/* ---------------- memewiki ---------------- */

let memeState = { query: "", limit: 30, offset: 0, total: 0, items: [] };
let memeEditing = null;

async function loadMemeWiki(reset = false) {
  if (reset) memeState.offset = 0;
  const root = $("#memeContent");
  root.innerHTML = `<div class="card"><p class="hint">加载中…</p></div>`;
  try {
    const query = encodeURIComponent(memeState.query);
    const data = await api(
      `/api/admin/memewiki?query=${query}&limit=${memeState.limit}&offset=${memeState.offset}`
    );
    memeState.items = data.items || [];
    memeState.total = Number(data.total || 0);
    const stats = data.stats || {};
    const built = stats.synced_at
      ? `上次同步 ${stats.synced_at}`
      : stats.built_at
        ? `上次构建 ${stats.built_at}`
        : "尚未同步过";
    const locked = stats.overrides ? ` · 本地修改 ${stats.overrides} 条` : "";
    $("#memeStats").textContent = `共 ${stats.count ?? memeState.total} 条 · ${built}${locked} · 当前显示 ${memeState.items.length} 条`;
    renderMemeWiki();
    refreshMemeSync();
  } catch (error) {
    $("#memeStats").textContent = "";
    root.innerHTML = `<div class="card"><p class="error">${esc(error.message)}</p></div>`;
  }
}

function renderMemeWiki() {
  const root = $("#memeContent");
  const items = memeState.items;
  if (!items.length) {
    root.innerHTML = `<div class="card"><p class="hint">没有匹配的词条。</p></div>`;
    return;
  }
  const rows = items.map((item) => {
    const tags = String(item.tags || "").split(/[,、]/).filter(Boolean).slice(0, 3);
    const aliases = String(item.aliases || "").split(",").filter(Boolean).slice(0, 3);
    return `
      <div class="memory-item">
        <div class="memory-item-head">
          <div>
            <span class="badge accent">${esc(item.title)}</span>
            ${item.locked ? '<span class="badge warn">本地修改</span>' : ""}
            ${tags.map((tag) => `<span class="badge">${esc(tag)}</span>`).join("")}
            ${aliases.map((alias) => `<span class="badge">别名 ${esc(alias)}</span>`).join("")}
          </div>
          <div class="memory-actions">
            ${item.locked ? `<button class="btn small" data-meme-unlock="${esc(item.title)}" type="button">恢复同步</button>` : ""}
            <button class="btn small" data-meme-edit="${esc(item.title)}" type="button">编辑</button>
            <button class="btn small danger" data-meme-delete="${esc(item.title)}" type="button">删除</button>
          </div>
        </div>
        <div class="memory-text">${esc(String(item.summary || item.origin || "").slice(0, 220))}</div>
      </div>`;
  }).join("");
  const start = memeState.total ? memeState.offset + 1 : 0;
  const end = Math.min(memeState.offset + memeState.items.length, memeState.total);
  root.innerHTML = `
    <section class="card">
      <div class="row" style="justify-content:space-between">
        <h2>词条</h2>
        <span class="hint">${start}–${end} / ${memeState.total}</span>
      </div>
      <div class="memory-list">${rows}</div>
      <div class="row" style="justify-content:space-between;margin-top:12px">
        <button class="btn small" id="memePrev" type="button" ${memeState.offset <= 0 ? "disabled" : ""}>上一页</button>
        <button class="btn small" id="memeNext" type="button" ${end >= memeState.total ? "disabled" : ""}>下一页</button>
      </div>
    </section>`;
  $$("[data-meme-edit]", root).forEach((button) => {
    button.addEventListener("click", () => {
      const item = items.find((entry) => entry.title === button.dataset.memeEdit);
      if (item) openMemeEditor(item);
    });
  });
  $$("[data-meme-delete]", root).forEach((button) => {
    button.addEventListener("click", () => deleteMemeEntry(button.dataset.memeDelete));
  });
  $$("[data-meme-unlock]", root).forEach((button) => {
    button.addEventListener("click", () => unlockMemeEntry(button.dataset.memeUnlock));
  });
  const prev = $("#memePrev");
  if (prev) prev.addEventListener("click", () => {
    memeState.offset = Math.max(0, memeState.offset - memeState.limit);
    loadMemeWiki();
  });
  const next = $("#memeNext");
  if (next) next.addEventListener("click", () => {
    if (memeState.offset + memeState.limit < memeState.total) {
      memeState.offset += memeState.limit;
      loadMemeWiki();
    }
  });
}

function openMemeEditor(entry) {
  memeEditing = entry || null;
  const field = (id, label, value, textarea = false) => `
    <label class="field"><span>${esc(label)}</span>
      ${textarea
        ? `<textarea id="${id}" rows="4" style="width:100%;resize:vertical">${esc(value || "")}</textarea>`
        : `<input id="${id}" type="text" value="${esc(value || "")}">`}
    </label>`;
  openModal(`
    <h2 style="margin-top:0">${entry ? "编辑词条" : "新建词条"}</h2>
    <div class="settings-grid">
      ${field("memeFormTitle", "标题", entry?.title || "")}
      ${field("memeFormSlug", "slug（可选）", entry?.slug || "")}
      ${field("memeFormTags", "标签（逗号分隔）", entry?.tags || "")}
      ${field("memeFormAliases", "别名（逗号分隔）", entry?.aliases || "")}
    </div>
    ${field("memeFormSummary", "释义", entry?.summary || "", true)}
    ${field("memeFormUsage", "怎么用 / 怎么接", entry?.usage || "", true)}
    ${field("memeFormOrigin", "出处", entry?.origin || "", true)}
    ${field("memeFormOther", "其他分节", entry?.other || "", true)}
    <div class="row wrap" style="margin-top:12px">
      <button class="btn primary" id="memeFormSave" type="button">保存</button>
      ${entry ? '<button class="btn danger" id="memeFormDelete" type="button">删除</button>' : ""}
    </div>
  `);
  $("#memeFormSave").addEventListener("click", saveMemeEntry);
  const deleteBtn = $("#memeFormDelete");
  if (deleteBtn) {
    deleteBtn.addEventListener("click", () => {
      if (memeEditing) deleteMemeEntry(memeEditing.title);
    });
  }
}

async function saveMemeEntry() {
  const payload = {
    old_title: memeEditing?.title || "",
    title: $("#memeFormTitle").value.trim(),
    slug: $("#memeFormSlug").value.trim(),
    tags: $("#memeFormTags").value.trim(),
    aliases: $("#memeFormAliases").value.trim(),
    summary: $("#memeFormSummary").value,
    usage: $("#memeFormUsage").value,
    origin: $("#memeFormOrigin").value,
    other: $("#memeFormOther").value,
  };
  if (!payload.title) {
    toast("标题不能为空", true);
    return;
  }
  try {
    await api("/api/admin/memewiki", {
      method: memeEditing ? "PUT" : "POST",
      body: payload,
    });
    toast("词条已保存");
    closeModal();
    memeEditing = null;
    await loadMemeWiki();
  } catch (error) {
    toast(error.message, true);
  }
}

async function deleteMemeEntry(title) {
  if (!title) return;
  if (!confirm(`删除词条「${title}」？`)) return;
  try {
    await api(`/api/admin/memewiki?title=${encodeURIComponent(title)}`, {
      method: "DELETE",
    });
    toast("词条已删除");
    closeModal();
    memeEditing = null;
    await loadMemeWiki();
  } catch (error) {
    toast(error.message, true);
  }
}

async function unlockMemeEntry(title) {
  if (!title) return;
  if (!confirm(`允许站点更新覆盖「${title}」？`)) return;
  try {
    await api("/api/admin/memewiki/unlock", { method: "POST", body: { title } });
    toast("已恢复同步");
    await loadMemeWiki();
  } catch (error) {
    toast(error.message, true);
  }
}

let memeSyncTimer = null;
let memeSyncLastStatus = "idle";

function renderMemeSync(status) {
  const box = $("#memeSyncBox");
  if (!box) return;
  const state = status.status || "idle";
  const syncBtn = $("#memeSync");
  if (syncBtn) {
    syncBtn.disabled = state === "running";
    syncBtn.textContent = state === "running" ? "同步中…" : "同步词库";
  }
  if (state === "idle") {
    box.innerHTML = "";
    return;
  }
  if (state === "running") {
    const details = status.details_total
      ? ` · 详情 ${status.details_done || 0}/${status.details_total}`
      : "";
    box.innerHTML = `
      <section class="card">
        <div class="row wrap" style="justify-content:space-between">
          <div>
            <h2>词库同步中</h2>
            <p class="sync-meta">${esc(status.message || "正在同步…")}</p>
          </div>
          <button class="btn small danger" id="memeSyncCancel" type="button">停止</button>
        </div>
        <p class="sync-meta">已扫描 ${status.scanned || 0} 条 · 新增候选 ${status.new_count || 0} · 更新候选 ${status.update_count || 0}${details}</p>
      </section>`;
    const cancel = $("#memeSyncCancel");
    if (cancel) cancel.addEventListener("click", cancelMemeSync);
    return;
  }
  const done = state === "done";
  const cls = done ? "ok" : state === "cancelled" ? "warn" : "danger";
  const label = done
    ? status.dry_run
      ? "试运行完成"
      : "同步完成"
    : state === "cancelled"
      ? "已取消"
      : "同步失败";
  const message = String(status.message || "")
    .replace(/^同步完成[：:]\s*/, "")
    .replace(/^同步失败[：:]\s*/, "")
    .replace(/^同步已取消$/, "");
  const parts = [];
  if (done) {
    parts.push(`${status.dry_run ? "预计新增" : "新增"} ${status.added || 0} 条`);
    parts.push(`${status.dry_run ? "预计更新" : "更新"} ${status.updated || 0} 条`);
    if (status.skipped_manual) parts.push(`跳过本地修改 ${status.skipped_manual} 条`);
    if (status.failed) parts.push(`失败 ${status.failed} 条`);
    if (status.removed) parts.push(`站点已无 ${status.removed} 条（保留）`);
  }
  const meta = [];
  if (done && !status.dry_run) meta.push(`词库 ${status.before || 0} → ${status.after || 0} 条`);
  if (done && status.backup) meta.push(`备份 ${status.backup}`);
  const issues = [...(status.errors || []), ...(status.warnings || [])]
    .slice(-4)
    .map((line) => `<div class="sync-meta">${esc(line)}</div>`)
    .join("");
  box.innerHTML = `
    <section class="card">
      <div class="row wrap"><span class="badge ${cls}">${label}</span>${!done && message ? `<strong>${esc(message)}</strong>` : ""}</div>
      ${parts.length ? `<p class="sync-meta">${esc(parts.join(" · "))}</p>` : ""}
      ${meta.length ? `<p class="sync-meta">${esc(meta.join(" · "))}</p>` : ""}
      ${issues}
    </section>`;
}

async function refreshMemeSync() {
  if (memeSyncTimer) {
    clearTimeout(memeSyncTimer);
    memeSyncTimer = null;
  }
  const box = $("#memeSyncBox");
  if (!box) return;
  try {
    const data = await api("/api/admin/memewiki/sync");
    const status = data.status || {};
    const previous = memeSyncLastStatus;
    memeSyncLastStatus = status.status || "idle";
    renderMemeSync(status);
    if (status.status === "running") {
      memeSyncTimer = setTimeout(refreshMemeSync, 1200);
    } else if (previous === "running" && status.status === "done") {
      const prefix = status.dry_run ? "试运行完成" : "同步完成";
      toast(`${prefix}：新增 ${status.added || 0}，更新 ${status.updated || 0}`);
      await loadMemeWiki();
    } else if (previous === "running" && status.status === "error") {
      toast(status.message || "同步失败", true);
    }
  } catch (error) {
    box.innerHTML = `<section class="card"><p class="error">${esc(error.message)}</p></section>`;
  }
}

function openMemeSyncModal() {
  openModal(`
    <h2 style="margin-top:0">同步词库</h2>
    <p class="sync-meta">从 cnmeme.wiki 公开接口扫描词条。完整扫描可能要十几分钟，可随时停止；写库前会自动备份，手工改过的词条默认不会被覆盖。</p>
    <div class="stack" style="margin-top:12px">
      <label class="row"><input type="radio" name="memeSyncMode" value="incremental" checked> <span>增量同步：补新词条，并更新站点上改过的词条</span></label>
      <label class="row"><input type="radio" name="memeSyncMode" value="new"> <span>只补新词条：完全不改已有词条</span></label>
      <label class="row"><input type="checkbox" id="memeSyncDry"> <span>试运行，只报告不写库</span></label>
    </div>
    <div class="row" style="margin-top:16px">
      <button class="btn primary" id="memeSyncStart" type="button">开始同步</button>
    </div>
  `);
  $("#memeSyncStart").addEventListener("click", startMemeSync);
}

async function startMemeSync() {
  const checked = document.querySelector('input[name="memeSyncMode"]:checked');
  const mode = checked ? checked.value : "incremental";
  const dryRun = !!$("#memeSyncDry")?.checked;
  const button = $("#memeSyncStart");
  if (button) {
    button.disabled = true;
    button.textContent = "启动中…";
  }
  try {
    const data = await api("/api/admin/memewiki/sync", {
      method: "POST",
      body: { mode, dry_run: dryRun },
    });
    closeModal();
    const status = data.status || {};
    memeSyncLastStatus = status.status || "running";
    renderMemeSync(status);
    refreshMemeSync();
  } catch (error) {
    toast(error.message, true);
    if (button) {
      button.disabled = false;
      button.textContent = "开始同步";
    }
  }
}

async function cancelMemeSync() {
  const button = $("#memeSyncCancel");
  if (button) {
    button.disabled = true;
    button.textContent = "停止中…";
  }
  try {
    const data = await api("/api/admin/memewiki/sync/cancel", {
      method: "POST",
      body: {},
    });
    renderMemeSync(data.status || {});
    refreshMemeSync();
  } catch (error) {
    toast(error.message, true);
  }
}

$("#memeSearchBtn").addEventListener("click", () => {
  memeState.query = $("#memeSearch").value.trim();
  loadMemeWiki(true);
});
$("#memeSearch").addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    $("#memeSearchBtn").click();
  }
});
$("#memeNew").addEventListener("click", () => openMemeEditor(null));
$("#memeSync").addEventListener("click", openMemeSyncModal);

/* ---------------- memory ---------------- */

const MOOD_LABELS = {
  joy: "高兴", anger: "生气", sad: "委屈", shy: "害羞", lonely: "孤独",
  bored: "无聊", jealous: "吃醋", proud: "得意", worry: "担心",
  annoyed: "烦躁", arousal: "兴致", energy: "精力",
};
const REL_LABELS = {
  intimacy: "亲密", trust: "信任", familiar: "熟悉",
  interest: "兴趣", reliance: "依赖", grudge: "不满",
};
const FACT_KIND_LABELS = {
  fact: "事实", preference: "偏好", event: "事件", impression: "印象",
  intention: "约定", procedural: "经验", emotion: "情绪",
};
const TOPIC_STATUS_LABELS = { open: "进行中", waiting: "等待", closed: "已结束" };
const THOUGHT_STATUS_LABELS = {
  pending: "待触发", processing: "处理中", done: "已完成", cancelled: "已取消",
};

let memoryCache = { userId: 0, facts: [], tags: [], topics: [], thoughts: [] };
let characterEventMinLevel = 1;
let characterPanelData = null;
let characterEventExtra = [];
let characterEventsHasMore = null;
let memoryBotName = "";
let memoryPreferredUserId = null;

function memoryCurrentUserId() {
  return Number(userConfigUserId || memoryPreferredUserId || 0);
}

function formatTs(ts) {
  return ts ? new Date(Number(ts) * 1000).toLocaleString() : "—";
}

function datetimeLocalValue(ts) {
  if (!ts) return "";
  const date = new Date(Number(ts) * 1000);
  const pad = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

async function loadMemoryPage() {
  const root = $("#memoryContent");
  const userId = memoryCurrentUserId();
  if (!userId) {
    root.innerHTML = `<div class="card"><p class="hint">先在用户列表点「记忆」选择一个用户。</p></div>`;
    return;
  }
  await loadMemoryData(userId);
}

async function loadMemoryData(userId) {
  const root = $("#memoryContent");
  root.innerHTML = `<div class="card"><p class="hint">加载中…</p></div>`;
  try {
    const data = await api(`/api/admin/users/${userId}/memory`);
    if (userConfigUserId !== Number(userId)) return;
    memoryCache = {
      userId,
      facts: data.facts || [],
      tags: data.tags || [],
      topics: data.topics || [],
      thoughts: data.thoughts || [],
    };
    renderMemory(userId, data);
  } catch (error) {
    root.innerHTML = `<div class="card"><p class="error">${esc(error.message)}</p></div>`;
  }
}

async function loadCharacterPanel(userId) {
  const root = $("#characterContent");
  if (!root) return;
  root.innerHTML = `<div class="card"><p class="hint">加载人格与心情…</p></div>`;
  characterEventExtra = [];
  characterEventsHasMore = null;
  try {
    const data = await api(
      `/api/admin/users/${userId}/character?event_min_level=${characterEventMinLevel}`
    );
    renderCharacterPanel(userId, data);
  } catch (error) {
    root.innerHTML = `<div class="card"><p class="error">${esc(error.message)}</p></div>`;
  }
}

async function loadMoreCharacterEvents(userId) {
  const button = $("#characterEventsMore");
  const base = characterPanelData || {};
  const baseEvents = (base.events || [])
    .filter((event) => Number(event.level || 0) >= characterEventMinLevel)
    .slice(0, 60);
  const shown = baseEvents.concat(characterEventExtra);
  const oldest = shown[shown.length - 1];
  if (!oldest) {
    characterEventsHasMore = false;
    renderCharacterPanel(userId, base);
    return;
  }
  if (button) {
    button.disabled = true;
    button.textContent = "加载中…";
  }
  try {
    const params = new URLSearchParams({
      limit: "60",
      min_level: String(characterEventMinLevel),
      before_ts: String(oldest.ts),
      before_id: String(oldest.id),
    });
    const data = await api(
      `/api/admin/users/${userId}/character/events?${params}`
    );
    const seen = new Set(shown.map((item) => item.id));
    const fresh = (data.items || []).filter((item) => !seen.has(item.id));
    characterEventExtra = characterEventExtra.concat(fresh);
    characterEventsHasMore = Boolean(data.has_more) && fresh.length > 0;
    renderCharacterPanel(userId, base);
  } catch (error) {
    toast(error.message, true);
    if (button) {
      button.disabled = false;
      button.textContent = "加载更多（更早）";
    }
  }
}

function characterVirtueRow(axis) {
  const value = Number(axis.value || 0);
  const active = value > 0 ? axis.virtue : value < 0 ? axis.sin : "中间";
  const description =
    value > 0 ? axis.description : value < 0 ? axis.sin_description : "没有明显倾向";
  return `
    <div class="character-axis" data-axis-row="${esc(axis.virtue)}">
      <div class="character-axis-head">
        <strong>${esc(axis.virtue)} / ${esc(axis.sin)}</strong>
        <span class="badge ${value === 0 ? "" : "accent"}">${esc(active)} ${value > 0 ? "+" : ""}${value}</span>
      </div>
      <input type="range" min="-10" max="10" step="1" value="${value}" data-char-axis="${esc(axis.virtue)}">
      <p class="field-help">${esc(description)}</p>
    </div>`;
}

function renderCharacterPanel(userId, data) {
  characterPanelData = data;
  const root = $("#characterContent");
  const virtue = data.virtue || { axes: [] };
  const mood = data.mood || {};
  const mbti = data.mbti || {};
  const tarot = data.tarot || {};
  const definitions = data.definitions || {};
  const tiers = definitions.mood_tiers || [];
  const specials = definitions.mood_specials || [];
  const moodOptions = tiers
    .map((tier) => `<option value="${tier.value}" ${Number(mood.tier) === Number(tier.value) ? "selected" : ""}>${esc(tier.label)}</option>`)
    .join("");
  const specialOptions = specials
    .map((item) => `<option value="${esc(item.id)}">${esc(item.id)} · ${esc(item.hint || "")}</option>`)
    .join("");
  const moodSpecial = (mood.specials || [])
    .map((item) => `<span class="badge accent">${esc(item.id)}${item.cause ? ` · ${esc(item.cause)}` : ""} <button class="tiny-x" data-clear-special="${esc(item.id)}" type="button">×</button></span>`)
    .join(" ");
  const radar = mbti.radar_week || {};
  const radarRows = (definitions.mbti_functions || [])
    .map((fn) => {
      const value = Math.round(Number(radar[fn.key] || 0));
      return `
        <div class="radar-row">
          <span class="radar-key">${esc(fn.key)}</span>
          <div class="radar-track"><i style="width:${Math.max(2, Math.min(100, value))}%"></i></div>
          <span class="radar-value">${value}</span>
        </div>`;
    })
    .join("");
  const baseEvents = (data.events || [])
    .filter((event) => Number(event.level || 0) >= characterEventMinLevel)
    .slice(0, 60);
  const events = baseEvents.concat(characterEventExtra);
  const eventRows = events.length
    ? events.map((event) => `
      <div class="memory-item">
        <div class="memory-item-head">
          <div>
            <span class="badge ${Number(event.level) >= 2 ? "warn" : ""}">${esc(event.level_label || (Number(event.level) >= 2 ? "重要" : "记录"))}</span>
            <span class="badge accent">${esc(event.label || event.kind)}</span>
            <span class="badge">${esc(formatTs(event.ts))}</span>
            ${event.source ? `<span class="badge">${esc(event.source)}</span>` : ""}
          </div>
        </div>
        <div class="memory-text">${esc(event.summary || "")}</div>
      </div>`).join("")
    : `<p class="hint">没有符合条件的记录。</p>`;
  const decisions = (data.decisions || []).slice(0, 20);
  const decisionRows = decisions.length
    ? decisions.map((row) => {
        const payload = row.decision || {};
        const calls = (payload.calls || [])
          .map((call) => `${call.name}(${JSON.stringify(call.arguments || {})})`)
          .join(" · ");
        const outgoing = (payload.outgoing || [])
          .map((item) => `[${item.kind || "text"}] ${item.text || ""}`)
          .join(" / ");
        return `
          <div class="memory-item">
            <div class="memory-item-head">
              <div>
                <span class="badge accent">${esc(row.trigger === "proactive" ? "主动" : row.trigger || "回合")}</span>
                <span class="badge">${esc(formatTs(row.ts))}</span>
                ${row.model ? `<span class="badge">${esc(row.model)}</span>` : ""}
              </div>
            </div>
            <div class="memory-text">${esc(row.summary || "")}</div>
            ${row.reasoning ? `<details class="decision-thought"><summary>思考过程</summary><pre>${esc(row.reasoning)}</pre></details>` : ""}
            ${calls ? `<div class="sync-meta">工具：${esc(calls)}</div>` : ""}
            ${outgoing ? `<div class="sync-meta">发出：${esc(outgoing)}</div>` : ""}
            ${payload.error ? `<div class="sync-meta error">错误：${esc(payload.error)}</div>` : ""}
          </div>`;
      }).join("")
    : `<p class="hint">还没有决策日志。</p>`;
  const knowledge = data.knowledge || [];
  const knowledgeRows = knowledge.length
    ? knowledge.map((note) => `
      <div class="memory-item">
        <div class="memory-item-head">
          <div>
            <span class="badge accent">${esc(note.title || "未命名笔记")}</span>
            ${note.topic ? `<span class="badge">${esc(note.topic)}</span>` : ""}
            <span class="badge">${esc(formatTs(note.ts))}</span>
          </div>
        </div>
        <div class="memory-text">${esc(note.summary || "")}</div>
        ${note.source_url ? `<div class="sync-meta"><a href="${esc(note.source_url)}" target="_blank" rel="noreferrer">来源</a></div>` : ""}
      </div>`).join("")
    : `<p class="hint">还没有自习笔记；自习插件运行后会写在这里和知识库。</p>`;
  const card = mbti.card || {};
  const cardRules = (card.speak || []).map((line) => `<li>${esc(line)}</li>`).join("");

  root.innerHTML = `
    <section class="card">
      <div class="row wrap" style="justify-content:space-between;align-items:flex-start">
        <div>
          <h2>人格与心情</h2>
          <p class="sync-meta">数值只影响语气、态度和行为，不直接写进人设；塔罗只影响今天的情绪敏感度。</p>
        </div>
        <button class="btn small danger ghost" id="characterReset" type="button">重置人格</button>
      </div>
      <div class="stats-grid" style="margin-top:12px">
        <div class="stat-card">
          <h3>MBTI</h3>
          <div class="stat-line"><span>当前型码</span><span>${esc(mbti.code || "—")}${mbti.shaky ? "（还在观察）" : ""}</span></div>
          <div class="stat-line"><span>这周读作</span><span>${esc(mbti.week_code || "—")}${mbti.shaky ? "（样本不足）" : ""}</span></div>
          <div class="stat-line"><span>此刻偏</span><span>${esc(mbti.now_code || "—")}${mbti.shaky ? "（样本不足）" : ""}</span></div>
          <p class="sync-meta">${esc(mbti.line || "")}</p>
        </div>
        <div class="stat-card">
          <h3>心情</h3>
          <div class="stat-line"><span>当前</span><span>${esc(mood.label || "—")}</span></div>
          <div class="stat-line"><span>档位</span><span>${Number(mood.tier ?? 3) + 1} / 7</span></div>
          ${moodSpecial ? `<div class="stat-line"><span>特殊情绪</span><span>${moodSpecial}</span></div>` : ""}
          <p class="sync-meta">${esc(mood.style || "")}</p>
        </div>
        <div class="stat-card">
          <h3>今日牌灵</h3>
          <div class="stat-line"><span>牌</span><span>${esc(tarot.name || "未抽牌")}${tarot.orientation ? ` · ${esc(tarot.orientation)}` : ""}</span></div>
          <p class="sync-meta">${esc(tarot.today || tarot.title || "")}</p>
          <div class="row wrap" style="margin-top:8px">
            <button class="btn small" id="characterTarotReroll" type="button">重新抽牌</button>
            <button class="btn small ghost" id="characterTarotToggle" type="button">${tarot.enabled === false ? "启用牌灵" : "关闭牌灵"}</button>
          </div>
        </div>
      </div>
    </section>

    <section class="card">
      <div class="row wrap" style="justify-content:space-between">
        <div>
          <h2>性格十轴</h2>
          <p class="sync-meta">负值往宗罪端，正值往美德端；每根轴只在对应场合当家。</p>
        </div>
        <button class="btn small primary" id="characterSaveVirtue" type="button">保存十轴</button>
      </div>
      <div class="character-axes">${(virtue.axes || []).map(characterVirtueRow).join("")}</div>
    </section>

    <section class="card">
      <h2>心情与 MBTI</h2>
      <div class="settings-grid">
        <label class="field"><span>手动设心情档</span><select id="characterMoodTier">${moodOptions}</select></label>
        <label class="field"><span>起因</span><input id="characterMoodCause" type="text" value="${esc(mood.cause || "")}" placeholder="例如：刚被夸了"></label>
        <label class="field"><span>叠加特殊情绪</span><select id="characterMoodSpecial"><option value="">不添加</option>${specialOptions}</select></label>
      </div>
      <div class="row wrap" style="margin-top:10px">
        <button class="btn primary" id="characterApplyMood" type="button">应用心情</button>
        <button class="btn ghost" id="characterClearSpecials" type="button">清空特殊情绪</button>
      </div>
      <div class="radar-list" style="margin-top:16px">${radarRows}</div>
      ${cardRules ? `<p class="sync-meta" style="margin-top:10px">${esc(card.name || "")} 的说话规则：</p><ul class="character-rules">${cardRules}</ul>` : ""}
    </section>

    <section class="card">
      <div class="row wrap" style="justify-content:space-between;align-items:flex-start;gap:10px">
        <div>
          <h2>行为账本</h2>
          <p class="sync-meta">只记录思考、学习和具体行动；普通消息与日常发送不写入。默认显示最近 60 条，可以继续加载更早的记录。</p>
        </div>
        <div class="row wrap" style="align-items:center;gap:8px">
          <select id="characterEventLevel" style="min-width:150px">
            <option value="1">思考 / 学习 / 行动</option>
            <option value="2">只看重要</option>
          </select>
          <button class="btn small" id="characterEventsRefresh" type="button">刷新</button>
        </div>
      </div>
      <div class="memory-list">${eventRows}</div>
      <div class="row wrap" style="margin-top:10px">
        <button class="btn small" id="characterEventsMore" type="button">${characterEventsHasMore === false ? "已经到最早了" : "加载更多（更早）"}</button>
      </div>
    </section>

    <section class="card">
      <div class="row wrap" style="justify-content:space-between">
        <div><h2>最近决策与思考</h2><p class="sync-meta">每轮模型的想法、工具调用和最终发出内容；思考过程来自模型的 reasoning，仅保存在本机。</p></div>
      </div>
      <div class="memory-list">${decisionRows}</div>
    </section>

    <section class="card">
      <div class="row wrap" style="justify-content:space-between">
        <div><h2>最近学习笔记</h2><p class="sync-meta">自习插件整理的内容；完整列表在「知识库 → 用户笔记」。</p></div>
      </div>
      <div class="memory-list">${knowledgeRows}</div>
    </section>
  `;

  $("#characterSaveVirtue").addEventListener("click", async () => {
    const axes = {};
    $$("[data-char-axis]", root).forEach((input) => {
      axes[input.dataset.charAxis] = Number(input.value);
    });
    try {
      const next = await api(`/api/admin/users/${userId}/character/virtue`, {
        method: "PUT", body: { axes },
      });
      toast("性格轴已保存");
      renderCharacterPanel(userId, next);
    } catch (error) { toast(error.message, true); }
  });
  $("#characterApplyMood").addEventListener("click", async () => {
    try {
      const next = await api(`/api/admin/users/${userId}/character/mood`, {
        method: "PUT",
        body: {
          tier: Number($("#characterMoodTier").value),
          cause: $("#characterMoodCause").value,
          special: $("#characterMoodSpecial").value,
        },
      });
      toast("心情已更新");
      renderCharacterPanel(userId, next);
    } catch (error) { toast(error.message, true); }
  });
  $("#characterClearSpecials").addEventListener("click", async () => {
    try {
      const next = await api(`/api/admin/users/${userId}/character/mood`, {
        method: "PUT", body: { clear_all: true },
      });
      toast("特殊情绪已清空");
      renderCharacterPanel(userId, next);
    } catch (error) { toast(error.message, true); }
  });
  $$("[data-clear-special]", root).forEach((button) => {
    button.addEventListener("click", async () => {
      try {
        const next = await api(`/api/admin/users/${userId}/character/mood`, {
          method: "PUT", body: { clear_special: button.dataset.clearSpecial },
        });
        renderCharacterPanel(userId, next);
      } catch (error) { toast(error.message, true); }
    });
  });
  $("#characterTarotReroll").addEventListener("click", async () => {
    try {
      const next = await api(`/api/admin/users/${userId}/character/tarot/reroll`, {
        method: "POST", body: {},
      });
      toast("已重新抽牌");
      renderCharacterPanel(userId, next);
    } catch (error) { toast(error.message, true); }
  });
  $("#characterTarotToggle").addEventListener("click", async () => {
    try {
      const next = await api(`/api/admin/users/${userId}/character/tarot`, {
        method: "PUT", body: { enabled: tarot.enabled === false },
      });
      renderCharacterPanel(userId, next);
    } catch (error) { toast(error.message, true); }
  });
  const eventLevel = $("#characterEventLevel");
  if (eventLevel) {
    eventLevel.value = String(characterEventMinLevel);
    eventLevel.addEventListener("change", () => {
      characterEventMinLevel = Number(eventLevel.value) || 1;
      loadCharacterPanel(userId);
    });
  }
  $("#characterEventsRefresh").addEventListener("click", () => loadCharacterPanel(userId));
  const moreEvents = $("#characterEventsMore");
  if (moreEvents) {
    moreEvents.disabled = characterEventsHasMore === false;
    moreEvents.addEventListener("click", () => loadMoreCharacterEvents(userId));
  }
  $("#characterReset").addEventListener("click", async () => {
    if (!confirm("把人格、心情、MBTI 和今日牌灵重置为初始状态？行为账本保留。")) return;
    try {
      const next = await api(`/api/admin/users/${userId}/character/reset`, {
        method: "POST", body: {},
      });
      toast("人格已重置");
      renderCharacterPanel(userId, next);
    } catch (error) { toast(error.message, true); }
  });
}

function stateInputs(values, labels, kind) {
  return Object.entries(labels)
    .map(([key, label]) => `
      <label class="field">
        <span>${esc(label)}</span>
        <input type="number" min="0" max="100" step="1"
          data-${kind}="${key}" value="${Math.round(Number(values[key] ?? 0))}">
      </label>`)
    .join("");
}

function renderMemory(userId, data) {
  const root = $("#memoryContent");
  const facts = data.facts || [];
  const tags = data.tags || [];
  const topics = data.topics || [];
  const thoughts = data.thoughts || [];
  const behavior = data.behavior || {};

  const factsHtml = facts.length
    ? facts.map((fact) => `
      <div class="memory-item">
        <div class="memory-item-head">
          <div>
            <span class="badge accent">${esc(FACT_KIND_LABELS[fact.kind] || fact.kind)}</span>
            ${fact.topic ? `<span class="badge">${esc(fact.topic)}</span>` : ""}
            <span class="badge">重要度 ${fact.importance}</span>
            ${fact.ts ? `<span class="badge">发生 ${esc(formatTs(fact.ts))}</span>` : ""}
            ${fact.status === "superseded" ? `<span class="badge danger">已取代</span>` : fact.active ? "" : `<span class="badge danger">已停用</span>`}
          </div>
          <div class="memory-actions">
            <button class="btn small" data-fact-edit="${fact.id}" type="button">编辑</button>
            <button class="btn small" data-fact-toggle="${fact.id}" type="button">${fact.active ? "停用" : "启用"}</button>
            <button class="btn small danger" data-fact-delete="${fact.id}" type="button">删除</button>
          </div>
        </div>
        <div class="memory-text">${esc(fact.content)}</div>
      </div>`).join("")
    : `<p class="hint">还没有长期记忆</p>`;

  const tagsHtml = tags.length
    ? tags.map((tag) => `
      <div class="memory-item">
        <div class="memory-item-head">
          <div>
            <span class="badge accent">${esc(tag.tag)}</span>
            <span class="badge">${esc(tag.value)}</span>
            <span class="badge">置信度 ${Number(tag.confidence).toFixed(2)}</span>
          </div>
          <div class="memory-actions">
            <button class="btn small" data-tag-edit="${esc(tag.tag)}" type="button">编辑</button>
            <button class="btn small danger" data-tag-delete="${esc(tag.tag)}" type="button">删除</button>
          </div>
        </div>
        ${tag.evidence ? `<div class="hint">证据：${esc(tag.evidence)}</div>` : ""}
      </div>`).join("")
    : `<p class="hint">还没有标签</p>`;

  const topicsHtml = topics.length
    ? topics.map((topic) => `
      <div class="memory-item">
        <div class="memory-item-head">
          <div>
            <span class="badge accent">${esc(TOPIC_STATUS_LABELS[topic.status] || topic.status)}</span>
            <span class="badge">${esc(topic.name)}</span>
            <span class="badge">重要度 ${topic.importance}</span>
            ${topic.next_check_at ? `<span class="badge">下次 ${esc(formatTs(topic.next_check_at))}</span>` : ""}
          </div>
          <div class="memory-actions">
            <button class="btn small" data-topic-edit="${esc(topic.name)}" type="button">编辑</button>
            <button class="btn small danger" data-topic-delete="${esc(topic.name)}" type="button">删除</button>
          </div>
        </div>
      </div>`).join("")
    : `<p class="hint">还没有话题</p>`;

  const thoughtsHtml = thoughts.length
    ? thoughts.map((thought) => `
      <div class="memory-item">
        <div class="memory-item-head">
          <div>
            <span class="badge ${thought.status === "pending" ? "accent" : ""}">${esc(THOUGHT_STATUS_LABELS[thought.status] || thought.status)}</span>
            <span class="badge">${esc(formatTs(thought.due_at))}</span>
            ${thought.topic ? `<span class="badge">${esc(thought.topic)}</span>` : ""}
          </div>
          <div class="memory-actions">
            ${thought.status === "pending" ? `<button class="btn small" data-thought-delay="${thought.id}" type="button">延后 30 分</button>` : ""}
            ${thought.status === "pending" ? `<button class="btn small" data-thought-cancel="${thought.id}" type="button">取消</button>` : ""}
            <button class="btn small danger" data-thought-delete="${thought.id}" type="button">删除</button>
          </div>
        </div>
        <div class="memory-text">${esc(thought.reason)}</div>
      </div>`).join("")
    : `<p class="hint">没有待触发</p>`;

  root.innerHTML = `
    <div class="subtabs" id="memoryTabs">
      <button type="button" data-mtab="relationship" class="active">关系</button>
      <button type="button" data-mtab="character">人格与心情</button>
      <button type="button" data-mtab="facts">长期记忆</button>
      <button type="button" data-mtab="topics">标签与话题</button>
      <button type="button" data-mtab="thoughts">待触发</button>
      <button type="button" data-mtab="messages">聊天记录</button>
    </div>
    <section class="card mem-panel" data-mpanel="relationship">
      <div class="row" style="justify-content:space-between">
        <div>
          <h2>关系</h2>
          <p class="hint">用户 {{name}} · 消息 {{messages}} · 助手轮次 {{turns}} · 主动 {{proactive}}</p>
        </div>
        <button class="btn small primary" id="memorySaveState" type="button">保存关系</button>
      </div>
      <div class="memory-grid">
        ${stateInputs(data.relationship || {}, REL_LABELS, "rel")}
      </div>
    </section>

    <section class="card mem-panel hidden" data-mpanel="character">
      <div id="characterContent"><p class="hint">打开后加载人格与心情…</p></div>
    </section>

    <section class="card mem-panel" data-mpanel="relationship">
      <div class="row" style="justify-content:space-between">
        <div>
          <h2>关系近况</h2>
          <p class="hint">一两句话概括现在的关系状态；每轮注入，修改后下一轮生效，清空后不再注入</p>
        </div>
        <button class="btn small primary" id="memorySaveNotes" type="button">保存近况</button>
      </div>
      <textarea id="memoryNotes" rows="3" maxlength="300" style="width:100%;resize:vertical">${esc(data.notes || "")}</textarea>
    </section>

    <section class="card mem-panel hidden" data-mpanel="facts">
      <div class="row" style="justify-content:space-between">
        <h2>长期记忆</h2>
        <button class="btn small" id="memoryAddFact" type="button">添加记忆</button>
      </div>
      <div class="memory-list">${factsHtml}</div>
    </section>

    <section class="card mem-panel hidden" data-mpanel="topics">
      <div class="row" style="justify-content:space-between">
        <h2>标签</h2>
        <button class="btn small" id="memoryAddTag" type="button">添加标签</button>
      </div>
      <div class="memory-list">${tagsHtml}</div>
    </section>

    <section class="card mem-panel hidden" data-mpanel="topics">
      <div class="row" style="justify-content:space-between">
        <h2>话题</h2>
        <button class="btn small" id="memoryAddTopic" type="button">添加话题</button>
      </div>
      <div class="memory-list">${topicsHtml}</div>
    </section>

    <section class="card mem-panel hidden" data-mpanel="thoughts">
      <div class="row" style="justify-content:space-between">
        <h2>待触发</h2>
        <button class="btn small" id="memoryAddThought" type="button">添加待触发</button>
      </div>
      <div class="memory-list">${thoughtsHtml}</div>
    </section>

    <section class="card mem-panel hidden" data-mpanel="messages">
      <div class="row" style="justify-content:space-between">
        <h2>聊天记录</h2>
        <span class="hint">删除不可恢复</span>
      </div>
      <div class="search-row">
        <input type="text" id="memoryMessageSearch" placeholder="搜索关键词，留空看最近 50 条">
        <button class="btn small" id="memoryMessageSearchBtn" type="button">搜索</button>
      </div>
      <div id="memoryMessages" class="memory-list"></div>
    </section>
  `;

  const user = data.user || {};
  memoryBotName = String(user.effective_bot_name || user.bot_name || "");
  root.querySelector("section .hint").textContent =
    `${user.display_name || user.platform_id || "用户"} · 消息 ${behavior.user_messages || 0} · 助手轮次 ${behavior.assistant_turns || 0} · 主动 ${behavior.proactive_turns || 0}`;
  $$("#memoryTabs button[data-mtab]", root).forEach((button) => {
    button.addEventListener("click", () => {
      const tab = button.dataset.mtab;
      $$("#memoryTabs button[data-mtab]", root).forEach((item) =>
        item.classList.toggle("active", item === button)
      );
      $$("[data-mpanel]", root).forEach((panel) =>
        panel.classList.toggle("hidden", panel.dataset.mpanel !== tab)
      );
      if (tab === "character") loadCharacterPanel(userId);
    });
  });

  $("#memorySaveState").addEventListener("click", () => saveMemoryState(userId));
  $("#memorySaveNotes").addEventListener("click", async () => {
    try {
      await api(`/api/admin/users/${userId}/notes`, {
        method: "PUT",
        body: { notes: $("#memoryNotes").value },
      });
      toast("关系近况已保存");
      await loadMemoryData(userId);
    } catch (error) { toast(error.message, true); }
  });

  $("#memoryAddFact").addEventListener("click", () => openFactModal(userId, null));
  $("#memoryAddTag").addEventListener("click", () => openTagModal(userId, null));
  $("#memoryAddTopic").addEventListener("click", () => openTopicModal(userId, null));
  $("#memoryAddThought").addEventListener("click", () => openThoughtModal(userId));

  $("#memoryMessageSearchBtn").addEventListener("click", () =>
    loadMemoryMessages(userId, $("#memoryMessageSearch").value.trim())
  );
  $("#memoryMessageSearch").addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      loadMemoryMessages(userId, $("#memoryMessageSearch").value.trim());
    }
  });

  renderMemoryMessages(userId, data.messages || []);
  bindMemoryActions(userId);
}

function renderMemoryMessages(userId, rows) {
  const box = $("#memoryMessages");
  if (!box) return;
  if (!rows.length) {
    box.innerHTML = `<p class="hint">没有消息</p>`;
    return;
  }
  box.innerHTML = rows.map((row) => `
    <div class="message-row">
      <span class="message-role">${row.role === "assistant" ? esc(memoryBotName || chat.botNames[userId] || appState.defaultBotName || "她") : "用户"}</span>
      <div class="message-body">
        <div class="hint">${esc(formatTs(row.ts))} · ${esc(row.channel || "text")}</div>
        ${esc(row.text)}
      </div>
      <button class="btn small danger" data-message-delete="${row.id}" type="button">删除</button>
    </div>`).join("");
}

async function loadMemoryMessages(userId, query) {
  try {
    const suffix = query ? `&query=${encodeURIComponent(query)}` : "";
    const data = await api(`/api/admin/users/${userId}/messages?limit=50${suffix}`);
    renderMemoryMessages(userId, data.items || []);
  } catch (error) { toast(error.message, true); }
}

async function saveMemoryState(userId) {
  const mood = {};
  const relationship = {};
  $$("[data-mood]", $("#memoryContent")).forEach((input) => {
    mood[input.dataset.mood] = Number(input.value);
  });
  $$("[data-rel]", $("#memoryContent")).forEach((input) => {
    relationship[input.dataset.rel] = Number(input.value);
  });
  try {
    await api(`/api/admin/users/${userId}/state`, {
      method: "PUT", body: { mood, relationship },
    });
    toast("关系已保存");
    await loadMemoryData(userId);
  } catch (error) { toast(error.message, true); }
}

function bindMemoryActions(userId) {
  const root = $("#memoryContent");
  root.onclick = async (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    if (button.dataset.factEdit) {
      const fact = memoryCache.facts.find((item) => String(item.id) === button.dataset.factEdit);
      if (fact) openFactModal(userId, fact);
      return;
    }
    if (button.dataset.factToggle) {
      const fact = memoryCache.facts.find((item) => String(item.id) === button.dataset.factToggle);
      if (!fact) return;
      try {
        await api(`/api/admin/users/${userId}/facts/${fact.id}`, {
          method: "PUT", body: { active: !fact.active },
        });
        await loadMemoryData(userId);
      } catch (error) { toast(error.message, true); }
      return;
    }
    if (button.dataset.factDelete) {
      if (!confirm("删除这条事实？")) return;
      try {
        await api(`/api/admin/users/${userId}/facts/${button.dataset.factDelete}`, { method: "DELETE" });
        toast("已删除");
        await loadMemoryData(userId);
      } catch (error) { toast(error.message, true); }
      return;
    }
    if (button.dataset.tagEdit) {
      const tag = memoryCache.tags.find((item) => item.tag === button.dataset.tagEdit);
      if (tag) openTagModal(userId, tag);
      return;
    }
    if (button.dataset.tagDelete) {
      if (!confirm("删除这个标签？")) return;
      try {
        await api(`/api/admin/users/${userId}/tags?tag=${encodeURIComponent(button.dataset.tagDelete)}`, { method: "DELETE" });
        toast("已删除");
        await loadMemoryData(userId);
      } catch (error) { toast(error.message, true); }
      return;
    }
    if (button.dataset.topicEdit) {
      const topic = memoryCache.topics.find((item) => item.name === button.dataset.topicEdit);
      if (topic) openTopicModal(userId, topic);
      return;
    }
    if (button.dataset.topicDelete) {
      if (!confirm("删除这个话题？")) return;
      try {
        await api(`/api/admin/users/${userId}/topics?name=${encodeURIComponent(button.dataset.topicDelete)}`, { method: "DELETE" });
        toast("已删除");
        await loadMemoryData(userId);
      } catch (error) { toast(error.message, true); }
      return;
    }
    if (button.dataset.thoughtDelay) {
      try {
        await api(`/api/admin/users/${userId}/thoughts/${button.dataset.thoughtDelay}`, {
          method: "PUT", body: { in_minutes: 30 },
        });
        toast("已延后 30 分钟");
        await loadMemoryData(userId);
      } catch (error) { toast(error.message, true); }
      return;
    }
    if (button.dataset.thoughtCancel) {
      try {
        await api(`/api/admin/users/${userId}/thoughts/${button.dataset.thoughtCancel}`, {
          method: "PUT", body: { status: "cancelled" },
        });
        toast("已取消");
        await loadMemoryData(userId);
      } catch (error) { toast(error.message, true); }
      return;
    }
    if (button.dataset.thoughtDelete) {
      if (!confirm("删除这条待触发？")) return;
      try {
        await api(`/api/admin/users/${userId}/thoughts/${button.dataset.thoughtDelete}`, { method: "DELETE" });
        toast("已删除");
        await loadMemoryData(userId);
      } catch (error) { toast(error.message, true); }
      return;
    }
    if (button.dataset.messageDelete) {
      if (!confirm("删除这条聊天记录？不可恢复。")) return;
      try {
        await api(`/api/admin/users/${userId}/messages/${button.dataset.messageDelete}`, { method: "DELETE" });
        toast("已删除");
        await loadMemoryMessages(userId, $("#memoryMessageSearch").value.trim());
      } catch (error) { toast(error.message, true); }
      return;
    }
  };
}

function openFactModal(userId, fact) {
  const editing = Boolean(fact);
  openModal(`
    <h2 style="margin-top:0">${editing ? "编辑记忆" : "添加记忆"}</h2>
    <form id="memoryFactForm">
      <div class="create-grid">
        <label class="field"><span>类型</span>
          <select name="kind">${Object.entries(FACT_KIND_LABELS).map(([key, label]) => `<option value="${key}" ${fact && fact.kind === key ? "selected" : ""}>${label}</option>`).join("")}</select>
        </label>
        <label class="field"><span>重要度</span>
          <input type="number" name="importance" min="1" max="5" value="${fact ? fact.importance : 3}">
        </label>
        <label class="field full"><span>话题</span>
          <input type="text" name="topic" value="${fact ? esc(fact.topic) : ""}" placeholder="可选">
        </label>
        <label class="field full"><span>内容</span>
          <textarea name="content" rows="4">${fact ? esc(fact.content) : ""}</textarea>
        </label>
      </div>
      <div class="row" style="margin-top:14px"><button class="btn primary" type="submit">保存</button></div>
    </form>
  `);
  $("#memoryFactForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const body = {
      kind: form.get("kind"),
      importance: Number(form.get("importance") || 3),
      topic: form.get("topic") || "",
      content: form.get("content") || "",
    };
    try {
      if (editing) {
        await api(`/api/admin/users/${userId}/facts/${fact.id}`, { method: "PUT", body });
      } else {
        await api(`/api/admin/users/${userId}/facts`, { method: "POST", body });
      }
      closeModal();
      toast("已保存");
      await loadMemoryData(userId);
    } catch (error) { toast(error.message, true); }
  });
}

function openTagModal(userId, tag) {
  const editing = Boolean(tag);
  openModal(`
    <h2 style="margin-top:0">${editing ? "编辑标签" : "添加标签"}</h2>
    <form id="memoryTagForm">
      <div class="create-grid">
        <label class="field"><span>标签</span>
          <input type="text" name="tag" value="${tag ? esc(tag.tag) : ""}" ${editing ? "readonly" : ""}>
        </label>
        <label class="field"><span>值</span>
          <input type="text" name="value" value="${tag ? esc(tag.value) : ""}">
        </label>
        <label class="field"><span>置信度 0–1</span>
          <input type="number" name="confidence" min="0" max="1" step="0.05" value="${tag ? tag.confidence : 0.6}">
        </label>
        <label class="field full"><span>证据</span>
          <input type="text" name="evidence" value="${tag ? esc(tag.evidence) : ""}">
        </label>
      </div>
      <div class="row" style="margin-top:14px"><button class="btn primary" type="submit">保存</button></div>
    </form>
  `);
  $("#memoryTagForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    try {
      await api(`/api/admin/users/${userId}/tags`, {
        method: "PUT",
        body: {
          tag: form.get("tag"),
          value: form.get("value"),
          confidence: Number(form.get("confidence") || 0.5),
          evidence: form.get("evidence") || "",
        },
      });
      closeModal();
      toast("已保存");
      await loadMemoryData(userId);
    } catch (error) { toast(error.message, true); }
  });
}

function openTopicModal(userId, topic) {
  const editing = Boolean(topic);
  openModal(`
    <h2 style="margin-top:0">${editing ? "编辑话题" : "添加话题"}</h2>
    <form id="memoryTopicForm">
      <div class="create-grid">
        <label class="field"><span>话题名</span>
          <input type="text" name="name" value="${topic ? esc(topic.name) : ""}" ${editing ? "readonly" : ""}>
        </label>
        <label class="field"><span>状态</span>
          <select name="status">${Object.entries(TOPIC_STATUS_LABELS).map(([key, label]) => `<option value="${key}" ${topic && topic.status === key ? "selected" : ""}>${label}</option>`).join("")}</select>
        </label>
        <label class="field"><span>重要度</span>
          <input type="number" name="importance" min="1" max="5" value="${topic ? topic.importance : 3}">
        </label>
        <label class="field"><span>下次检查（可选）</span>
          <input type="datetime-local" name="next_check" value="${topic ? datetimeLocalValue(topic.next_check_at) : ""}">
        </label>
      </div>
      <div class="row" style="margin-top:14px"><button class="btn primary" type="submit">保存</button></div>
    </form>
  `);
  $("#memoryTopicForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const next = String(form.get("next_check") || "");
    const body = {
      name: form.get("name"),
      status: form.get("status"),
      importance: Number(form.get("importance") || 3),
      next_check_at: next ? new Date(next).getTime() / 1000 : null,
    };
    try {
      if (editing) {
        await api(`/api/admin/users/${userId}/topics`, { method: "PUT", body });
      } else {
        await api(`/api/admin/users/${userId}/topics`, { method: "PUT", body });
      }
      closeModal();
      toast("已保存");
      await loadMemoryData(userId);
    } catch (error) { toast(error.message, true); }
  });
}

function openThoughtModal(userId) {
  openModal(`
    <h2 style="margin-top:0">添加待触发</h2>
    <form id="memoryThoughtForm">
      <div class="create-grid">
        <label class="field"><span>多少分钟后</span>
          <input type="number" name="in_minutes" min="1" value="30">
        </label>
        <label class="field"><span>话题</span>
          <input type="text" name="topic" placeholder="可选">
        </label>
        <label class="field full"><span>原因</span>
          <input type="text" name="reason" value="主动想想">
        </label>
      </div>
      <div class="row" style="margin-top:14px"><button class="btn primary" type="submit">添加</button></div>
    </form>
  `);
  $("#memoryThoughtForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    try {
      await api(`/api/admin/users/${userId}/thoughts`, {
        method: "POST",
        body: {
          in_minutes: Number(form.get("in_minutes") || 30),
          topic: form.get("topic") || "",
          reason: form.get("reason") || "主动想想",
        },
      });
      closeModal();
      toast("已添加");
      await loadMemoryData(userId);
    } catch (error) { toast(error.message, true); }
  });
}

/* ---------------- knowledge ---------------- */

let knowledgeUserId = null;
let knowledgePartition = "user";
let knowledgeLibraryData = { items: [], tags: [] };
let knowledgeLibraryQuery = "";
let knowledgeLibraryTag = "";
let knowledgeStickerData = { items: [], total: 0 };
let knowledgeStickerQuery = "";

async function loadKnowledgePage() {
  try {
    knowledgeUserId = await fillUserSelect($("#knowledgeUser"), knowledgeUserId);
  } catch (error) {
    toast(error.message, true);
  }
  setKnowledgePartition(knowledgePartition);
}

function setKnowledgePartition(partition) {
  knowledgePartition = partition;
  $$("#knowledgePartitions button[data-kpart]").forEach((button) =>
    button.classList.toggle("active", button.dataset.kpart === partition)
  );
  $("#knowledgeUserPanel").classList.toggle("hidden", partition !== "user");
  $("#knowledgeLibraryPanel").classList.toggle("hidden", partition !== "library");
  $("#knowledgeMemePanel").classList.toggle("hidden", partition !== "memes");
  $("#knowledgeStickerPanel").classList.toggle("hidden", partition !== "stickers");
  $("#knowledgeUserPicker").classList.toggle("hidden", partition !== "user");
  if (partition === "user") loadUserKnowledge();
  if (partition === "library") loadKnowledgeLibrary();
  if (partition === "memes") loadMemeWiki();
  if (partition === "stickers") loadKnowledgeStickers();
}

async function loadUserKnowledge() {
  const root = $("#knowledgeContent");
  if (!knowledgeUserId) {
    root.innerHTML = `<div class="card"><p class="hint">还没有用户。</p></div>`;
    return;
  }
  root.innerHTML = `<div class="card"><p class="sync-meta">加载中…</p></div>`;
  try {
    const data = await api(
      `/api/admin/users/${knowledgeUserId}/knowledge`
    );
    renderUserKnowledge(data);
  } catch (error) {
    root.innerHTML = `<div class="card"><p class="error">${esc(error.message)}</p></div>`;
  }
}

function renderUserKnowledge(data) {
  const root = $("#knowledgeContent");
  const notes = data.notes || [];
  const body = notes.length
    ? notes.map(knowledgeNoteHtml).join("")
    : `<div class="card"><p class="sync-meta">这个用户还没有自习笔记。自习插件启用后会按兴趣整理带来源的笔记，并在写用户笔记时同步一份到全局知识库。</p></div>`;
  root.innerHTML = `
    <section class="card">
      <div class="row wrap" style="justify-content:space-between;align-items:flex-start">
        <div>
          <h2>用户知识笔记</h2>
          <p class="sync-meta">共 ${notes.length} 条 · 用户笔记不做分类，标签只用于检索；删除不可恢复</p>
        </div>
        <span class="badge ${notes.length ? "ok" : "warn"}">${notes.length ? "有笔记" : "空"}</span>
      </div>
    </section>
    <section class="card"><div class="memory-list">${body}</div></section>`;
  $$("[data-knowledge-delete]", root).forEach((button) => {
    button.addEventListener("click", async () => {
      if (!confirm("删除这条知识笔记？")) return;
      try {
        await api(
          `/api/admin/users/${knowledgeUserId}/knowledge/${button.dataset.knowledgeDelete}`,
          { method: "DELETE" }
        );
        toast("笔记已删除");
        await loadUserKnowledge();
      } catch (error) { toast(error.message, true); }
    });
  });
}

function knowledgeNoteHtml(note) {
  const tags = String(note.tags || "").split(/[,、]/).filter(Boolean);
  return `
    <div class="memory-item">
      <div class="memory-item-head">
        <div>
          <div class="row wrap" style="gap:8px">
            <span class="badge">${esc(note.topic || "自习")}</span>
            <span class="badge">${esc(formatTs(note.ts))}</span>
            ${tags.map((tag) => `<span class="badge accent">${esc(tag)}</span>`).join("")}
          </div>
          <div class="memory-text" style="margin-top:6px"><strong>${esc(note.title)}</strong><br>${esc(note.summary)}</div>
          ${note.thought ? `<div class="sync-meta">想法：${esc(note.thought)}</div>` : ""}
        </div>
        <div class="memory-actions">
          ${note.source_url ? `<a class="btn small" href="${esc(note.source_url)}" target="_blank" rel="noopener">来源</a>` : ""}
          <button class="btn small danger" data-knowledge-delete="${note.id}" type="button">删除</button>
        </div>
      </div>
    </div>`;
}

async function loadKnowledgeLibrary() {
  const root = $("#knowledgeLibraryContent");
  root.innerHTML = `<div class="card"><p class="sync-meta">加载中…</p></div>`;
  try {
    const params = new URLSearchParams({ limit: "200" });
    if (knowledgeLibraryQuery) params.set("query", knowledgeLibraryQuery);
    if (knowledgeLibraryTag) params.set("tag", knowledgeLibraryTag);
    const data = await api(`/api/admin/knowledge/library?${params}`);
    knowledgeLibraryData = data;
    renderKnowledgeLibrary();
  } catch (error) {
    root.innerHTML = `<div class="card"><p class="error">${esc(error.message)}</p></div>`;
  }
}

function renderKnowledgeLibrary() {
  const root = $("#knowledgeLibraryContent");
  const items = knowledgeLibraryData.items || [];
  const tags = knowledgeLibraryData.tags || [];
  const tagBar = $("#knowledgeLibraryTags");
  if (tagBar) {
    tagBar.innerHTML = `
      <button type="button" data-ltag="" class="${knowledgeLibraryTag ? "" : "active"}">全部</button>
      ${tags.map((tag) => `<button type="button" data-ltag="${esc(tag.name)}" class="${knowledgeLibraryTag === tag.name ? "active" : ""}">${esc(tag.name)} ${tag.count}</button>`).join("")}
    `;
    $$("#knowledgeLibraryTags button[data-ltag]").forEach((button) => {
      button.addEventListener("click", () => {
        knowledgeLibraryTag = button.dataset.ltag || "";
        loadKnowledgeLibrary();
      });
    });
  }
  if (!items.length) {
    root.innerHTML = `<div class="card"><p class="hint">${knowledgeLibraryTag ? `标签「${esc(knowledgeLibraryTag)}」下还没有条目。` : "全局知识库还没有条目。自习插件写完用户笔记时会自动同步一份到这里。"}</p></div>`;
    return;
  }
  root.innerHTML = items.map((entry) => `
    <section class="card">
      <div class="row wrap" style="justify-content:space-between;align-items:flex-start;gap:10px">
        <label class="row" style="gap:8px;align-items:flex-start;cursor:pointer">
          <input type="checkbox" data-library-id="${entry.id}" style="margin-top:5px">
          <div>
            <div class="row wrap" style="gap:6px">
              <span class="badge">${esc(formatTs(entry.ts))}</span>
              ${String(entry.tags || "").split(/[,、]/).filter(Boolean).slice(0, 5).map((tag) => `<span class="badge accent">${esc(tag)}</span>`).join("")}
            </div>
            <div class="memory-text" style="margin-top:6px"><strong>${esc(entry.title)}</strong><br>${esc(entry.summary)}</div>
            ${entry.thought ? `<div class="sync-meta">想法：${esc(entry.thought)}</div>` : ""}
          </div>
        </label>
        <div class="memory-actions">
          ${entry.source_url ? `<a class="btn small" href="${esc(entry.source_url)}" target="_blank" rel="noopener">来源</a>` : ""}
          <button class="btn small danger" data-library-delete="${entry.id}" type="button">删除</button>
        </div>
      </div>
    </section>`).join("");
  $$("[data-library-delete]", root).forEach((button) => {
    button.addEventListener("click", async () => {
      if (!confirm("从全局知识库删除这条？已复制到用户的知识不会受影响。")) return;
      try {
        await api(`/api/admin/knowledge/library/${button.dataset.libraryDelete}`, {
          method: "DELETE",
        });
        toast("已从全局知识库删除");
        await loadKnowledgeLibrary();
      } catch (error) { toast(error.message, true); }
    });
  });
}

async function presetSelectedLibrary() {
  if (!knowledgeUserId) {
    toast("先在用户笔记里选择一个用户", true);
    return;
  }
  const ids = $$("[data-library-id]", $("#knowledgeLibraryContent"))
    .filter((input) => input.checked)
    .map((input) => Number(input.dataset.libraryId));
  if (!ids.length) {
    toast("先勾选要复制的条目", true);
    return;
  }
  try {
    const result = await api(`/api/admin/users/${knowledgeUserId}/knowledge/preset`, {
      method: "POST",
      body: { ids },
    });
    toast(`已复制 ${result.added || 0} 条到该用户`);
  } catch (error) { toast(error.message, true); }
}

async function loadKnowledgeStickers() {
  const root = $("#knowledgeStickerContent");
  root.innerHTML = `<div class="card"><p class="sync-meta">加载中…</p></div>`;
  try {
    const params = new URLSearchParams({ limit: "200" });
    if (knowledgeStickerQuery) params.set("query", knowledgeStickerQuery);
    knowledgeStickerData = await api(`/api/admin/stickers?${params}`);
    renderKnowledgeStickers();
  } catch (error) {
    root.innerHTML = `<div class="card"><p class="error">${esc(error.message)}</p></div>`;
  }
}

function renderKnowledgeStickers() {
  const root = $("#knowledgeStickerContent");
  const items = knowledgeStickerData.items || [];
  const total = Number(knowledgeStickerData.total || 0);
  $("#stickerStats").textContent = `共 ${total} 张${knowledgeStickerQuery ? ` · 搜索「${knowledgeStickerQuery}」` : ""}；描述用于让 doki 按情绪检索，改完下一轮生效`;
  if (!items.length) {
    root.innerHTML = `<div class="card"><p class="hint">${knowledgeStickerQuery ? "没有匹配的表情包。" : "表情库还是空的；归档导入时会自动建立图片表情索引。"}</p></div>`;
    return;
  }
  root.innerHTML = items.map((item) => `
    <section class="card">
      <div class="row wrap" style="justify-content:space-between;align-items:flex-start;gap:12px">
        <div style="flex:1;min-width:260px">
          <div class="row wrap" style="gap:6px">
            <span class="badge">${esc(item.tags || "未分类")}</span>
            <span class="badge">${fmtBytes(item.size)}</span>
            ${item.exists ? "" : `<span class="badge warn">原图缺失</span>`}
          </div>
          <label class="sync-meta" style="display:block;margin-top:8px">描述
            <input type="text" data-sticker-desc="${esc(item.id)}" value="${esc(item.description)}" style="width:100%;margin-top:4px">
          </label>
          <label class="sync-meta" style="display:block;margin-top:6px">标签
            <input type="text" data-sticker-tags="${esc(item.id)}" value="${esc(item.tags)}" placeholder="例如 无语、开心、抱抱" style="width:100%;margin-top:4px">
          </label>
          <p class="sync-meta" style="margin:6px 0 0">${esc(item.path)}</p>
        </div>
        <div class="memory-actions">
          <button class="btn small primary" data-sticker-save="${esc(item.id)}" type="button">保存</button>
          <button class="btn small danger" data-sticker-delete="${esc(item.id)}" type="button">移出表情库</button>
        </div>
      </div>
    </section>`).join("");
  $$("[data-sticker-save]", root).forEach((button) => {
    button.addEventListener("click", async () => {
      const id = button.dataset.stickerSave;
      const description = $(`[data-sticker-desc="${CSS.escape(id)}"]`, root)?.value.trim() || "";
      const tags = $(`[data-sticker-tags="${CSS.escape(id)}"]`, root)?.value.trim() || "";
      if (!description) {
        toast("描述不能为空", true);
        return;
      }
      button.disabled = true;
      try {
        await api(`/api/admin/stickers/${encodeURIComponent(id)}`, {
          method: "PATCH",
          body: { description, tags },
        });
        toast("表情描述已保存");
        await loadKnowledgeStickers();
      } catch (error) {
        toast(error.message, true);
      } finally {
        button.disabled = false;
      }
    });
  });
  $$("[data-sticker-delete]", root).forEach((button) => {
    button.addEventListener("click", async () => {
      if (!confirm("从表情库移出这张？原图仍保留在聊天归档里，不会删除。")) return;
      try {
        await api(`/api/admin/stickers/${encodeURIComponent(button.dataset.stickerDelete)}`, {
          method: "DELETE",
        });
        toast("已移出表情库");
        await loadKnowledgeStickers();
      } catch (error) { toast(error.message, true); }
    });
  });
}

$$("#knowledgePartitions button[data-kpart]").forEach((button) => {
  button.addEventListener("click", () => setKnowledgePartition(button.dataset.kpart));
});
$("#knowledgeUser").addEventListener("change", () => {
  knowledgeUserId = Number($("#knowledgeUser").value) || null;
  if (knowledgePartition === "user") loadUserKnowledge();
});
$("#knowledgeRefresh").addEventListener("click", () => {
  if (knowledgePartition === "library") loadKnowledgeLibrary();
  else if (knowledgePartition === "memes") loadMemeWiki();
  else if (knowledgePartition === "stickers") loadKnowledgeStickers();
  else loadUserKnowledge();
});
$("#knowledgeLibrarySearchBtn").addEventListener("click", () => {
  knowledgeLibraryQuery = $("#knowledgeLibrarySearch").value.trim();
  loadKnowledgeLibrary();
});
$("#knowledgeLibrarySearch").addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    knowledgeLibraryQuery = $("#knowledgeLibrarySearch").value.trim();
    loadKnowledgeLibrary();
  }
});
$("#knowledgeLibraryPreset").addEventListener("click", presetSelectedLibrary);
$("#stickerSearchBtn").addEventListener("click", () => {
  knowledgeStickerQuery = $("#stickerSearch").value.trim();
  loadKnowledgeStickers();
});
$("#stickerSearch").addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    knowledgeStickerQuery = $("#stickerSearch").value.trim();
    loadKnowledgeStickers();
  }
});

/* ---------------- voices ---------------- */

let voiceData = null;

async function loadVoices() {
  const root = $("#voicesContent");
  root.innerHTML = `<div class="card"><p class="sync-meta">加载中…</p></div>`;
  try {
    voiceData = await api("/api/admin/voices");
    renderVoices();
  } catch (error) {
    root.innerHTML = `<div class="card"><p class="error">${esc(error.message)}</p></div>`;
  }
}

function renderVoices() {
  const root = $("#voicesContent");
  root.innerHTML = `<div class="stack" id="voiceList"></div>`;
  const list = $("#voiceList");
  if (!voiceData.items.length) {
    list.innerHTML = `<div class="card"><p class="sync-meta">还没有音色档案；点右上角「新建音色」创建第一套。</p></div>`;
    return;
  }
  for (const profile of voiceData.items) {
    const card = document.createElement("section");
    card.className = "card voice-card";
    const tags = [];
    if (profile.archived) tags.push(`<span class="badge">已归档</span>`);
    tags.push(`<span class="badge accent">${esc(profile.provider)} / ${esc(profile.mode)}</span>`);
    if (profile.assigned_users) {
      tags.push(`<span class="badge ok">${profile.assigned_users} 个用户使用</span>`);
    }
    card.innerHTML = `
      <div class="voice-head">
        <div>
          <h2>${esc(profile.name)}</h2>
          <div class="voice-meta">
            ${tags.join("")}
            <span class="sync-meta">模型：${esc(profile.model || "—")} · 语速：${esc(profile.speed)}</span>
          </div>
        </div>
      </div>
      <div class="voice-preview">
        <input type="text" value="你好呀，今天过得怎么样？" data-preview-text="${profile.id}">
        <button class="btn small" data-preview="${profile.id}" type="button">试听</button>
        ${profile.has_reference ? `<button class="btn small ghost" data-ref="${profile.id}" type="button">参考音频</button>` : ""}
      </div>
      <div class="voice-actions">
        ${profile.provider === "siliconflow" && profile.has_reference && !profile.archived ? `<button class="btn small" data-upload="${profile.id}" type="button">上传到 SiliconFlow</button>` : ""}
        ${!profile.archived ? `<button class="btn small" data-archive="${profile.id}" type="button">归档</button>` : ""}
        <button class="btn small danger" data-delete="${profile.id}" type="button">删除</button>
      </div>
      <div class="voice-meta">
        ${profile.voice_uri ? `<span class="sync-meta">voice URI：${esc(profile.voice_uri.slice(0, 26))}…</span>` : ""}
        ${profile.reference_text ? `<span class="sync-meta">逐字稿：${esc(profile.reference_text.slice(0, 40))}…</span>` : ""}
      </div>
      <audio class="voice-player" data-player="${profile.id}" controls preload="none" style="display:none"></audio>
    `;
    list.appendChild(card);
  }

  list.addEventListener("click", async (event) => {
    const target = event.target.closest("button");
    if (!target) return;
    try {
      if (target.dataset.preview) {
        const id = target.dataset.preview;
        const text = $(`[data-preview-text="${id}"]`).value;
        target.disabled = true;
        const data = await api(`/api/admin/voices/${id}/preview`, { method: "POST", body: { text } });
        const player = $(`[data-player="${id}"]`);
        player.style.display = "block";
        player.src = data.audio_url;
        await player.play();
      } else if (target.dataset.ref) {
        const id = target.dataset.ref;
        const player = $(`[data-player="${id}"]`);
        player.style.display = "block";
        player.src = `/api/admin/voices/${id}/reference`;
        await player.play();
      } else if (target.dataset.archive) {
        if (!confirm("归档这个音色？文件会保留，已分配的用户会回退到默认音色。")) return;
        await api(`/api/admin/voices/${target.dataset.archive}/archive`, { method: "POST", body: {} });
        toast("已归档");
        await loadVoices();
      } else if (target.dataset.delete) {
        if (!confirm("删除这个音色？已分配的用户会回退到默认音色，参考音频文件会保留。")) return;
        await api(`/api/admin/voices/${target.dataset.delete}`, { method: "DELETE" });
        toast("已删除");
        await loadVoices();
      } else if (target.dataset.upload) {
        target.disabled = true;
        toast("正在上传到 SiliconFlow…");
        await api(`/api/admin/voices/${target.dataset.upload}/upload-provider`, { method: "POST", body: {} });
        toast("已上传并切换为 upload 模式");
        await loadVoices();
      }
    } catch (error) {
      toast(error.message, true);
    } finally {
      target.disabled = false;
    }
  });
}

function openVoiceCreateModal() {
  const defaults = voiceData?.defaults || {};
  openModal(`
    <h2 style="margin-top:0">新建音色</h2>
    <p class="sync-meta">属于共享音色库；创建后在「用户 → 配置」里分配给用户。SiliconFlow 支持 references（参考音频 + 逐字稿）和 upload；MiMo 为预设音色，Breeze 会先克隆并保存 voice_id。</p>
    <form id="voiceForm">
      <div class="create-grid">
        <label class="field"><span>名称</span><input type="text" name="name" placeholder="例如：简单音色"></label>
        <label class="field"><span>供应商</span>
          <select name="provider" id="voiceProvider">
            <option value="siliconflow">SiliconFlow</option>
            <option value="breeze">Breeze Blue</option>
            <option value="mimo">MiMo</option>
          </select>
        </label>
        <label class="field" data-sf><span>模式</span>
          <select name="mode" id="voiceMode">
            <option value="references">references（带参考音频）</option>
            <option value="upload">upload（上传音色 URI）</option>
          </select>
        </label>
        <label class="field" data-sf><span>模型</span><input type="text" name="model" value="${esc(defaults.siliconflow_model || "")}"></label>
        <label class="field" data-sf><span>语速</span><input type="number" name="speed" value="0.8" min="0.5" max="1.5" step="0.05"></label>
        <label class="field" data-mimo style="display:none"><span>MiMo 音色名</span><input type="text" name="voice_name" value="${esc(defaults.mimo_voice || "茉莉")}"></label>
        <p class="field-help full" data-breeze style="display:none">Breeze Blue 可以直接填入已有的 voice_id 导入，也可以上传 3 秒以上、不超过 5 MB 的参考音频现场克隆；两者都填时优先使用 voice_id。</p>
        <label class="field full" data-breeze-id style="display:none"><span>已有 Breeze voice_id（可选）</span><input type="text" name="voice_id" placeholder="例如：xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx" autocomplete="off"></label>
        <label class="field full" data-audio><span>参考音频（mp3/wav/m4a/flac/ogg；SiliconFlow ≤30 MB，Breeze ≤5 MB）</span><input type="file" name="audio" accept="audio/*"></label>
        <label class="field full" data-sf><span>参考音频逐字稿</span><textarea name="transcript" rows="3" placeholder="references 模式必填；upload 模式上传到 SiliconFlow 时也需要"></textarea></label>
      </div>
      <div class="row" style="margin-top:14px">
        <button class="btn primary" type="submit">创建音色</button>
      </div>
    </form>
  `);
  const providerSelect = $("#voiceProvider");
  const toggle = () => {
    const provider = providerSelect.value;
    const isMimo = provider === "mimo";
    const isBreeze = provider === "breeze";
    $$("[data-sf]").forEach((node) => { node.style.display = isMimo || isBreeze ? "none" : ""; });
    $$("[data-mimo]").forEach((node) => { node.style.display = isMimo ? "" : "none"; });
    $$("[data-breeze]").forEach((node) => { node.style.display = isBreeze ? "" : "none"; });
    $$("[data-breeze-id]").forEach((node) => { node.style.display = isBreeze ? "" : "none"; });
    $$("[data-audio]").forEach((node) => { node.style.display = isMimo ? "none" : ""; });
  };
  providerSelect.addEventListener("change", toggle);
  toggle();
  $("#voiceForm").addEventListener("submit", createVoice);
}

async function createVoice(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const formData = new FormData(form);
  formData.delete("audio");
  const fileInput = form.querySelector('input[type="file"]');
  if (fileInput && fileInput.files[0]) formData.append("audio", fileInput.files[0]);
  if ((formData.get("provider") || "siliconflow") === "mimo") {
    formData.delete("audio");
    formData.delete("transcript");
  } else if (formData.get("provider") === "breeze") {
    formData.delete("transcript");
    formData.delete("model");
    if (String(formData.get("voice_id") || "").trim()) {
      formData.delete("audio");
    }
  }
  const submit = form.querySelector('button[type="submit"]');
  submit.disabled = true;
  try {
    await api("/api/admin/voices", { form: formData });
    toast("音色档案已创建");
    closeModal();
    await loadVoices();
  } catch (error) {
    toast(error.message, true);
  } finally {
    submit.disabled = false;
  }
}

/* ---------------- Claude bridge ---------------- */

let claudeTasks = [];

async function loadClaudePage() {
  await loadClaudeStatus();
  await loadClaudeTasks();
}

async function loadClaudeStatus() {
  const root = $("#claudeStatus");
  if (!root) return;
  try {
    const data = await api("/api/admin/claude/status");
    const worker = data.worker_alive
      ? `<span class="badge ok">worker 在线 · ${Math.round(data.age_seconds || 0)} 秒前心跳</span>`
      : `<span class="badge warn">worker 未运行</span>`;
    root.innerHTML = `
      <div class="row wrap" style="gap:10px">
        ${worker}
        <span class="sync-meta">只读任务由本地 Claude Code worker 处理；动作任务需要在这里批准。</span>
      </div>
      ${data.worker_alive ? "" : `<p class="hint" style="margin-top:8px">启动命令：<code>python scripts\\claude_bridge_worker.py --provider deepseek</code>（使用 DeepSeek Anthropic 兼容接口，不需要 Claude 登录）</p>`}`;
  } catch (error) {
    root.innerHTML = `<p class="error">${esc(error.message)}</p>`;
  }
}

async function loadClaudeTasks() {
  const root = $("#claudeContent");
  if (!root) return;
  root.innerHTML = `<div class="card"><p class="sync-meta">加载中…</p></div>`;
  try {
    const data = await api("/api/admin/claude/tasks?limit=100");
    claudeTasks = data.items || [];
    renderClaudeTasks();
  } catch (error) {
    root.innerHTML = `<div class="card"><p class="error">${esc(error.message)}</p></div>`;
  }
}

function renderClaudeTasks() {
  const root = $("#claudeContent");
  if (!claudeTasks.length) {
    root.innerHTML = `<div class="card"><p class="sync-meta">还没有任务。doki 在需要查资料或学习新主题时，会通过工具把任务放进来。</p></div>`;
    return;
  }
  const rows = claudeTasks.map((task) => {
    const user = task.display_name || task.platform_id || `用户 ${task.user_id}`;
    const statusClass = task.status === "failed" ? "danger" : task.status === "done" ? "ok" : task.status === "waiting_approval" ? "warn" : "";
    const actions = [];
    if (task.status === "waiting_approval") actions.push(`<button class="btn small primary" data-claude-approve="${task.id}" type="button">批准</button>`);
    if (["pending", "waiting_approval", "running"].includes(task.status)) actions.push(`<button class="btn small danger" data-claude-cancel="${task.id}" type="button">取消</button>`);
    return `
      <div class="memory-item">
        <div class="memory-item-head">
          <div>
            <div class="row wrap" style="gap:8px">
              <strong>${esc(task.title || `任务 ${task.id}`)}</strong>
              <span class="badge ${statusClass}">${esc(task.status_label || task.status)}</span>
              <span class="badge">${esc(task.kind)}</span>
              <span class="badge">${esc(user)}</span>
              <span class="badge">#${task.id}</span>
            </div>
            <p class="sync-meta" style="margin-top:5px">${esc(formatTs(task.created_at))}</p>
          </div>
          <div class="memory-actions">${actions.join("")}</div>
        </div>
        <p class="memory-text"><b>目标：</b>${esc(task.goal || "")}</p>
        ${task.result_summary ? `<p class="memory-text" style="margin-top:8px"><b>结果：</b>${esc(task.result_summary)}</p>` : ""}
        ${task.error ? `<p class="error" style="margin-top:8px">${esc(task.error)}</p>` : ""}
      </div>`;
  }).join("");
  root.innerHTML = `<div class="card"><div class="memory-list">${rows}</div></div>`;
  $$("[data-claude-approve]", root).forEach((button) => {
    button.addEventListener("click", async () => {
      if (!confirm("批准这个动作任务？批准后本地 Claude Code worker 会处理它。")) return;
      try {
        await api(`/api/admin/claude/tasks/${button.dataset.claudeApprove}/approve`, { method: "POST", body: {} });
        toast("已批准");
        await loadClaudeTasks();
      } catch (error) { toast(error.message, true); }
    });
  });
  $$("[data-claude-cancel]", root).forEach((button) => {
    button.addEventListener("click", async () => {
      try {
        await api(`/api/admin/claude/tasks/${button.dataset.claudeCancel}/cancel`, { method: "POST", body: {} });
        toast("已取消");
        await loadClaudeTasks();
      } catch (error) { toast(error.message, true); }
    });
  });
}

$("#claudeRefresh").addEventListener("click", loadClaudePage);

/* ---------------- boot ---------------- */

$("#overviewRefresh").addEventListener("click", loadOverview);
$("#usersRefresh").addEventListener("click", loadUsersPage);
$("#addUserBtn").addEventListener("click", openAddUserModal);
$("#voiceGoUsers").addEventListener("click", () => { location.hash = "#/users"; });
$("#voiceNew").addEventListener("click", openVoiceCreateModal);
navigate();
updateHealthBadge();
setInterval(updateHealthBadge, 30000);
chat.init();
