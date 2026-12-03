import { api } from "../api.js";
import { store } from "../store.js";
import { $, $$, closeModal, esc, openModal, toast } from "../ui.js";

let bound = false;

function pluginInputHtml(field) {
  const value = field.value;
  const attrs = `data-p-key="${esc(field.key)}" data-p-type="${esc(field.type)}"`;
  if (field.type === "bool") {
    return `<label class="switch"><input type="checkbox" ${attrs} ${value ? "checked" : ""}><span>${esc(field.label)}</span></label>`;
  }
  if (field.type === "secret") {
    return `<input type="password" autocomplete="new-password" ${attrs} placeholder="${field.has_value ? `已设置：${esc(field.value)}（留空不改）` : "未设置"}">`;
  }
  if (field.type === "select") {
    return `<select ${attrs}>${(field.options || []).map((o) => `<option value="${esc(o)}" ${String(value) === String(o) ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`;
  }
  if (field.type === "int" || field.type === "float") {
    const step = field.step ?? (field.type === "int" ? 1 : 0.05);
    return `<input type="number" ${attrs} value="${esc(value)}" min="${field.min ?? ""}" max="${field.max ?? ""}" step="${step}">`;
  }
  return `<input type="text" ${attrs} value="${esc(value)}">`;
}

function openPluginModal(plugin) {
  const fields = plugin.settings || [];
  openModal(`
    <h2 style="margin-top:0">${esc(plugin.name)} <span class="badge">v${esc(plugin.version)}</span></h2>
    <p class="sync-meta">${esc(plugin.description || "")}</p>
    <div class="settings-grid" id="pmGrid" style="margin-top:12px">
      ${
        fields.length
          ? fields
              .map(
                (f) => `<div class="field${f.from_overlay ? " is-overlay" : ""}">${f.type === "bool" ? "" : `<span>${esc(f.label)}</span>`}${pluginInputHtml(f)}${f.help ? `<div class="field-help">${esc(f.help)}</div>` : ""}</div>`
              )
              .join("")
          : `<p class="hint">无全局可配置项</p>`
      }
    </div>
    <div class="row between wrap" style="margin-top:16px;gap:10px">
      <span class="hint">${esc(plugin.settings_path || "")}</span>
      <div class="row wrap" style="gap:8px">
        ${plugin.runnable ? '<button class="btn" id="pmRun" type="button">立即运行</button>' : ""}
        <button class="btn primary" id="pmSave" type="button" ${fields.length ? "" : "disabled"}>保存配置</button>
      </div>
    </div>`);
  $("#pmSave")?.addEventListener("click", async () => {
    const values = {};
    $$("[data-p-key]", $("#pmGrid")).forEach((el) => {
      const k = el.dataset.pKey;
      const t = el.dataset.pType;
      if (t === "secret") {
        if (el.value.trim()) values[k] = el.value.trim();
      } else if (t === "bool") {
        values[k] = el.checked;
      } else {
        values[k] = el.value;
      }
    });
    try {
      await api(`/api/admin/plugins/${encodeURIComponent(plugin.id)}/settings`, {
        method: "PUT",
        body: { values },
      });
      toast("插件配置已保存");
      closeModal();
      await loadPluginsPage();
    } catch (err) {
      toast(err.message, true);
    }
  });
  $("#pmRun")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      await api(`/api/admin/plugins/${encodeURIComponent(plugin.id)}/run`, { method: "POST", body: {} });
      toast("已触发运行");
      closeModal();
      await loadPluginsPage();
    } catch (err) {
      toast(err.message, true);
      btn.disabled = false;
    }
  });
}

export async function loadPluginsPage() {
  if (!bound) {
    bound = true;
    $("#pluginsRefresh")?.addEventListener("click", () => loadPluginsPage());
  }
  const root = $("#pluginsContent");
  root.innerHTML = `<div class="card"><p class="hint">加载中…</p></div>`;
  try {
    const data = await api("/api/admin/plugins");
    const items = data.items || [];
    root.innerHTML = `
      <section class="card">
        <div class="row between wrap" style="margin-bottom:8px">
          <h2>内置插件（${items.length} 个）</h2>
          <span class="hint">全局停用优先于所有用户级覆盖开关</span>
        </div>
        <div class="plugin-list">
          ${items
            .map(
              (p) => `
              <div class="plugin-row" data-pl-id="${esc(p.id)}">
                <div class="plugin-main">
                  <div class="plugin-title">
                    <h3>${esc(p.name)}</h3>
                    <span class="badge">v${esc(p.version)}</span>
                    <span class="badge ${p.started ? "ok" : "warn"}">${p.started ? "运行中" : "已停用"}</span>
                    ${p.started && p.available === false ? '<span class="badge warn">缺少配置</span>' : ""}
                  </div>
                  <p class="plugin-desc">${esc(p.description || "")}</p>
                  ${p.last_error ? `<p class="error" style="margin:4px 0 0;font-size:12px">${esc(p.last_error)}</p>` : ""}
                </div>
                <div class="plugin-side">
                  <label class="switch"><input type="checkbox" data-pl-toggle="${esc(p.id)}" ${p.enabled ? "checked" : ""}><span>启用</span></label>
                  <button class="btn small primary" data-pl-cfg="${esc(p.id)}" type="button">配置 (${(p.settings || []).length})</button>
                </div>
              </div>`
            )
            .join("")}
        </div>
      </section>`;

    $$("[data-pl-toggle]", root).forEach((el) =>
      el.addEventListener("change", async () => {
        const id = el.dataset.plToggle;
        try {
          await api(`/api/admin/plugins/${encodeURIComponent(id)}/toggle`, {
            method: "POST",
            body: { enabled: el.checked },
          });
          toast(el.checked ? "插件已启用" : "插件已停用");
          if (id === "role" || id === "life") await store.refreshLiveBanner();
          await loadPluginsPage();
        } catch (err) {
          toast(err.message, true);
          el.checked = !el.checked;
        }
      })
    );
    $$("[data-pl-cfg]", root).forEach((el) =>
      el.addEventListener("click", () => {
        const pl = items.find((x) => x.id === el.dataset.plCfg);
        if (pl) openPluginModal(pl);
      })
    );
  } catch (err) {
    root.innerHTML = `<div class="card"><p class="error">${esc(err.message)}</p></div>`;
  }
}
