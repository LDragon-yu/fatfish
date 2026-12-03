import { api } from "../api.js";
import { store } from "../store.js";
import { $, $$, esc, fmtBytes, toast } from "../ui.js";

let currentTab = "status";
let settingsGroupIdx = 0;
let bound = false;

function fieldInputHtml(f) {
  const attrs = `data-s-key="${esc(f.key)}" data-s-type="${esc(f.type)}"`;
  if (f.type === "secret") {
    return `<input type="password" autocomplete="new-password" ${attrs} placeholder="${f.has_value ? `已设置：${esc(f.value)}（留空不修改）` : "未设置"}">`;
  }
  if (f.type === "bool") {
    return `<label class="switch"><input type="checkbox" ${attrs} ${f.value ? "checked" : ""} data-s-orig="${f.value ? "1" : "0"}"><span>${esc(f.label)}</span></label>`;
  }
  if (f.type === "select") {
    return `<select ${attrs} data-s-orig="${esc(f.value)}">${(f.options || []).map((o) => `<option value="${esc(o)}" ${String(f.value) === String(o) ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`;
  }
  if (f.type === "int" || f.type === "float") {
    const step = f.step ?? (f.type === "int" ? 1 : 0.05);
    return `<input type="number" ${attrs} value="${esc(f.value)}" data-s-orig="${esc(f.value)}" min="${f.min ?? ""}" max="${f.max ?? ""}" step="${step}">`;
  }
  return `<input type="text" ${attrs} value="${esc(f.value)}" data-s-orig="${esc(f.value)}">`;
}

async function renderStatus() {
  const root = $("#systemContent");
  const data = await api("/api/admin/overview");
  const sv = data.services || {};
  const ob = sv.onebot || {};
  const voice = sv.tts_voice;
  const usage = data.usage || {};
  const uv = (k) => Number(usage?.[k]?.total_tokens || 0).toLocaleString();

  root.innerHTML = `
    <div class="stats-grid">
      <div class="stat-card">
        <h3>Token 用量（全局）</h3>
        <div class="stat-line"><span>今天</span><span>${uv("today")}</span></div>
        <div class="stat-line"><span>近 7 天</span><span>${uv("7d")}</span></div>
        <div class="stat-line"><span>近 30 天</span><span>${uv("30d")}</span></div>
        <div class="stat-line"><span>全部</span><span>${uv("all")}</span></div>
      </div>
      <div class="stat-card">
        <h3>模型与语音服务</h3>
        <div class="stat-line"><span>聊天模型</span><span>${esc(data.settings.model)}${data.settings.mock ? " (mock)" : ""}</span></div>
        <div class="stat-line"><span>视觉模型</span><span>${esc(data.settings.vision_model)}</span></div>
        <div class="stat-line"><span>TTS</span><span>${sv.tts ? "可用" : "未配置"}</span></div>
        <div class="stat-line"><span>当前音色</span><span>${voice ? esc(voice.name) : "无"}</span></div>
        <div class="stat-line"><span>ASR</span><span>${sv.asr ? "可用" : "未配置"}</span></div>
      </div>
      <div class="stat-card">
        <h3>QQ / OneBot</h3>
        <div class="stat-line"><span>连接状态</span><span>${ob.connected ? "已连接" : "未连接"}</span></div>
        <div class="stat-line"><span>登录小号</span><span>${esc(ob.self_id || "—")}</span></div>
        <div class="stat-line"><span>主人 QQ</span><span>${esc(ob.owner_qq || "—")}</span></div>
        <div class="stat-line"><span>活跃用户 / 待批</span><span>${data.users?.active ?? "—"} / ${data.users?.pending ?? "—"}</span></div>
      </div>
      <div class="stat-card">
        <h3>存储与调度</h3>
        <div class="stat-line"><span>总消息 / 今日</span><span>${data.db.messages} / ${data.db.today}</span></div>
        <div class="stat-line"><span>数据库</span><span>${fmtBytes(data.db.bytes)}</span></div>
        <div class="stat-line"><span>媒体缓存</span><span>${fmtBytes(data.media.bytes)}</span></div>
        <div class="stat-line"><span>主动调度 / 待触发</span><span>${data.scheduler.proactive ? "开" : "关"} / ${data.scheduler.pending_thoughts}</span></div>
        <div class="stat-line"><span>最近错误</span><span>${esc(data.last_error || "无")}</span></div>
      </div>
    </div>`;
}

async function renderUsage() {
  const root = $("#systemContent");
  const data = await api("/api/admin/usage");
  const w = data.windows || {};
  const labels = { today: "今天", "7d": "近 7 天", "30d": "近 30 天", all: "全部" };
  const rows = (data.by_user || []).slice(0, 20);
  root.innerHTML = `
    <section class="card">
      <h2>全局 Token 统计</h2>
      <p class="hint">按真实模型调用统计，不估算费用</p>
      <div class="usage-grid">
        ${Object.entries(labels)
          .map(([k, l]) => {
            const x = w[k] || {};
            return `<div class="usage-card"><h3>${l}</h3><strong>${Number(x.total_tokens || 0).toLocaleString()}</strong><p class="hint">输入 ${Number(x.prompt_tokens || 0).toLocaleString()} · 输出 ${Number(x.completion_tokens || 0).toLocaleString()} · ${x.calls || 0} 次</p></div>`;
          })
          .join("")}
      </div>
    </section>
    <section class="card">
      <h2>近 30 天按用户分布</h2>
      <div class="memory-list" style="margin-top:10px">
        ${
          rows.length
            ? rows
                .map(
                  (r) => `<div class="memory-item row between wrap">
                    <span class="badge accent">${esc(r.display_name || "QQ " + r.platform_id || r.user_id)}</span>
                    <div class="row wrap" style="gap:6px">
                      <span class="badge">输入 ${Number(r.prompt_tokens || 0).toLocaleString()}</span>
                      <span class="badge">输出 ${Number(r.completion_tokens || 0).toLocaleString()}</span>
                      <span class="badge ok">合计 ${Number(r.total_tokens || 0).toLocaleString()}</span>
                    </div>
                  </div>`
                )
                .join("")
            : `<p class="hint">近 30 天暂无调用记录</p>`
        }
      </div>
    </section>`;
}

async function renderSettings() {
  const root = $("#systemContent");
  const data = await api("/api/admin/settings");
  const groups = data.groups || [];
  settingsGroupIdx = Math.min(Math.max(0, settingsGroupIdx), Math.max(0, groups.length - 1));

  root.innerHTML = `
    <section class="card">
      <div class="row between wrap">
        <div>
          <h2>全局默认配置</h2>
          <p class="hint">保存写入 private/settings.json 并立即热生效；单用户覆盖请在「用户与权限」里配置</p>
        </div>
        <button class="btn primary" id="sysSaveBtn" type="button">保存配置</button>
      </div>
      <div class="subtabs" id="sysGroupTabs" style="margin-top:14px">
        ${groups.map((g, i) => `<button type="button" data-sg="${i}" class="${i === settingsGroupIdx ? "active" : ""}">${esc(g.name)}</button>`).join("")}
      </div>
      ${groups
        .map(
          (g, i) => `
          <div class="settings-grid ${i === settingsGroupIdx ? "" : "hidden"}" data-sg-panel="${i}">
            ${(g.fields || [])
              .map(
                (f) => `<div class="field${f.from_overlay ? " is-overlay" : ""}">${f.type === "bool" ? "" : `<span>${esc(f.label)}${f.restart ? "（重启生效）" : ""}</span>`}${fieldInputHtml(f)}${f.help ? `<div class="field-help">${esc(f.help)}</div>` : ""}</div>`
              )
              .join("")}
          </div>`
        )
        .join("")}
    </section>`;

  $$("#sysGroupTabs button[data-sg]", root).forEach((b) =>
    b.addEventListener("click", () => {
      settingsGroupIdx = Number(b.dataset.sg) || 0;
      $$("#sysGroupTabs button[data-sg]", root).forEach((x) => x.classList.toggle("active", x === b));
      $$("[data-sg-panel]", root).forEach((p) => p.classList.toggle("hidden", Number(p.dataset.sgPanel) !== settingsGroupIdx));
    })
  );

  $("#sysSaveBtn").addEventListener("click", async () => {
    const values = {};
    $$("[data-s-key]", root).forEach((el) => {
      const k = el.dataset.sKey;
      const t = el.dataset.sType;
      if (t === "secret") {
        if (el.value.trim()) values[k] = el.value.trim();
      } else if (t === "bool") {
        const cur = el.checked ? "1" : "0";
        if (cur !== el.dataset.sOrig) values[k] = cur;
      } else if (el.value !== el.dataset.sOrig) {
        values[k] = el.value;
      }
    });
    if (!Object.keys(values).length) return toast("没有修改");
    try {
      await api("/api/admin/settings", { method: "PUT", body: { values } });
      toast("全局配置已保存并生效");
      await store.refreshHealth();
      await renderSettings();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

async function renderLogs() {
  const root = $("#systemContent");
  const data = await api("/api/admin/logs?lines=200");
  root.innerHTML = `
    <section class="card">
      <div class="row between" style="margin-bottom:10px">
        <h2>最近 200 行日志</h2>
        <button class="btn small" id="sysLogReload" type="button">刷新日志</button>
      </div>
      <div class="log-box">${esc(data.text || "（暂无日志）")}</div>
    </section>`;
  $("#sysLogReload").addEventListener("click", () => renderLogs().catch((e) => toast(e.message, true)));
}

async function renderCurrent() {
  const root = $("#systemContent");
  root.innerHTML = `<div class="card"><p class="hint">加载中…</p></div>`;
  try {
    if (currentTab === "status") await renderStatus();
    else if (currentTab === "usage") await renderUsage();
    else if (currentTab === "settings") await renderSettings();
    else await renderLogs();
  } catch (err) {
    root.innerHTML = `<div class="card"><p class="error">${esc(err.message)}</p></div>`;
  }
}

export async function loadSystemPage() {
  if (!bound) {
    bound = true;
    $$("#systemTabs button[data-systab]").forEach((btn) =>
      btn.addEventListener("click", () => {
        currentTab = btn.dataset.systab;
        $$("#systemTabs button[data-systab]").forEach((b) =>
          b.classList.toggle("active", b === btn)
        );
        renderCurrent();
      })
    );
    $("#systemRefresh")?.addEventListener("click", () => renderCurrent());
  }
  await renderCurrent();
}
