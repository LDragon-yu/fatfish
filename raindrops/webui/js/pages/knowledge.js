import { api } from "../api.js";
import { store } from "../store.js";
import { $, $$, closeModal, esc, fmtBytes, formatTs, openModal, toast } from "../ui.js";

let currentTab = "user";
let libQuery = "";
let libTag = "";
let memeState = { query: "", limit: 30, offset: 0, total: 0, items: [] };
let memeSyncTimer = null;
let memeSyncLast = "idle";
let stickerQuery = "";
let bound = false;

function noteHtml(note, deletable = false) {
  const tags = String(note.tags || "").split(/[,、]/).filter(Boolean);
  return `
    <div class="memory-item">
      <div class="memory-item-head">
        <div style="flex:1">
          <div class="row wrap" style="gap:6px">
            ${note.topic ? `<span class="badge">${esc(note.topic)}</span>` : ""}
            <span class="badge">${esc(formatTs(note.ts))}</span>
            ${tags.map((t) => `<span class="badge accent">${esc(t)}</span>`).join("")}
          </div>
          <div class="memory-text" style="margin-top:6px"><strong>${esc(note.title)}</strong><br>${esc(note.summary)}</div>
          ${note.thought ? `<div class="sync-meta">想法：${esc(note.thought)}</div>` : ""}
        </div>
        <div class="memory-actions">
          ${note.source_url ? `<a class="btn tiny" href="${esc(note.source_url)}" target="_blank" rel="noopener">来源</a>` : ""}
          ${deletable ? `<button class="btn tiny danger" data-kn-del="${note.id}" type="button">删除</button>` : ""}
        </div>
      </div>
    </div>`;
}

async function renderUserNotes() {
  const root = $("#knowledgeContent");
  const userId = store.activeUserId;
  if (!userId) {
    root.innerHTML = `<div class="card"><p class="hint">请先在左侧选择一个用户。</p></div>`;
    return;
  }
  const data = await api(`/api/admin/users/${userId}/knowledge`);
  const notes = data.notes || [];
  root.innerHTML = `
    <section class="card">
      <div class="row between wrap" style="margin-bottom:10px">
        <div>
          <h2>当前用户知识笔记（${notes.length} 条）</h2>
          <p class="hint">自习、抖音学习写入的笔记会在此展示并同步到全局知识库</p>
        </div>
      </div>
      <div class="memory-list">
        ${notes.length ? notes.map((n) => noteHtml(n, true)).join("") : `<p class="hint">暂无知识笔记</p>`}
      </div>
    </section>`;
  $$("[data-kn-del]", root).forEach((b) =>
    b.addEventListener("click", async () => {
      if (!confirm("删除这条知识笔记？")) return;
      try {
        await api(`/api/admin/users/${userId}/knowledge/${b.dataset.knDel}`, { method: "DELETE" });
        toast("笔记已删除");
        await renderUserNotes();
      } catch (err) {
        toast(err.message, true);
      }
    })
  );
}

async function renderGlobalLibrary() {
  const root = $("#knowledgeContent");
  const params = new URLSearchParams({ limit: "200" });
  if (libQuery) params.set("query", libQuery);
  if (libTag) params.set("tag", libTag);
  const data = await api(`/api/admin/knowledge/library?${params}`);
  const items = data.items || [];
  const tags = data.tags || [];

  root.innerHTML = `
    <section class="card">
      <div class="row between wrap" style="gap:10px;margin-bottom:12px">
        <div>
          <h2>全局共享知识库（${items.length} 条）</h2>
          <p class="hint">勾选条目可批量复制到当前左侧选中的用户</p>
        </div>
        <div class="row wrap" style="gap:8px">
          <input id="klSearch" type="text" value="${esc(libQuery)}" placeholder="搜标题/摘要/标签" style="width:200px">
          <button class="btn small" id="klSearchBtn" type="button">搜索</button>
          <button class="btn small primary" id="klCopyBtn" type="button">复制到当前用户</button>
        </div>
      </div>
      <div class="subtabs" id="klTags">
        <button type="button" data-ltag="" class="${!libTag ? "active" : ""}">全部</button>
        ${tags.map((t) => `<button type="button" data-ltag="${esc(t.name)}" class="${libTag === t.name ? "active" : ""}">${esc(t.name)} (${t.count})</button>`).join("")}
      </div>
      <div class="memory-list">
        ${
          items.length
            ? items
                .map(
                  (e) => `
                  <div class="memory-item">
                    <div class="memory-item-head">
                      <label class="row" style="align-items:flex-start;flex:1;cursor:pointer">
                        <input type="checkbox" data-lib-id="${e.id}" style="width:auto;margin-top:4px">
                        <div>
                          <div class="row wrap" style="gap:6px">
                            <span class="badge">${esc(formatTs(e.ts))}</span>
                            ${String(e.tags || "").split(/[,、]/).filter(Boolean).map((t) => `<span class="badge accent">${esc(t)}</span>`).join("")}
                          </div>
                          <div class="memory-text" style="margin-top:5px"><strong>${esc(e.title)}</strong><br>${esc(e.summary)}</div>
                          ${e.thought ? `<div class="sync-meta">想法：${esc(e.thought)}</div>` : ""}
                        </div>
                      </label>
                      <div class="memory-actions">
                        ${e.source_url ? `<a class="btn tiny" href="${esc(e.source_url)}" target="_blank" rel="noopener">来源</a>` : ""}
                        <button class="btn tiny danger" data-lib-del="${e.id}" type="button">删</button>
                      </div>
                    </div>
                  </div>`
                )
                .join("")
            : `<p class="hint">没有匹配的全局知识条目</p>`
        }
      </div>
    </section>`;

  const doSearch = () => {
    libQuery = $("#klSearch").value.trim();
    renderGlobalLibrary().catch((e) => toast(e.message, true));
  };
  $("#klSearchBtn").addEventListener("click", doSearch);
  $("#klSearch").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      doSearch();
    }
  });
  $$("#klTags button[data-ltag]", root).forEach((b) =>
    b.addEventListener("click", () => {
      libTag = b.dataset.ltag || "";
      renderGlobalLibrary().catch((e) => toast(e.message, true));
    })
  );
  $("#klCopyBtn").addEventListener("click", async () => {
    const userId = store.activeUserId;
    if (!userId) return toast("先选择当前用户", true);
    const ids = $$("[data-lib-id]", root)
      .filter((i) => i.checked)
      .map((i) => Number(i.dataset.libId));
    if (!ids.length) return toast("请先勾选要复制的条目", true);
    try {
      const res = await api(`/api/admin/users/${userId}/knowledge/preset`, {
        method: "POST",
        body: { ids },
      });
      toast(`已复制 ${res.added || 0} 条到当前用户`);
    } catch (err) {
      toast(err.message, true);
    }
  });
  $$("[data-lib-del]", root).forEach((b) =>
    b.addEventListener("click", async () => {
      if (!confirm("从全局知识库删除这条？")) return;
      try {
        await api(`/api/admin/knowledge/library/${b.dataset.libDel}`, { method: "DELETE" });
        toast("已删除");
        await renderGlobalLibrary();
      } catch (err) {
        toast(err.message, true);
      }
    })
  );
}

/* ---------------- Meme Wiki ---------------- */

function openMemeEditor(entry) {
  const field = (id, label, value, ta = false) => `
    <label class="field ${ta ? "full" : ""}"><span>${esc(label)}</span>
      ${ta ? `<textarea id="${id}" rows="3">${esc(value || "")}</textarea>` : `<input id="${id}" type="text" value="${esc(value || "")}">`}
    </label>`;
  openModal(`
    <h2 style="margin-top:0">${entry ? "编辑网络梗" : "新建网络梗"}</h2>
    <div class="settings-grid" style="margin-top:10px">
      ${field("mfTitle", "标题", entry?.title)}
      ${field("mfSlug", "slug（可选）", entry?.slug)}
      ${field("mfTags", "标签（逗号分隔）", entry?.tags)}
      ${field("mfAliases", "别名（逗号分隔）", entry?.aliases)}
      ${field("mfSummary", "释义", entry?.summary, true)}
      ${field("mfUsage", "怎么用 / 怎么接", entry?.usage, true)}
      ${field("mfOrigin", "出处", entry?.origin, true)}
      ${field("mfOther", "其他分节", entry?.other, true)}
    </div>
    <div class="row" style="margin-top:14px">
      <button class="btn primary" id="mfSave" type="button">保存</button>
    </div>`);
  $("#mfSave").addEventListener("click", async () => {
    const payload = {
      old_title: entry?.title || "",
      title: $("#mfTitle").value.trim(),
      slug: $("#mfSlug").value.trim(),
      tags: $("#mfTags").value.trim(),
      aliases: $("#mfAliases").value.trim(),
      summary: $("#mfSummary").value,
      usage: $("#mfUsage").value,
      origin: $("#mfOrigin").value,
      other: $("#mfOther").value,
    };
    if (!payload.title) return toast("标题不能为空", true);
    try {
      await api("/api/admin/memewiki", { method: entry ? "PUT" : "POST", body: payload });
      toast("词条已保存");
      closeModal();
      await renderMemes();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function openMemeSyncModal() {
  openModal(`
    <h2 style="margin-top:0">同步网络梗词库</h2>
    <p class="sync-meta">从 cnmeme.wiki 公开接口增量同步，写库前自动备份，手工改过的词条默认锁定不被覆盖。</p>
    <div class="stack-sm" style="margin-top:12px">
      <label class="row"><input type="radio" name="msMode" value="incremental" checked style="width:auto"><span>增量同步：补新词条并更新变动</span></label>
      <label class="row"><input type="radio" name="msMode" value="new" style="width:auto"><span>只补新词条：不修改旧词条</span></label>
      <label class="row"><input type="checkbox" id="msDry" style="width:auto"><span>试运行（不写库）</span></label>
    </div>
    <div class="row" style="margin-top:14px"><button class="btn primary" id="msStart" type="button">开始同步</button></div>`);
  $("#msStart").addEventListener("click", async () => {
    const mode = document.querySelector('input[name="msMode"]:checked')?.value || "incremental";
    const dry_run = Boolean($("#msDry")?.checked);
    try {
      await api("/api/admin/memewiki/sync", { method: "POST", body: { mode, dry_run } });
      closeModal();
      pollMemeSync();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

async function pollMemeSync() {
  clearTimeout(memeSyncTimer);
  const box = $("#memeSyncBox");
  if (!box) return;
  try {
    const data = await api("/api/admin/memewiki/sync");
    const st = data.status || {};
    const prev = memeSyncLast;
    memeSyncLast = st.status || "idle";
    if (st.status === "idle") {
      box.innerHTML = "";
      return;
    }
    if (st.status === "running") {
      box.innerHTML = `
        <section class="card">
          <div class="row between wrap">
            <div><h2>同步中…</h2><p class="sync-meta">${esc(st.message || "")} · 扫描 ${st.scanned || 0} · 新增 ${st.new_count || 0} · 更新 ${st.update_count || 0}</p></div>
            <button class="btn small danger" id="msCancel" type="button">停止</button>
          </div>
        </section>`;
      $("#msCancel")?.addEventListener("click", async () => {
        await api("/api/admin/memewiki/sync/cancel", { method: "POST", body: {} });
        pollMemeSync();
      });
      memeSyncTimer = setTimeout(pollMemeSync, 1500);
      return;
    }
    box.innerHTML = `
      <section class="card">
        <span class="badge ${st.status === "done" ? "ok" : "warn"}">${esc(st.status)}</span>
        <span class="sync-meta" style="margin-left:8px">${esc(st.message || "")} · 新增 ${st.added || 0} · 更新 ${st.updated || 0}</span>
      </section>`;
    if (prev === "running" && st.status === "done") {
      toast("网络梗词库同步完成");
      renderMemes();
    }
  } catch {
    /* ignore */
  }
}

async function renderMemes(reset = false) {
  if (reset) memeState.offset = 0;
  const root = $("#knowledgeContent");
  const data = await api(
    `/api/admin/memewiki?query=${encodeURIComponent(memeState.query)}&limit=${memeState.limit}&offset=${memeState.offset}`
  );
  memeState.items = data.items || [];
  memeState.total = Number(data.total || 0);
  const stats = data.stats || {};
  const start = memeState.total ? memeState.offset + 1 : 0;
  const end = Math.min(memeState.offset + memeState.items.length, memeState.total);

  root.innerHTML = `
    <div id="memeSyncBox"></div>
    <section class="card">
      <div class="row between wrap" style="gap:10px;margin-bottom:12px">
        <div>
          <h2>网络梗词库（共 ${stats.count ?? memeState.total} 条）</h2>
          <p class="hint">显示 ${start}–${end} / ${memeState.total}${stats.overrides ? ` · 本地锁定 ${stats.overrides} 条` : ""}</p>
        </div>
        <div class="row wrap" style="gap:8px">
          <input id="memeQ" type="text" value="${esc(memeState.query)}" placeholder="搜标题/别名/标签" style="width:190px">
          <button class="btn small" id="memeQBtn" type="button">搜索</button>
          <button class="btn small" id="memeSyncBtn" type="button">同步词库</button>
          <button class="btn small primary" id="memeAddBtn" type="button">+ 新建词条</button>
        </div>
      </div>
      <div class="memory-list">
        ${
          memeState.items.length
            ? memeState.items
                .map(
                  (m) => `
                  <div class="memory-item">
                    <div class="memory-item-head">
                      <div class="row wrap" style="gap:6px">
                        <span class="badge accent">${esc(m.title)}</span>
                        ${m.locked ? '<span class="badge warn">本地修改</span>' : ""}
                        ${String(m.tags || "").split(/[,、]/).filter(Boolean).slice(0, 3).map((t) => `<span class="badge">${esc(t)}</span>`).join("")}
                      </div>
                      <div class="memory-actions">
                        ${m.locked ? `<button class="btn tiny" data-m-unlock="${esc(m.title)}" type="button">恢复同步</button>` : ""}
                        <button class="btn tiny" data-m-edit="${esc(m.title)}" type="button">编辑</button>
                        <button class="btn tiny danger" data-m-del="${esc(m.title)}" type="button">删</button>
                      </div>
                    </div>
                    <div class="memory-text">${esc(String(m.summary || m.origin || "").slice(0, 220))}</div>
                  </div>`
                )
                .join("")
            : `<p class="hint">没有匹配的梗词条</p>`
        }
      </div>
      <div class="row between" style="margin-top:12px">
        <button class="btn small" id="memePrev" type="button" ${memeState.offset <= 0 ? "disabled" : ""}>上一页</button>
        <button class="btn small" id="memeNext" type="button" ${end >= memeState.total ? "disabled" : ""}>下一页</button>
      </div>
    </section>`;

  const doSearch = () => {
    memeState.query = $("#memeQ").value.trim();
    renderMemes(true).catch((e) => toast(e.message, true));
  };
  $("#memeQBtn").addEventListener("click", doSearch);
  $("#memeQ").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      doSearch();
    }
  });
  $("#memeAddBtn").addEventListener("click", () => openMemeEditor(null));
  $("#memeSyncBtn").addEventListener("click", openMemeSyncModal);
  $("#memePrev").addEventListener("click", () => {
    memeState.offset = Math.max(0, memeState.offset - memeState.limit);
    renderMemes();
  });
  $("#memeNext").addEventListener("click", () => {
    if (memeState.offset + memeState.limit < memeState.total) {
      memeState.offset += memeState.limit;
      renderMemes();
    }
  });
  $$("[data-m-edit]", root).forEach((b) =>
    b.addEventListener("click", () => {
      const m = memeState.items.find((x) => x.title === b.dataset.mEdit);
      if (m) openMemeEditor(m);
    })
  );
  $$("[data-m-del]", root).forEach((b) =>
    b.addEventListener("click", async () => {
      if (!confirm(`删除词条「${b.dataset.mDel}」？`)) return;
      try {
        await api(`/api/admin/memewiki?title=${encodeURIComponent(b.dataset.mDel)}`, { method: "DELETE" });
        toast("已删除");
        await renderMemes();
      } catch (err) {
        toast(err.message, true);
      }
    })
  );
  $$("[data-m-unlock]", root).forEach((b) =>
    b.addEventListener("click", async () => {
      try {
        await api("/api/admin/memewiki/unlock", { method: "POST", body: { title: b.dataset.mUnlock } });
        toast("已解除本地锁定");
        await renderMemes();
      } catch (err) {
        toast(err.message, true);
      }
    })
  );
  pollMemeSync();
}

/* ---------------- Stickers ---------------- */

async function renderStickers() {
  const root = $("#knowledgeContent");
  const params = new URLSearchParams({ limit: "200" });
  if (stickerQuery) params.set("query", stickerQuery);
  const data = await api(`/api/admin/stickers?${params}`);
  const items = data.items || [];

  root.innerHTML = `
    <section class="card">
      <div class="row between wrap" style="gap:10px;margin-bottom:12px">
        <div>
          <h2>图片表情库（共 ${Number(data.total || 0)} 张）</h2>
          <p class="hint">修改描述/标签后下一轮按情绪检索生效；移出索引不会删除原始归档图片</p>
        </div>
        <div class="row wrap" style="gap:8px">
          <input id="stkQ" type="text" value="${esc(stickerQuery)}" placeholder="搜描述/标签/路径" style="width:200px">
          <button class="btn small" id="stkQBtn" type="button">搜索</button>
        </div>
      </div>
      <div class="memory-list">
        ${
          items.length
            ? items
                .map(
                  (s) => `
                  <div class="memory-item">
                    <div class="row between wrap" style="gap:10px;align-items:flex-start">
                      <div style="flex:1;min-width:240px" class="stack-sm">
                        <div class="row wrap" style="gap:6px">
                          <span class="badge">${esc(s.tags || "未分类")}</span>
                          <span class="badge">${fmtBytes(s.size)}</span>
                          ${s.exists ? "" : '<span class="badge warn">原图缺失</span>'}
                        </div>
                        <input type="text" data-stk-desc="${esc(s.id)}" value="${esc(s.description)}" placeholder="描述">
                        <input type="text" data-stk-tags="${esc(s.id)}" value="${esc(s.tags)}" placeholder="标签（逗号分隔）">
                        <span class="hint">${esc(s.path)}</span>
                      </div>
                      <div class="memory-actions">
                        <button class="btn tiny primary" data-stk-save="${esc(s.id)}" type="button">保存</button>
                        <button class="btn tiny danger" data-stk-del="${esc(s.id)}" type="button">移出</button>
                      </div>
                    </div>
                  </div>`
                )
                .join("")
            : `<p class="hint">没有匹配的表情包</p>`
        }
      </div>
    </section>`;

  const doSearch = () => {
    stickerQuery = $("#stkQ").value.trim();
    renderStickers().catch((e) => toast(e.message, true));
  };
  $("#stkQBtn").addEventListener("click", doSearch);
  $("#stkQ").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      doSearch();
    }
  });
  $$("[data-stk-save]", root).forEach((b) =>
    b.addEventListener("click", async () => {
      const id = b.dataset.stkSave;
      const description = $(`[data-stk-desc="${CSS.escape(id)}"]`, root)?.value.trim() || "";
      const tags = $(`[data-stk-tags="${CSS.escape(id)}"]`, root)?.value.trim() || "";
      if (!description) return toast("描述不能为空", true);
      try {
        await api(`/api/admin/stickers/${encodeURIComponent(id)}`, {
          method: "PATCH",
          body: { description, tags },
        });
        toast("已保存");
      } catch (err) {
        toast(err.message, true);
      }
    })
  );
  $$("[data-stk-del]", root).forEach((b) =>
    b.addEventListener("click", async () => {
      if (!confirm("从表情库移出？")) return;
      try {
        await api(`/api/admin/stickers/${encodeURIComponent(b.dataset.stkDel)}`, { method: "DELETE" });
        toast("已移出");
        await renderStickers();
      } catch (err) {
        toast(err.message, true);
      }
    })
  );
}

async function renderCurrent() {
  const root = $("#knowledgeContent");
  root.innerHTML = `<div class="card"><p class="hint">加载中…</p></div>`;
  try {
    if (currentTab === "user") await renderUserNotes();
    else if (currentTab === "library") await renderGlobalLibrary();
    else if (currentTab === "memes") await renderMemes();
    else await renderStickers();
  } catch (err) {
    root.innerHTML = `<div class="card"><p class="error">${esc(err.message)}</p></div>`;
  }
}

export async function loadKnowledgePage() {
  if (!bound) {
    bound = true;
    $$("#knowledgeTabs button[data-ktab]").forEach((btn) =>
      btn.addEventListener("click", () => {
        currentTab = btn.dataset.ktab;
        $$("#knowledgeTabs button[data-ktab]").forEach((b) =>
          b.classList.toggle("active", b === btn)
        );
        renderCurrent();
      })
    );
    $("#knowledgeRefresh")?.addEventListener("click", () => renderCurrent());
  }
  await renderCurrent();
}
