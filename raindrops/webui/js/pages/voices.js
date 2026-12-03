import { api } from "../api.js";
import { $, $$, closeModal, esc, openModal, toast } from "../ui.js";

let voiceData = null;
let bound = false;

function openCreateModal() {
  const defaults = voiceData?.defaults || {};
  openModal(`
    <h2 style="margin-top:0">新建共享音色</h2>
    <p class="sync-meta">支持 SiliconFlow（references / upload）、Breeze Blue（voice_id 导入或参考音频克隆）、MiMo 预设音色。</p>
    <form id="voiceCreateForm" style="margin-top:10px">
      <div class="create-grid">
        <label class="field"><span>名称</span><input type="text" name="name" required placeholder="例如：温暖女声"></label>
        <label class="field"><span>供应商</span>
          <select name="provider" id="vcProvider">
            <option value="siliconflow">SiliconFlow</option>
            <option value="breeze">Breeze Blue</option>
            <option value="mimo">MiMo</option>
          </select>
        </label>
        <label class="field" data-sf><span>模式</span>
          <select name="mode"><option value="references">references</option><option value="upload">upload</option></select>
        </label>
        <label class="field" data-sf><span>模型</span><input type="text" name="model" value="${esc(defaults.siliconflow_model || "")}"></label>
        <label class="field" data-sf><span>语速</span><input type="number" name="speed" value="0.8" min="0.5" max="1.5" step="0.05"></label>
        <label class="field" data-mimo style="display:none"><span>MiMo 音色名</span><input type="text" name="voice_name" value="${esc(defaults.mimo_voice || "茉莉")}"></label>
        <label class="field full" data-breeze style="display:none"><span>已有 Breeze voice_id（可选）</span><input type="text" name="voice_id"></label>
        <label class="field full" data-audio><span>参考音频</span><input type="file" name="audio" accept="audio/*"></label>
        <label class="field full" data-sf><span>参考音频逐字稿</span><textarea name="transcript" rows="3"></textarea></label>
      </div>
      <div class="row" style="margin-top:14px"><button class="btn primary" type="submit">创建音色</button></div>
    </form>`);
  const toggle = () => {
    const p = $("#vcProvider").value;
    $$("[data-sf]").forEach((n) => (n.style.display = p === "siliconflow" ? "" : "none"));
    $$("[data-mimo]").forEach((n) => (n.style.display = p === "mimo" ? "" : "none"));
    $$("[data-breeze]").forEach((n) => (n.style.display = p === "breeze" ? "" : "none"));
    $$("[data-audio]").forEach((n) => (n.style.display = p === "mimo" ? "none" : ""));
  };
  $("#vcProvider").addEventListener("change", toggle);
  toggle();
  $("#voiceCreateForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.currentTarget;
    const fd = new FormData(form);
    fd.delete("audio");
    const fileInput = form.querySelector('input[type="file"]');
    if (fileInput?.files?.[0]) fd.append("audio", fileInput.files[0]);
    const provider = fd.get("provider") || "siliconflow";
    if (provider === "mimo") {
      fd.delete("audio");
      fd.delete("transcript");
    } else if (provider === "breeze") {
      fd.delete("transcript");
      fd.delete("model");
      if (String(fd.get("voice_id") || "").trim()) fd.delete("audio");
    }
    try {
      await api("/api/admin/voices", { form: fd });
      toast("音色已创建");
      closeModal();
      await loadVoicesPage();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function renderVoices() {
  const root = $("#voicesContent");
  const items = voiceData?.items || [];
  if (!items.length) {
    root.innerHTML = `<div class="card"><p class="hint">还没有音色档案，点击右上角「新建音色」创建。</p></div>`;
    return;
  }
  root.innerHTML = items
    .map(
      (p) => `
      <section class="card">
        <div class="row between wrap">
          <div>
            <h2>${esc(p.name)}</h2>
            <div class="voice-meta">
              ${p.archived ? '<span class="badge">已归档</span>' : ""}
              <span class="badge accent">${esc(p.provider)} / ${esc(p.mode)}</span>
              ${p.assigned_users ? `<span class="badge ok">${p.assigned_users} 个用户使用</span>` : ""}
              <span class="sync-meta">模型：${esc(p.model || "—")} · 语速：${esc(p.speed)}</span>
            </div>
          </div>
        </div>
        <div class="voice-preview">
          <input type="text" value="你好呀，今天过得怎么样？" data-vp-text="${p.id}">
          <button class="btn small" data-vp-play="${p.id}" type="button">试听</button>
          ${p.has_reference ? `<button class="btn small ghost" data-vp-ref="${p.id}" type="button">参考音频</button>` : ""}
        </div>
        <div class="voice-actions">
          ${p.provider === "siliconflow" && p.has_reference && !p.archived ? `<button class="btn small" data-vp-upload="${p.id}" type="button">上传到 SiliconFlow</button>` : ""}
          ${!p.archived ? `<button class="btn small" data-vp-archive="${p.id}" type="button">归档</button>` : ""}
          <button class="btn small danger" data-vp-del="${p.id}" type="button">删除</button>
        </div>
        <audio class="voice-player" data-vp-audio="${p.id}" controls preload="none" style="display:none;margin-top:8px"></audio>
      </section>`
    )
    .join("");

  root.onclick = async (e) => {
    const btn = e.target.closest("button");
    if (!btn) return;
    try {
      if (btn.dataset.vpPlay) {
        const id = btn.dataset.vpPlay;
        const text = $(`[data-vp-text="${id}"]`, root).value;
        btn.disabled = true;
        const data = await api(`/api/admin/voices/${id}/preview`, { method: "POST", body: { text } });
        const player = $(`[data-vp-audio="${id}"]`, root);
        player.style.display = "block";
        player.src = data.audio_url;
        await player.play();
        btn.disabled = false;
      } else if (btn.dataset.vpRef) {
        const id = btn.dataset.vpRef;
        const player = $(`[data-vp-audio="${id}"]`, root);
        player.style.display = "block";
        player.src = `/api/admin/voices/${id}/reference`;
        await player.play();
      } else if (btn.dataset.vpUpload) {
        btn.disabled = true;
        toast("正在上传…");
        await api(`/api/admin/voices/${btn.dataset.vpUpload}/upload-provider`, { method: "POST", body: {} });
        toast("上传完成");
        await loadVoicesPage();
      } else if (btn.dataset.vpArchive) {
        if (!confirm("归档这个音色？")) return;
        await api(`/api/admin/voices/${btn.dataset.vpArchive}/archive`, { method: "POST", body: {} });
        toast("已归档");
        await loadVoicesPage();
      } else if (btn.dataset.vpDel) {
        if (!confirm("删除这个音色？")) return;
        await api(`/api/admin/voices/${btn.dataset.vpDel}`, { method: "DELETE" });
        toast("已删除");
        await loadVoicesPage();
      }
    } catch (err) {
      toast(err.message, true);
      btn.disabled = false;
    }
  };
}

export async function loadVoicesPage() {
  if (!bound) {
    bound = true;
    $("#voiceNew")?.addEventListener("click", openCreateModal);
    $("#voiceGoUsers")?.addEventListener("click", () => (location.hash = "#/users"));
  }
  const root = $("#voicesContent");
  root.innerHTML = `<div class="card"><p class="hint">加载中…</p></div>`;
  try {
    voiceData = await api("/api/admin/voices");
    renderVoices();
  } catch (err) {
    root.innerHTML = `<div class="card"><p class="error">${esc(err.message)}</p></div>`;
  }
}
