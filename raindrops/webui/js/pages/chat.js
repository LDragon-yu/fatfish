import { api } from "../api.js";
import { store } from "../store.js";
import { $, esc, meterHtml, openModal, toast } from "../ui.js";
import { openStatusOverrideModal } from "./life.js";

let ws = null;
let reconnectTimer = null;
let connectedUserId = null;
let initialized = false;

function setWsStatus(ok) {
  const el = $("#chatStatus");
  if (!el) return;
  el.className = `status-dot ${ok ? "ok" : "bad"}`;
  el.innerHTML = `<i></i>${ok ? "已连接" : "已断开"}`;
}

function addMessage(role, text, channel, ts, audioUrl) {
  const box = $("#chatMessages");
  if (!box) return;
  const wrap = document.createElement("div");
  wrap.className = `msg ${role}${channel === "voice" ? " voice" : ""}`;
  const meta = document.createElement("span");
  meta.className = "meta";
  const who = role === "user" ? "你" : store.botNameFor(connectedUserId);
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
  box.appendChild(wrap);
  box.scrollTop = box.scrollHeight;
}

function addNotice(text, isError = false, kind = "") {
  const box = $("#chatMessages");
  if (!box) return;
  const node = document.createElement("div");
  node.className = `notice${isError ? " error" : ""}${kind === "announcement" ? " announcement" : ""}`;
  node.textContent = text;
  box.appendChild(node);
  box.scrollTop = box.scrollHeight;
}

export async function refreshChatInspector() {
  const body = $("#chatInspectorBody");
  const userId = store.activeUserId;
  if (!body) return;
  if (!userId) {
    body.innerHTML = `<p class="hint">请先在左侧选择或添加一个启用中的用户。</p>`;
    return;
  }
  try {
    const data = await api(`/api/state?user_id=${userId}`);
    const life = data.life || {};
    const st = life.status || {};
    const att = life.attention || {};
    const sched = life.schedule || {};
    const cmood = data.character_mood || {};
    const specials = (cmood.specials || [])
      .map((s) => `<span class="badge accent">${esc(s.id)}</span>`)
      .join("");
    const sleepCls =
      st.sleep_state === "sleeping"
        ? "sleep"
        : st.sleep_state === "awake"
          ? "ok"
          : "warn";
    const logs = (life.logs || []).slice(0, 4);
    const upcoming = (life.items || [])
      .filter((it) => it.status === "planned" || it.status === "active")
      .slice(0, 3);
    const topics = (data.topics || []).slice(0, 3);

    body.innerHTML = `
      <div class="inspector-card">
        <div class="row between" style="margin-bottom:4px">
          <span class="badge ${sleepCls}">${esc(st.sleep_state_label || "清醒")}</span>
          <span class="badge">${esc(att.interruptibility_label || "")}</span>
        </div>
        <div class="inspector-now-title">${esc(st.activity || "暂无状态")}</div>
        ${st.place_name ? `<div class="timeline-place">📍 ${esc(st.place_name)}</div>` : ""}
        ${st.detail ? `<p class="hint" style="margin-top:4px">${esc(st.detail)}</p>` : ""}
        <div class="row wrap" style="margin-top:8px;gap:6px">
          <button class="btn tiny primary" id="inspQuickStatus" type="button">切换状态</button>
          <a class="btn tiny" href="#/life">完整日程 →</a>
        </div>
      </div>

      <div class="inspector-card stack-sm">
        <h4>注意力与情绪（${esc(att.attention_label || "—")}）</h4>
        ${meterHtml("手头专注度", att.focus, 100, "info")}
        ${meterHtml("社交精力", att.social_bandwidth, 100, "ok")}
        ${meterHtml("可打断度", att.interruptibility_score, 100, att.interruptibility === "asleep" ? "sleep" : "")}
        <div class="row wrap" style="gap:5px;margin-top:2px">
          <span class="badge accent">心情：${esc(cmood.tier_label || "平静")}</span>
          <span class="badge">好感 ${Math.round(Number(data.overall || 0))}（${esc(data.level || "")}）</span>
          ${specials}
        </div>
        ${(att.factors || []).length ? `<p class="hint">因素：${esc(att.factors.join(" · "))}</p>` : ""}
      </div>

      <div class="inspector-card">
        <h4>今日客观足迹（最近）</h4>
        ${
          logs.length
            ? `<div class="mini-log-list">${logs
                .map(
                  (lg) => `<div class="mini-log-item"><span class="mini-log-time">${esc(lg.time_str)}</span><span>${esc(lg.summary)}</span></div>`
                )
                .join("")}</div>`
            : `<p class="hint">今天还没有已完成的记录</p>`
        }
      </div>

      <div class="inspector-card">
        <h4>接下来计划（醒 ${esc(sched.wake_time || "—")} / 睡 ${esc(sched.planned_bedtime || "—")}）</h4>
        ${
          upcoming.length
            ? `<div class="mini-log-list">${upcoming
                .map(
                  (it) => `<div class="mini-log-item"><span class="mini-log-time">${esc(it.start_time)}</span><span>${esc(it.title)}${it.place_name ? ` · ${esc(it.place_name)}` : ""}</span></div>`
                )
                .join("")}</div>`
            : `<p class="hint">今天后续暂无计划</p>`
        }
      </div>

      ${
        topics.length
          ? `<div class="inspector-card"><h4>未完成话题</h4><div class="row wrap" style="gap:5px">${topics
              .map((t) => `<span class="badge">${esc(t.name)}</span>`)
              .join("")}</div></div>`
          : ""
      }
    `;
    $("#inspQuickStatus")?.addEventListener("click", () => {
      openStatusOverrideModal(userId, st, () => {
        refreshChatInspector();
        store.refreshLiveBanner();
      });
    });
  } catch (err) {
    body.innerHTML = `<p class="error">${esc(err.message)}</p>`;
  }
}

export function connectChat(force = false) {
  const userId = store.activeUserId;
  const heading = $("#chatHeading");
  if (heading) {
    const bot = store.botNameFor(userId);
    const u = store.activeUser;
    const uname = u ? u.display_name || `QQ ${u.platform_id}` : "";
    heading.textContent = u ? `与 ${bot} 私聊（${uname}）` : "私聊工作台";
  }
  if (!userId) {
    if ($("#chatMessages")) $("#chatMessages").innerHTML = "";
    setWsStatus(false);
    return;
  }
  if (!force && ws && connectedUserId === userId && ws.readyState === WebSocket.OPEN) {
    return;
  }
  connectedUserId = userId;
  clearTimeout(reconnectTimer);
  if (ws) {
    try {
      ws.close();
    } catch {
      /* ignore */
    }
    ws = null;
  }
  const box = $("#chatMessages");
  if (box) box.innerHTML = "";
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws?user_id=${userId}`);
  const mySocket = ws;
  ws.addEventListener("open", () => {
    if (ws !== mySocket) return;
    setWsStatus(true);
    refreshChatInspector();
  });
  ws.addEventListener("close", () => {
    if (ws !== mySocket) return;
    setWsStatus(false);
    clearTimeout(reconnectTimer);
    reconnectTimer = setTimeout(() => connectChat(true), 3000);
  });
  ws.addEventListener("message", (event) => {
    if (ws !== mySocket) return;
    let data;
    try {
      data = JSON.parse(event.data);
    } catch {
      return;
    }
    if (data.type === "history") {
      if (box) box.innerHTML = "";
      (data.messages || []).forEach((row) =>
        addMessage(row.role, row.text, row.channel, row.ts, row.audio_url)
      );
    } else if (data.type === "assistant") {
      const msg = data.message || {};
      addMessage(
        "assistant",
        msg.text || "",
        msg.kind === "voice" ? "voice" : "text",
        Date.now() / 1000,
        msg.audio_url
      );
      refreshChatInspector();
      store.refreshLiveBanner();
    } else if (data.type === "notice") {
      addNotice(data.message || "", false, data.kind || "");
    } else if (data.type === "error") {
      addNotice(data.message || "出错了", true);
    }
  });
}

function sendMessage() {
  const input = $("#chatInput");
  if (!input) return;
  const text = input.value.trim();
  if (!text || !ws || ws.readyState !== WebSocket.OPEN) return;
  addMessage("user", text, "text", Date.now() / 1000, null);
  ws.send(
    JSON.stringify({
      type: "message",
      text,
      id: crypto.randomUUID?.() || String(Date.now()),
    })
  );
  input.value = "";
}

export function initChatPage() {
  if (initialized) return;
  initialized = true;
  $("#chatForm")?.addEventListener("submit", (event) => {
    event.preventDefault();
    sendMessage();
  });
  $("#chatInput")?.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      sendMessage();
    }
  });
  $("#chatToggleInspector")?.addEventListener("click", () => {
    const wsBox = $("#chatWorkspace");
    const btn = $("#chatToggleInspector");
    const collapsed = wsBox.classList.toggle("inspector-collapsed");
    btn.textContent = collapsed ? "展开侧栏" : "收起侧栏";
  });
  $("#inspectorRefresh")?.addEventListener("click", () => {
    refreshChatInspector();
    store.refreshLiveBanner();
  });
  $("#chatRawStateBtn")?.addEventListener("click", async () => {
    try {
      const q = store.activeUserId ? `?user_id=${store.activeUserId}` : "";
      const data = await api(`/api/state${q}`);
      openModal(`<h2 style="margin-top:0">当前完整状态（JSON）</h2><pre>${esc(JSON.stringify(data, null, 2))}</pre>`);
    } catch (err) {
      toast(err.message, true);
    }
  });
}

export async function loadChatPage() {
  initChatPage();
  connectChat();
  await refreshChatInspector();
}
