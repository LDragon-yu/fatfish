import { api } from "../api.js";
import { store } from "../store.js";
import { $, $$, closeModal, esc, formatTs, openModal, toast } from "../ui.js";

const STATUS_META = {
  active: ["已启用", "ok"],
  pending: ["待批准", "warn"],
  blocked: ["已禁用", "danger"],
};

const SCOPE_LABELS = {
  active: "所有已启用用户",
  all_non_blocked: "所有未禁用用户（含待批准）",
  selected: "指定用户",
};

const SOURCE_LABELS = {
  webui: "WebUI 管理台",
  qq_command: "Owner QQ 指令",
};

let pageTab = "users"; // users | announcements
let selectedUserId = null;
let subTab = "base"; // base | plugins | model | knowledge | usage
let expandedAnnId = null;
let bound = false;

function openAddUserModal() {
  openModal(`
    <h2 style="margin-top:0">添加私聊白名单用户</h2>
    <p class="sync-meta">未知 QQ 发来私聊会自动记为 pending（不回复）；这里可以直接添加并启用。</p>
    <form id="uAddForm" style="margin-top:10px">
      <div class="create-grid">
        <label class="field"><span>QQ 号</span><input name="platform_id" inputmode="numeric" required placeholder="纯数字"></label>
        <label class="field"><span>备注名</span><input name="display_name" placeholder="可选"></label>
      </div>
      <div class="row" style="margin-top:14px"><button class="btn primary" type="submit">添加并启用</button></div>
    </form>`);
  $("#uAddForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const pid = String(f.get("platform_id") || "").trim();
    if (!/^\d+$/.test(pid)) return toast("QQ 号必须是纯数字", true);
    try {
      await api("/api/admin/users", {
        method: "POST",
        body: { platform_id: pid, display_name: String(f.get("display_name") || ""), status: "active" },
      });
      toast("用户已添加");
      closeModal();
      await store.loadUsers();
      await loadUsersPage();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function openDeleteUserModal(user) {
  openModal(`
    <h2 style="margin-top:0">删除用户及全部数据</h2>
    <p class="sync-meta">删除前会自动归档到 private/archive；将彻底清理该用户的消息、记忆、状态日程、足迹、知识笔记、配置与用量。</p>
    <label class="field" style="margin-top:10px"><span>输入 QQ 号确认：${esc(user.platform_id)}</span>
      <input id="uDelConfirm" inputmode="numeric" autocomplete="off">
    </label>
    <div class="row" style="margin-top:14px">
      <button class="btn danger" id="uDelBtn" type="button">确认删除</button>
    </div>`);
  $("#uDelBtn").addEventListener("click", async () => {
    const confirm = $("#uDelConfirm").value.trim();
    if (confirm !== String(user.platform_id)) return toast("QQ 号不匹配", true);
    try {
      await api(`/api/admin/users/${user.id}`, { method: "DELETE", body: { confirm } });
      toast("用户及数据已删除");
      closeModal();
      if (selectedUserId === user.id) selectedUserId = null;
      await store.loadUsers();
      await loadUsersPage();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function settingFieldHtml(field, prefix) {
  const key = esc(field.key);
  const label = esc(field.label || field.key);
  const badge = field.overridden || field.from_overlay ? `<span class="badge accent">已覆盖</span>` : "";
  let input = "";
  if (field.type === "bool") {
    input = `<label class="switch"><input type="checkbox" data-${prefix}-key="${key}" data-${prefix}-type="bool" data-${prefix}-orig="${field.value ? "1" : "0"}" ${field.value ? "checked" : ""}><span>${label}</span></label>`;
  } else if (field.type === "secret") {
    input = `<input type="password" autocomplete="new-password" data-${prefix}-key="${key}" data-${prefix}-type="secret" placeholder="${field.has_value ? "已设置（留空继承/不改）" : "留空继承全局"}">`;
  } else if (field.type === "select") {
    input = `<select data-${prefix}-key="${key}" data-${prefix}-type="select" data-${prefix}-orig="${esc(field.value)}">${(field.options || []).map((o) => `<option value="${esc(o)}" ${String(field.value) === String(o) ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`;
  } else if (field.type === "int" || field.type === "float") {
    const step = field.step ?? (field.type === "int" ? 1 : 0.05);
    input = `<input type="number" data-${prefix}-key="${key}" data-${prefix}-type="${field.type}" value="${esc(field.value)}" data-${prefix}-orig="${esc(field.value)}" min="${field.min ?? ""}" max="${field.max ?? ""}" step="${step}">`;
  } else {
    input = `<input type="text" data-${prefix}-key="${key}" data-${prefix}-type="text" value="${esc(field.value)}" data-${prefix}-orig="${esc(field.value)}">`;
  }
  return `<div class="field">${field.type === "bool" ? "" : `<span>${label} ${badge}</span>`}${input}${field.help ? `<div class="field-help">${esc(field.help)}</div>` : ""}</div>`;
}

async function openUserPluginModal(userId, plugin) {
  try {
    const data = await api(`/api/admin/users/${userId}/plugin-settings/${encodeURIComponent(plugin.id)}`);
    const fields = (data.settings || []).filter((f) => !(plugin.id === "study" && f.key === "scope"));
    openModal(`
      <h2 style="margin-top:0">${esc(plugin.name)} · 用户级覆盖数值</h2>
      <p class="sync-meta">仅对该用户生效；留空文本/密钥继承全局。</p>
      <div class="settings-grid" style="margin-top:12px">${fields.map((f) => settingFieldHtml(f, "ps")).join("") || '<p class="hint">无可配置项</p>'}</div>
      <div class="row wrap" style="margin-top:16px">
        <button class="btn primary" id="upsSave" type="button">保存</button>
        <button class="btn ghost" id="upsReset" type="button">恢复跟随全局</button>
      </div>`);
    $("#upsSave").addEventListener("click", async () => {
      const values = {};
      $$("[data-ps-key]", $("#modalBody")).forEach((el) => {
        const k = el.dataset.psKey;
        const t = el.dataset.psType;
        if (t === "secret") {
          if (el.value.trim()) values[k] = el.value.trim();
        } else if (t === "bool") {
          if ((el.checked ? "1" : "0") !== el.dataset.psOrig) values[k] = el.checked;
        } else if (el.value !== el.dataset.psOrig) {
          values[k] = el.value;
        }
      });
      try {
        await api(`/api/admin/users/${userId}/plugin-settings/${encodeURIComponent(plugin.id)}`, {
          method: "PUT",
          body: { values },
        });
        toast("已保存");
        closeModal();
      } catch (err) {
        toast(err.message, true);
      }
    });
    $("#upsReset").addEventListener("click", async () => {
      try {
        await api(`/api/admin/users/${userId}/plugin-settings/${encodeURIComponent(plugin.id)}`, { method: "DELETE" });
        toast("已恢复跟随全局");
        closeModal();
      } catch (err) {
        toast(err.message, true);
      }
    });
  } catch (err) {
    toast(err.message, true);
  }
}

async function openKnowledgePresetModal(userId) {
  try {
    const data = await api("/api/admin/knowledge/library?limit=300");
    const items = data.items || [];
    openModal(`
      <h2 style="margin-top:0">从全局知识库预设</h2>
      <div class="stack-sm" style="max-height:52vh;overflow:auto;margin-top:10px">
        ${
          items.length
            ? items
                .map(
                  (e) => `<label class="list-item row" style="align-items:flex-start;cursor:pointer">
                    <input type="checkbox" data-kp-id="${e.id}" style="width:auto;margin-top:4px">
                    <div><strong>${esc(e.title)}</strong><div class="hint">${esc(e.summary)}</div></div>
                  </label>`
                )
                .join("")
            : `<p class="hint">全局知识库为空</p>`
        }
      </div>
      <div class="row" style="margin-top:14px"><button class="btn primary" id="kpConfirm" type="button">复制到该用户</button></div>`);
    $("#kpConfirm").addEventListener("click", async () => {
      const ids = $$("[data-kp-id]", $("#modalBody"))
        .filter((i) => i.checked)
        .map((i) => Number(i.dataset.kpId));
      if (!ids.length) return toast("请先勾选条目", true);
      try {
        const res = await api(`/api/admin/users/${userId}/knowledge/preset`, {
          method: "POST",
          body: { ids },
        });
        toast(`已复制 ${res.added || 0} 条`);
        closeModal();
      } catch (err) {
        toast(err.message, true);
      }
    });
  } catch (err) {
    toast(err.message, true);
  }
}

async function renderUserPanel(userId, container) {
  container.innerHTML = `<div class="card"><p class="hint">加载用户配置…</p></div>`;
  try {
    const data = await api(`/api/admin/users/${userId}/config`);
    const user = data.user || {};
    const roleOptions = [
      `<option value="0">不分配（默认人设）</option>`,
      ...(data.roles || []).map(
        (r) => `<option value="${r.id}" ${r.id === user.persona_role_id ? "selected" : ""}>${esc(r.name)} · ${esc(r.bot_name || r.name)}</option>`
      ),
    ].join("");
    const voiceOptions = [
      `<option value="0" ${user.voice_profile_id ? "" : "selected"}>使用默认音色${data.effective_voice_name && !user.voice_profile_id ? `（${esc(data.effective_voice_name)}）` : ""}</option>`,
      ...(data.voices || []).map(
        (v) => `<option value="${v.id}" ${v.id === user.voice_profile_id ? "selected" : ""}>${esc(v.name)} · ${esc(v.provider)}/${esc(v.mode)}</option>`
      ),
    ].join("");

    const pluginRows = (data.plugins || [])
      .map((p) => {
        const disabled = !p.global_enabled || !p.available ? "disabled" : "";
        return `
          <div class="plugin-row">
            <div class="plugin-main">
              <div class="plugin-title">
                <h3>${esc(p.name)}</h3>
                <span class="badge ${p.effective ? "ok" : "warn"}">${p.effective ? "生效" : "未生效"}</span>
                <span class="badge">${p.override === null || p.override === undefined ? "跟随全局" : p.override ? "单独启用" : "单独停用"}</span>
              </div>
              <p class="plugin-desc">${esc(p.description || "")}</p>
            </div>
            <div class="plugin-side">
              <label class="switch"><input type="checkbox" data-up-toggle="${esc(p.id)}" ${p.effective ? "checked" : ""} ${disabled}><span>启用</span></label>
              <button class="btn tiny" data-up-val="${esc(p.id)}" type="button">数值</button>
              ${p.override === null || p.override === undefined ? "" : `<button class="btn tiny" data-up-inh="${esc(p.id)}" type="button">跟随全局</button>`}
            </div>
          </div>`;
      })
      .join("");

    container.innerHTML = `
      <section class="card">
        <div class="row between wrap" style="margin-bottom:12px">
          <div>
            <h2>${esc(user.display_name || "QQ " + user.platform_id)}</h2>
            <p class="sync-meta">QQ ${esc(user.platform_id)} · 显示角色名 ${esc(data.effective_bot_name || "—")}</p>
          </div>
          <div class="row wrap" style="gap:6px">
            <button class="btn small" id="uGoLife" type="button">查看今日日程 →</button>
            <button class="btn small" id="uGoMind" type="button">查看人格与记忆 →</button>
            ${user.status !== "active" ? `<button class="btn small primary" data-u-st="active" type="button">批准启用</button>` : ""}
            ${user.role !== "owner" && user.status !== "blocked" ? `<button class="btn small danger" data-u-st="blocked" type="button">禁用</button>` : ""}
            ${user.role !== "owner" ? `<button class="btn small danger" id="uDelOpen" type="button">删除用户</button>` : ""}
            <button class="btn small ghost" id="uPanelClose" type="button">收起</button>
          </div>
        </div>

        <div class="subtabs" id="uSubTabs">
          <button type="button" data-ust="base" class="${subTab === "base" ? "active" : ""}">角色与音色</button>
          <button type="button" data-ust="plugins" class="${subTab === "plugins" ? "active" : ""}">功能开关与数值</button>
          <button type="button" data-ust="model" class="${subTab === "model" ? "active" : ""}">模型 API 覆盖</button>
          <button type="button" data-ust="knowledge" class="${subTab === "knowledge" ? "active" : ""}">知识预设</button>
          <button type="button" data-ust="usage" class="${subTab === "usage" ? "active" : ""}">个人用量</button>
        </div>

        <div id="uSubBody" class="stack"></div>
      </section>`;

    $("#uGoLife").addEventListener("click", () => {
      store.setActiveUser(user.id);
      location.hash = "#/life";
    });
    $("#uGoMind").addEventListener("click", () => {
      store.setActiveUser(user.id);
      location.hash = "#/mind";
    });
    $("#uPanelClose").addEventListener("click", () => {
      selectedUserId = null;
      loadUsersPage();
    });
    $("#uDelOpen")?.addEventListener("click", () => openDeleteUserModal(user));
    $$("[data-u-st]", container).forEach((b) =>
      b.addEventListener("click", async () => {
        try {
          await api(`/api/admin/users/${user.id}/status`, {
            method: "POST",
            body: { status: b.dataset.uSt },
          });
          toast("用户状态已更新");
          await store.loadUsers();
          await loadUsersPage();
        } catch (err) {
          toast(err.message, true);
        }
      })
    );
    $$("#uSubTabs button[data-ust]", container).forEach((b) =>
      b.addEventListener("click", () => {
        subTab = b.dataset.ust;
        renderUserPanel(userId, container);
      })
    );

    const body = $("#uSubBody", container);
    if (subTab === "base") {
      body.innerHTML = `
        <div class="grid-2">
          <div class="list-item stack-sm">
            <h3>分配角色</h3>
            <select id="uRoleSel">${roleOptions}</select>
            <div class="row wrap"><button class="btn small primary" id="uSaveRole" type="button">保存角色</button><a class="btn small" href="#/roles">角色与生活档案</a></div>
          </div>
          <div class="list-item stack-sm">
            <h3>分配音色</h3>
            <select id="uVoiceSel">${voiceOptions}</select>
            <div class="row wrap"><button class="btn small primary" id="uSaveVoice" type="button">保存音色</button><a class="btn small" href="#/voices">音色库</a></div>
          </div>
        </div>`;
      $("#uSaveRole").addEventListener("click", async () => {
        try {
          await api(`/api/admin/users/${user.id}/config`, {
            method: "PUT",
            body: { persona_role_id: Number($("#uRoleSel").value || 0) },
          });
          toast("角色分配已保存");
          await store.loadUsers();
          await renderUserPanel(user.id, container);
        } catch (err) {
          toast(err.message, true);
        }
      });
      $("#uSaveVoice").addEventListener("click", async () => {
        try {
          await api(`/api/admin/users/${user.id}/config`, {
            method: "PUT",
            body: { voice_profile_id: Number($("#uVoiceSel").value || 0) },
          });
          toast("音色分配已保存");
          await renderUserPanel(user.id, container);
        } catch (err) {
          toast(err.message, true);
        }
      });
    } else if (subTab === "plugins") {
      body.innerHTML = `<div class="plugin-list">${pluginRows}</div>`;
      $$("[data-up-toggle]", body).forEach((el) =>
        el.addEventListener("change", async () => {
          try {
            await api(`/api/admin/users/${user.id}/features/${encodeURIComponent(el.dataset.upToggle)}`, {
              method: "PUT",
              body: { enabled: el.checked },
            });
            toast("功能开关已保存");
            await renderUserPanel(user.id, container);
          } catch (err) {
            toast(err.message, true);
          }
        })
      );
      $$("[data-up-inh]", body).forEach((el) =>
        el.addEventListener("click", async () => {
          try {
            await api(`/api/admin/users/${user.id}/features/${encodeURIComponent(el.dataset.upInh)}`, {
              method: "PUT",
              body: { enabled: "inherit" },
            });
            toast("已恢复跟随全局");
            await renderUserPanel(user.id, container);
          } catch (err) {
            toast(err.message, true);
          }
        })
      );
      $$("[data-up-val]", body).forEach((el) =>
        el.addEventListener("click", () => {
          const pl = (data.plugins || []).find((x) => x.id === el.dataset.upVal);
          if (pl) openUserPluginModal(user.id, pl);
        })
      );
    } else if (subTab === "model") {
      const sdata = await api(`/api/admin/users/${user.id}/settings`);
      body.innerHTML = `
        ${(sdata.groups || [])
          .map(
            (g) => `<h3 style="margin:6px 0">${esc(g.name)}</h3><div class="settings-grid">${(g.fields || []).map((f) => settingFieldHtml(f, "us")).join("")}</div>`
          )
          .join("")}
        <div class="row wrap" style="margin-top:10px">
          <button class="btn primary" id="uCoreSave" type="button">保存模型覆盖</button>
          <button class="btn danger ghost" id="uCoreReset" type="button">全部恢复全局默认</button>
        </div>`;
      $("#uCoreSave").addEventListener("click", async () => {
        const values = {};
        $$("[data-us-key]", body).forEach((el) => {
          const k = el.dataset.usKey;
          const t = el.dataset.usType;
          if (t === "secret") {
            if (el.value.trim()) values[k] = el.value.trim();
          } else if (t === "bool") {
            if ((el.checked ? "1" : "0") !== el.dataset.usOrig) values[k] = el.checked;
          } else if (el.value !== el.dataset.usOrig) {
            values[k] = el.value;
          }
        });
        if (!Object.keys(values).length) return toast("没有修改");
        try {
          await api(`/api/admin/users/${user.id}/settings`, { method: "PUT", body: { values } });
          toast("已保存");
          await renderUserPanel(user.id, container);
        } catch (err) {
          toast(err.message, true);
        }
      });
      $("#uCoreReset").addEventListener("click", async () => {
        if (!confirm("恢复全局模型默认值？")) return;
        try {
          await api(`/api/admin/users/${user.id}/settings`, { method: "DELETE" });
          toast("已恢复全局默认");
          await renderUserPanel(user.id, container);
        } catch (err) {
          toast(err.message, true);
        }
      });
    } else if (subTab === "knowledge") {
      body.innerHTML = `
        <div class="row between wrap">
          <p class="sync-meta">从共享全局知识库挑选条目预设到该用户。</p>
          <button class="btn small primary" id="uKpOpen" type="button">选择知识条目</button>
        </div>`;
      $("#uKpOpen").addEventListener("click", () => openKnowledgePresetModal(user.id));
    } else if (subTab === "usage") {
      const udata = await api(`/api/admin/users/${user.id}/usage`);
      const w = udata.windows || {};
      const labels = { today: "今天", "7d": "近 7 天", "30d": "近 30 天", all: "全部" };
      body.innerHTML = `
        <div class="usage-grid">
          ${Object.entries(labels)
            .map(([k, l]) => {
              const x = w[k] || {};
              return `<div class="usage-card"><h3>${l}</h3><strong>${Number(x.total_tokens || 0).toLocaleString()}</strong><p class="hint">输入 ${Number(x.prompt_tokens || 0).toLocaleString()} · 输出 ${Number(x.completion_tokens || 0).toLocaleString()}</p></div>`;
            })
            .join("")}
        </div>`;
    }
  } catch (err) {
    container.innerHTML = `<div class="card"><p class="error">${esc(err.message)}</p></div>`;
  }
}

function formatAnnouncementPreview(content, title, senderLabel, includePrefix) {
  const body = String(content || "").replace(/\r\n/g, "\n").trim();
  const cleanTitle = String(title || "").replace(/\s+/g, " ").trim().slice(0, 80);
  if (!body) return "（在上方输入公告正文后，此处实时预览 QQ 用户收到的消息）";
  if (!includePrefix) return cleanTitle ? `${cleanTitle}\n${body}` : body;
  const label = (String(senderLabel || "").replace(/\s+/g, " ").trim() || "Owner").slice(0, 24);
  const lastChar = label.slice(-1);
  const sep = /[A-Za-z0-9]/.test(lastChar) ? " " : "";
  const header = cleanTitle ? `【${label}${sep}公告｜${cleanTitle}】` : `【${label}${sep}公告】`;
  return `${header}\n${body}`;
}

function resolvePreviewTargets(allUsers, scope, includeOwner, selectedIds) {
  return (allUsers || []).filter((u) => {
    const pid = String(u.platform_id || "").trim();
    if (String(u.platform || "qq") !== "qq" || !/^\d+$/.test(pid)) return false;
    if (u.status === "blocked") return false;
    if (scope === "active") {
      if (u.status !== "active") return false;
      if (!includeOwner && u.role === "owner") return false;
      return true;
    }
    if (scope === "all_non_blocked") {
      if (u.status !== "active" && u.status !== "pending") return false;
      if (!includeOwner && u.role === "owner") return false;
      return true;
    }
    if (scope === "selected") {
      return selectedIds.has(Number(u.id));
    }
    return false;
  });
}

async function renderAnnouncementsTab(root) {
  root.innerHTML = `<div class="card"><p class="hint">加载公告面板…</p></div>`;
  try {
    const [usersData, annData] = await Promise.all([
      api("/api/admin/users"),
      api("/api/admin/announcements?limit=30"),
    ]);
    const allUsers = usersData.items || [];
    const items = annData.items || [];
    const connected = Boolean(annData.onebot_connected);
    const selectableUsers = allUsers.filter(
      (u) => String(u.platform || "qq") === "qq" && /^\d+$/.test(String(u.platform_id || "")) && u.status !== "blocked"
    );

    root.innerHTML = `
      <section class="card stack">
        <div class="row between wrap">
          <div>
            <h2>以 Owner 身份发送公告</h2>
            <p class="sync-meta">通过 QQ 私聊向所选用户直接发送 Owner 通知；不写入 AI 聊天上下文，不触发模型回复或污染长期记忆。</p>
          </div>
          <span class="badge ${connected ? "ok" : "danger"}">${connected ? "QQ / OneBot 已连接" : "QQ / OneBot 未连接"}</span>
        </div>

        <div class="settings-grid">
          <label class="field">
            <span>公告标题（可选）</span>
            <input id="annTitle" type="text" maxlength="80" placeholder="例如：系统维护通知">
          </label>
          <label class="field">
            <span>发送身份标识</span>
            <input id="annSender" type="text" maxlength="24" value="Owner" placeholder="Owner / 管理员">
          </label>
          <label class="field">
            <span>接收范围</span>
            <select id="annScope">
              <option value="active">所有已启用用户（默认）</option>
              <option value="all_non_blocked">所有未禁用用户（含待批准）</option>
              <option value="selected">手动勾选指定用户</option>
            </select>
          </label>
        </div>

        <div class="row wrap" style="gap:16px">
          <label class="switch">
            <input id="annPrefix" type="checkbox" checked>
            <span>附带 Owner 公告抬头前缀</span>
          </label>
          <label class="switch" id="annIncludeOwnerWrap">
            <input id="annIncludeOwner" type="checkbox" checked>
            <span>同时发给 Owner 自己（方便留底查看效果）</span>
          </label>
        </div>

        <div id="annPickerWrap" class="hidden stack-sm">
          <div class="row between wrap">
            <span class="hint">勾选接收公告的用户（已禁用用户不可选）：</span>
            <div class="row" style="gap:6px">
              <button class="btn tiny" id="annPickAll" type="button">全选</button>
              <button class="btn tiny ghost" id="annPickNone" type="button">清空</button>
            </div>
          </div>
          <div class="announcement-picker" id="annPicker">
            ${
              selectableUsers.length
                ? selectableUsers
                    .map(
                      (u) => `<label class="switch">
                        <input type="checkbox" data-ann-uid="${u.id}" ${u.status === "active" ? "checked" : ""}>
                        <span>${esc(u.display_name || "QQ " + u.platform_id)}${u.role === "owner" ? " (owner)" : ""}${u.status === "pending" ? " [待批准]" : ""}</span>
                      </label>`
                    )
                    .join("")
                : `<span class="hint">暂无可选 QQ 用户</span>`
            }
          </div>
        </div>

        <label class="field">
          <span>公告正文</span>
          <textarea id="annContent" rows="4" maxlength="2000" placeholder="输入要以 Owner 身份发送的公告内容，支持换行…"></textarea>
        </label>

        <div class="stack-sm">
          <span class="hint">用户 QQ 实际收到的消息预览：</span>
          <pre id="annPreview" class="announcement-preview"></pre>
        </div>

        <div class="row between wrap" style="gap:10px">
          <div id="annTargetSummary" class="row wrap" style="gap:6px"></div>
          <div class="row wrap" style="gap:8px">
            <button class="btn ghost" id="annClearBtn" type="button">清空</button>
            <button class="btn primary" id="annSendBtn" type="button">以 Owner 身份发送公告</button>
          </div>
        </div>

        <p class="hint">QQ 快捷指令：Owner 也可直接在 QQ 私聊发送「/公告 公告内容」向所有已启用用户广播（发送「/公告! 内容」可同时发给自己留底/测试）。</p>
      </section>

      <section class="card stack">
        <div class="row between wrap">
          <div>
            <h2>历史公告与发送回执</h2>
            <p class="sync-meta">记录每次以 Owner 身份发送的公告、送达统计及逐用户回执；失败记录支持一键补发。</p>
          </div>
          <span class="badge">${items.length} 条记录</span>
        </div>
        <div class="memory-list" id="annHistoryList">
          ${
            items.length
              ? items
                  .map((a) => {
                    const allOk = a.failed_count === 0 && a.total_targets > 0;
                    const badgeCls = allOk ? "ok" : a.sent_count > 0 ? "warn" : "danger";
                    const expanded = expandedAnnId === a.id;
                    const deliveries = a.deliveries || [];
                    return `
                      <div class="memory-item">
                        <div class="memory-item-head">
                          <div class="row wrap" style="gap:6px">
                            <span class="badge accent">#${a.id}</span>
                            <span class="badge ${badgeCls}">送达 ${a.sent_count}/${a.total_targets}</span>
                            <span class="badge">${esc(SOURCE_LABELS[a.source] || a.source)}</span>
                            <span class="badge">${esc(SCOPE_LABELS[a.target_scope] || a.target_scope)}</span>
                            <span class="badge">${esc(formatTs(a.created_at))}</span>
                          </div>
                          <div class="memory-actions">
                            <button class="btn tiny" data-ann-expand="${a.id}" type="button">${expanded ? "收起明细" : "发送明细"}</button>
                            ${a.failed_count > 0 ? `<button class="btn tiny primary" data-ann-retry="${a.id}" type="button">重试失败 (${a.failed_count})</button>` : ""}
                            <button class="btn tiny danger" data-ann-del="${a.id}" type="button">删除</button>
                          </div>
                        </div>
                        <div class="announcement-body">${esc(a.rendered_text)}</div>
                        ${
                          expanded
                            ? `<div class="announcement-deliveries">
                                ${deliveries
                                  .map((d) => {
                                    const ok = d.status === "sent";
                                    const label = d.display_name ? `${d.display_name} (${d.platform_id})` : `QQ ${d.platform_id}`;
                                    return `
                                      <div class="announcement-delivery-row">
                                        <span>${esc(label)}</span>
                                        <div class="row wrap" style="gap:6px">
                                          <span class="badge ${ok ? "ok" : "danger"}">${ok ? "已送达" : "失败"}</span>
                                          ${ok && d.sent_at ? `<span class="hint">${esc(formatTs(d.sent_at))}</span>` : ""}
                                          ${!ok && d.error ? `<span class="hint" style="color:var(--danger)">${esc(d.error)}</span>` : ""}
                                        </div>
                                      </div>`;
                                  })
                                  .join("")}
                              </div>`
                            : ""
                        }
                      </div>`;
                  })
                  .join("")
              : `<p class="hint">还没有发送过公告。</p>`
          }
        </div>
      </section>`;

    const titleEl = $("#annTitle", root);
    const senderEl = $("#annSender", root);
    const scopeEl = $("#annScope", root);
    const prefixEl = $("#annPrefix", root);
    const includeOwnerEl = $("#annIncludeOwner", root);
    const includeOwnerWrap = $("#annIncludeOwnerWrap", root);
    const pickerWrap = $("#annPickerWrap", root);
    const contentEl = $("#annContent", root);
    const previewEl = $("#annPreview", root);
    const summaryEl = $("#annTargetSummary", root);
    const sendBtn = $("#annSendBtn", root);

    const getSelectedIds = () =>
      new Set(
        $$("[data-ann-uid]", root)
          .filter((el) => el.checked)
          .map((el) => Number(el.dataset.annUid))
      );

    const refreshComposer = () => {
      const scope = scopeEl.value;
      const isSelected = scope === "selected";
      pickerWrap.classList.toggle("hidden", !isSelected);
      includeOwnerWrap.classList.toggle("hidden", isSelected);
      senderEl.disabled = !prefixEl.checked;

      previewEl.textContent = formatAnnouncementPreview(
        contentEl.value,
        titleEl.value,
        senderEl.value,
        prefixEl.checked
      );

      const targets = resolvePreviewTargets(
        allUsers,
        scope,
        includeOwnerEl.checked,
        getSelectedIds()
      );
      if (targets.length) {
        const badges = targets
          .slice(0, 8)
          .map((u) => `<span class="badge">${esc(u.display_name || "QQ " + u.platform_id)}</span>`)
          .join("");
        const extra = targets.length > 8 ? `<span class="badge">…共 ${targets.length} 人</span>` : "";
        summaryEl.innerHTML = `<span class="badge accent">预计发送 ${targets.length} 位用户</span>${badges}${extra}`;
      } else {
        summaryEl.innerHTML = `<span class="badge warn">当前条件下无可发送用户</span>`;
      }
      sendBtn.disabled = !connected || !targets.length || !contentEl.value.trim();
    };

    [titleEl, senderEl, scopeEl, prefixEl, includeOwnerEl, contentEl].forEach((el) => {
      el.addEventListener("input", refreshComposer);
      el.addEventListener("change", refreshComposer);
    });
    $$("[data-ann-uid]", root).forEach((el) => el.addEventListener("change", refreshComposer));
    $("#annPickAll", root)?.addEventListener("click", () => {
      $$("[data-ann-uid]", root).forEach((el) => {
        el.checked = true;
      });
      refreshComposer();
    });
    $("#annPickNone", root)?.addEventListener("click", () => {
      $$("[data-ann-uid]", root).forEach((el) => {
        el.checked = false;
      });
      refreshComposer();
    });
    $("#annClearBtn", root)?.addEventListener("click", () => {
      titleEl.value = "";
      contentEl.value = "";
      refreshComposer();
    });

    sendBtn.addEventListener("click", async () => {
      const content = contentEl.value.trim();
      if (!content) return toast("请输入公告正文", true);
      const scope = scopeEl.value;
      const selectedIds = Array.from(getSelectedIds());
      const targets = resolvePreviewTargets(
        allUsers,
        scope,
        includeOwnerEl.checked,
        new Set(selectedIds)
      );
      if (!targets.length) return toast("没有可发送的目标用户", true);
      const previewSnippet = content.length > 80 ? content.slice(0, 80) + "…" : content;
      if (!confirm(`确认以 Owner 身份向 ${targets.length} 位用户发送公告？\n\n${previewSnippet}`)) {
        return;
      }
      sendBtn.disabled = true;
      const origText = sendBtn.textContent;
      sendBtn.textContent = "发送中…";
      try {
        const res = await api("/api/admin/announcements", {
          method: "POST",
          body: {
            title: titleEl.value.trim(),
            content,
            sender_label: senderEl.value.trim() || "Owner",
            include_prefix: prefixEl.checked,
            target_scope: scope,
            include_owner: includeOwnerEl.checked,
            user_ids: scope === "selected" ? selectedIds : undefined,
          },
        });
        const ann = res.announcement || {};
        expandedAnnId = ann.id || null;
        if (ann.failed_count > 0) {
          toast(`公告 #${ann.id} 已发送：成功 ${ann.sent_count}，失败 ${ann.failed_count}`, true);
        } else {
          toast(`公告 #${ann.id} 已全部送达（${ann.sent_count}/${ann.total_targets}）`);
        }
        await renderAnnouncementsTab(root);
      } catch (err) {
        toast(err.message, true);
        sendBtn.textContent = origText;
        refreshComposer();
      }
    });

    $$("[data-ann-expand]", root).forEach((btn) =>
      btn.addEventListener("click", () => {
        const id = Number(btn.dataset.annExpand);
        expandedAnnId = expandedAnnId === id ? null : id;
        renderAnnouncementsTab(root);
      })
    );
    $$("[data-ann-retry]", root).forEach((btn) =>
      btn.addEventListener("click", async () => {
        const id = Number(btn.dataset.annRetry);
        btn.disabled = true;
        try {
          const res = await api(`/api/admin/announcements/${id}/retry`, { method: "POST", body: {} });
          const ann = res.announcement || {};
          expandedAnnId = id;
          toast(`重试完成：本次新送达 ${ann.newly_sent || 0} 人（累计 ${ann.sent_count}/${ann.total_targets}）`);
          await renderAnnouncementsTab(root);
        } catch (err) {
          toast(err.message, true);
          btn.disabled = false;
        }
      })
    );
    $$("[data-ann-del]", root).forEach((btn) =>
      btn.addEventListener("click", async () => {
        const id = Number(btn.dataset.annDel);
        if (!confirm(`删除公告 #${id} 的历史记录？（不影响已发出的 QQ 消息）`)) return;
        try {
          await api(`/api/admin/announcements/${id}`, { method: "DELETE" });
          if (expandedAnnId === id) expandedAnnId = null;
          toast("记录已删除");
          await renderAnnouncementsTab(root);
        } catch (err) {
          toast(err.message, true);
        }
      })
    );

    refreshComposer();
  } catch (err) {
    root.innerHTML = `<div class="card"><p class="error">${esc(err.message)}</p></div>`;
  }
}

function syncUsersTabBar() {
  $$("#usersTabs button[data-utab]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.utab === pageTab);
  });
}

export async function loadUsersPage() {
  if (!bound) {
    bound = true;
    $("#usersRefresh")?.addEventListener("click", () => loadUsersPage());
    $("#addUserBtn")?.addEventListener("click", openAddUserModal);
    $("#broadcastBtn")?.addEventListener("click", () => {
      pageTab = "announcements";
      syncUsersTabBar();
      loadUsersPage();
    });
    $$("#usersTabs button[data-utab]").forEach((btn) =>
      btn.addEventListener("click", () => {
        pageTab = btn.dataset.utab;
        syncUsersTabBar();
        loadUsersPage();
      })
    );
  }
  syncUsersTabBar();
  const root = $("#usersContent");
  if (pageTab === "announcements") {
    await renderAnnouncementsTab(root);
    return;
  }
  root.innerHTML = `<div class="card"><p class="hint">加载中…</p></div>`;
  try {
    const data = await api("/api/admin/users");
    const items = data.items || [];
    if (!items.length) {
      root.innerHTML = `<div class="card"><p class="hint">暂无用户，点右上角「添加用户」。</p></div>`;
      return;
    }
    root.innerHTML = `<div class="stack" id="usersList"></div>`;
    const list = $("#usersList", root);
    items.forEach((user) => {
      const [sLabel, sCls] = STATUS_META[user.status] || [user.status, ""];
      const sec = document.createElement("section");
      sec.className = "card user-card";
      sec.innerHTML = `
        <div class="row between wrap">
          <div>
            <h2>${esc(user.display_name || "QQ " + user.platform_id)}</h2>
            <div class="voice-meta">
              <span class="badge ${sCls}">${sLabel}</span>
              ${user.role === "owner" ? '<span class="badge accent">owner</span>' : ""}
              ${user.persona_role_name ? `<span class="badge">角色 ${esc(user.persona_role_name)}</span>` : ""}
              ${user.voice_profile_name ? `<span class="badge">音色 ${esc(user.voice_profile_name)}</span>` : ""}
              <span class="badge">QQ ${esc(user.platform_id)}</span>
            </div>
            <p class="hint" style="margin-top:6px">消息 ${user.message_count} 条 · 待触发 ${user.pending_thoughts} 条</p>
          </div>
          <span class="badge accent">${selectedUserId === user.id ? "已展开" : "点击配置"}</span>
        </div>`;
      sec.addEventListener("click", () => {
        selectedUserId = selectedUserId === user.id ? null : user.id;
        loadUsersPage();
      });
      list.appendChild(sec);
      if (selectedUserId === user.id) {
        const panel = document.createElement("div");
        list.appendChild(panel);
        renderUserPanel(user.id, panel);
      }
    });
  } catch (err) {
    root.innerHTML = `<div class="card"><p class="error">${esc(err.message)}</p></div>`;
  }
}
