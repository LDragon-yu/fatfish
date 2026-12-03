import { api } from "../api.js";
import { store } from "../store.js";
import { $, $$, closeModal, esc, formatTs, openModal, toast } from "../ui.js";

const WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
const COURSE_KINDS = { course: "课程", meeting: "组会/例会", routine: "固定习惯" };
const INTERRUPT_OPTS = [
  ["very_low", "几乎不可打断（组会/考试）"],
  ["low", "较忙（上课/深度科研）"],
  ["medium", "可抽空看手机"],
  ["high", "随时可聊"],
];

let roleData = { items: [], default_modules: [] };
let editingRoleId = null; // null=列表页, 0=新建角色, >0=编辑已有角色
let editorTab = "modules"; // "modules" | "life"
let editorModules = [];
let editingRoleMeta = null;
let lifeCache = null;
let placeFilterCat = "";
let bound = false;

function setHeader(title, sub, actionsHtml) {
  $("#rolesPageTitle").textContent = title;
  $("#rolesPageSub").textContent = sub;
  $("#rolesPageActions").innerHTML = actionsHtml;
}

/* ---------------- List View ---------------- */

async function renderRolesList() {
  editingRoleId = null;
  setHeader(
    "角色与生活档案",
    "角色由提示词模块与真实校园/食堂/课表档案组成；用户只需分配角色，这里也集中处理定期关系复盘建议",
    `<button class="btn primary" id="roleNewBtn" type="button">新建角色</button>`
  );
  $("#roleNewBtn").addEventListener("click", () => openRoleEditor(0, "modules"));

  const root = $("#rolesContent");
  root.innerHTML = `<div class="card"><p class="hint">加载中…</p></div>`;
  try {
    roleData = await api("/api/admin/roles");
  } catch (err) {
    root.innerHTML = `<div class="card"><p class="error">${esc(err.message)}</p></div>`;
    return;
  }

  const items = roleData.items || [];
  const listHtml = items.length
    ? items
        .map(
          (role) => `
          <div class="memory-item">
            <div class="memory-item-head">
              <div>
                <div class="row wrap" style="gap:8px">
                  <strong>${esc(role.name)}</strong>
                  <span class="badge accent">${esc(role.bot_name || role.name)}</span>
                  <span class="badge">${role.module_count || 0} 个提示词模块</span>
                  <span class="badge">${role.user_count || 0} 个用户</span>
                </div>
                <p class="sync-meta" style="margin-top:4px">${esc(role.description || "暂无说明")}</p>
              </div>
              <div class="memory-actions">
                <button class="btn small primary" data-role-edit="${role.id}" type="button">提示词模块</button>
                <button class="btn small" data-role-life="${role.id}" type="button">生活档案与课表</button>
                <button class="btn small" data-role-copy="${role.id}" type="button">复制</button>
                <button class="btn small danger" data-role-del="${role.id}" type="button">删除</button>
              </div>
            </div>
          </div>`
        )
        .join("")
    : `<p class="hint">还没有角色，点击右上角「新建角色」开始搭建。</p>`;

  root.innerHTML = `<section class="card"><div class="memory-list">${listHtml}</div></section>`;

  $$("[data-role-edit]", root).forEach((b) =>
    b.addEventListener("click", () => openRoleEditor(Number(b.dataset.roleEdit), "modules"))
  );
  $$("[data-role-life]", root).forEach((b) =>
    b.addEventListener("click", () => openRoleEditor(Number(b.dataset.roleLife), "life"))
  );
  $$("[data-role-copy]", root).forEach((b) =>
    b.addEventListener("click", async () => {
      const role = items.find((x) => x.id === Number(b.dataset.roleCopy));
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
        await renderRolesList();
      } catch (err) {
        toast(err.message, true);
      }
    })
  );
  $$("[data-role-del]", root).forEach((b) =>
    b.addEventListener("click", async () => {
      const role = items.find((x) => x.id === Number(b.dataset.roleDel));
      if (!role) return;
      if (!confirm(`删除角色「${role.name}」及其生活档案？若仍有用户绑定需先改派。`)) return;
      try {
        await api(`/api/admin/roles/${role.id}`, { method: "DELETE" });
        toast("角色已删除");
        await renderRolesList();
      } catch (err) {
        toast(err.message, true);
      }
    })
  );

  await appendPromptReviews(root);
}

async function appendPromptReviews(root) {
  let data;
  try {
    data = await api("/api/admin/prompt-reviews?status=pending");
  } catch {
    return;
  }
  const items = data.items || [];
  if (!items.length) return;
  const sec = document.createElement("section");
  sec.className = "card";
  sec.innerHTML = `
    <h2>待确认的关系复盘（${items.length}）</h2>
    <p class="sync-meta">定期复盘仅增量维护关系近况、长期关系提示块与「近期人设」，不会改动核心模块。</p>
    <div class="memory-list" style="margin-top:12px">
      ${items
        .map((item) => {
          const user = item.display_name || item.platform_id || `用户 ${item.user_id}`;
          return `
            <div class="memory-item">
              <div class="memory-item-head">
                <div class="row wrap" style="gap:6px">
                  <strong>${esc(user)} · 关系复盘</strong>
                  <span class="badge accent">置信度 ${Math.round(Number(item.confidence || 0) * 100)}%</span>
                  <span class="badge">${esc(formatTs(item.ts))}</span>
                </div>
                <div class="memory-actions">
                  <button class="btn small primary" data-rev-apply="${item.id}" type="button">应用建议</button>
                  <button class="btn small" data-rev-dismiss="${item.id}" type="button">忽略</button>
                </div>
              </div>
              ${item.proposed_notes ? `<p class="sync-meta">关系近况：${esc(item.proposed_notes)}</p>` : ""}
              ${item.proposed_persona ? `<p class="sync-meta">近期人设：${esc(item.proposed_persona)}</p>` : ""}
              ${item.proposed_content ? `<p class="sync-meta">长期关系提示块：${esc(item.proposed_content)}</p>` : ""}
            </div>`;
        })
        .join("")}
    </div>`;
  root.appendChild(sec);
  $$("[data-rev-apply]", sec).forEach((b) =>
    b.addEventListener("click", async () => {
      if (!confirm("应用这次关系复盘建议？")) return;
      try {
        await api(`/api/admin/prompt-reviews/${b.dataset.revApply}/apply`, { method: "POST", body: {} });
        toast("已应用关系复盘");
        await renderRolesList();
      } catch (err) {
        toast(err.message, true);
      }
    })
  );
  $$("[data-rev-dismiss]", sec).forEach((b) =>
    b.addEventListener("click", async () => {
      try {
        await api(`/api/admin/prompt-reviews/${b.dataset.revDismiss}/dismiss`, { method: "POST", body: {} });
        toast("已忽略");
        await renderRolesList();
      } catch (err) {
        toast(err.message, true);
      }
    })
  );
}

/* ---------------- Role Editor (Modules + Life Archive) ---------------- */

async function openRoleEditor(roleId, tab = "modules") {
  editingRoleId = roleId;
  editorTab = roleId > 0 ? tab : "modules";
  const root = $("#rolesContent");
  root.innerHTML = `<div class="card"><p class="hint">加载角色信息…</p></div>`;

  try {
    if (!roleData.default_modules?.length) {
      roleData = await api("/api/admin/roles");
    }
    if (roleId > 0) {
      const detail = await api(`/api/admin/roles/${roleId}`);
      editingRoleMeta = detail.role || {};
      editorModules = (editingRoleMeta.modules || []).map((m) => ({
        title: m.title || "",
        content: m.content || "",
      }));
    } else {
      editingRoleMeta = { name: "", bot_name: "", description: "" };
      editorModules = (roleData.default_modules || []).map((m) => ({
        title: m.title || "",
        content: m.content || "",
      }));
    }
  } catch (err) {
    root.innerHTML = `<div class="card"><p class="error">${esc(err.message)}</p></div>`;
    return;
  }

  renderEditorShell();
}

function renderEditorShell() {
  const isNew = !editingRoleId;
  setHeader(
    isNew ? "新建角色" : `角色：${editingRoleMeta?.name || ""}`,
    isNew
      ? "先保存角色名称与提示词模块，保存后即可继续配置校园生活档案与固定课表"
      : "在这里统一维护该角色的提示词模块、校园生活档案（食堂/菜品/建筑）与固定周课表",
    `<button class="btn" id="roleBackBtn" type="button">← 返回角色列表</button>`
  );
  $("#roleBackBtn").addEventListener("click", () => renderRolesList());

  const root = $("#rolesContent");
  root.innerHTML = `
    <div class="subtabs" id="roleEditorTabs">
      <button type="button" data-rtab="modules" class="${editorTab === "modules" ? "active" : ""}">提示词模块</button>
      ${isNew ? "" : `<button type="button" data-rtab="life" class="${editorTab === "life" ? "active" : ""}">生活档案与固定课表</button>`}
    </div>
    <div id="roleEditorBody" class="stack"></div>
  `;
  $$("#roleEditorTabs button[data-rtab]").forEach((btn) =>
    btn.addEventListener("click", () => {
      if (editorTab === "modules") collectModulesFromDom();
      editorTab = btn.dataset.rtab;
      renderEditorShell();
    })
  );

  if (editorTab === "modules") renderModulesEditor();
  else loadAndRenderRoleLife();
}

function collectModulesFromDom() {
  const blocks = $$("#roleModuleList [data-m-idx]");
  if (!blocks.length) return;
  editorModules = blocks.map((block) => ({
    title: block.querySelector("[data-m-title]").value.trim(),
    content: block.querySelector("[data-m-content]").value,
  }));
}

function renderModulesEditor() {
  const body = $("#roleEditorBody");
  const r = editingRoleMeta || {};
  body.innerHTML = `
    <section class="card">
      <h2>基本信息</h2>
      <div class="settings-grid" style="margin-top:10px">
        <label class="field"><span>角色名（管理用）</span><input id="reName" maxlength="40" value="${esc(r.name || "")}"></label>
        <label class="field"><span>聊天显示名</span><input id="reBotName" maxlength="32" value="${esc(r.bot_name || "")}"></label>
        <label class="field full"><span>说明</span><input id="reDesc" maxlength="300" value="${esc(r.description || "")}"></label>
      </div>
    </section>

    <section class="card">
      <div class="row between wrap">
        <div>
          <h2>提示词模块</h2>
          <p class="hint">按顺序拼接为系统提示；支持 {bot_name}、{user_name}；工具协议与真实状态由系统自动追加</p>
        </div>
        <button class="btn small" id="reAddMod" type="button">+ 新增模块</button>
      </div>
      <div id="roleModuleList" class="stack" style="margin-top:12px">
        ${editorModules
          .map(
            (m, i) => `
            <div class="role-module" data-m-idx="${i}">
              <div class="row between wrap" style="gap:8px">
                <input class="role-module-title" data-m-title maxlength="80" value="${esc(m.title)}" placeholder="模块名称">
                <div class="row" style="gap:6px">
                  <button class="btn tiny" data-m-up="${i}" type="button" ${i === 0 ? "disabled" : ""}>上移</button>
                  <button class="btn tiny" data-m-down="${i}" type="button" ${i === editorModules.length - 1 ? "disabled" : ""}>下移</button>
                  <button class="btn tiny danger" data-m-del="${i}" type="button">删除</button>
                </div>
              </div>
              <textarea data-m-content rows="7" spellcheck="false">${esc(m.content)}</textarea>
            </div>`
          )
          .join("")}
      </div>
      <div class="row" style="justify-content:flex-end;margin-top:14px">
        <button class="btn primary" id="reSaveBtn" type="button">保存角色</button>
      </div>
    </section>
  `;

  $("#reAddMod").addEventListener("click", () => {
    collectModulesFromDom();
    editorModules.push({ title: `模块 ${editorModules.length + 1}`, content: "" });
    renderModulesEditor();
  });
  $$("[data-m-up]", body).forEach((b) =>
    b.addEventListener("click", () => {
      collectModulesFromDom();
      const idx = Number(b.dataset.mUp);
      if (idx <= 0) return;
      const [item] = editorModules.splice(idx, 1);
      editorModules.splice(idx - 1, 0, item);
      renderModulesEditor();
    })
  );
  $$("[data-m-down]", body).forEach((b) =>
    b.addEventListener("click", () => {
      collectModulesFromDom();
      const idx = Number(b.dataset.mDown);
      if (idx >= editorModules.length - 1) return;
      const [item] = editorModules.splice(idx, 1);
      editorModules.splice(idx + 1, 0, item);
      renderModulesEditor();
    })
  );
  $$("[data-m-del]", body).forEach((b) =>
    b.addEventListener("click", () => {
      collectModulesFromDom();
      editorModules.splice(Number(b.dataset.mDel), 1);
      renderModulesEditor();
    })
  );
  $("#reSaveBtn").addEventListener("click", async () => {
    collectModulesFromDom();
    const name = $("#reName").value.trim();
    const bot_name = $("#reBotName").value.trim();
    const description = $("#reDesc").value.trim();
    const modules = editorModules
      .map((m) => ({ title: m.title.trim(), content: m.content.trim() }))
      .filter((m) => m.content);
    if (!name) return toast("角色名不能为空", true);
    if (!modules.length) return toast("至少保留一个带内容的提示词模块", true);
    try {
      if (editingRoleId > 0) {
        await api(`/api/admin/roles/${editingRoleId}`, {
          method: "PUT",
          body: { name, bot_name, description, modules },
        });
        editingRoleMeta = { ...editingRoleMeta, name, bot_name, description };
        toast("角色已保存，下一轮生效");
      } else {
        const res = await api("/api/admin/roles", {
          method: "POST",
          body: { name, bot_name, description, modules },
        });
        toast("角色已创建，可继续配置生活档案");
        const createdId = res.role?.id || 0;
        if (createdId) {
          await openRoleEditor(createdId, "life");
          return;
        }
      }
      await store.loadUsers();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

/* ---------------- Role Life Archive (School / Canteen / Courses) ---------------- */

async function loadAndRenderRoleLife() {
  const body = $("#roleEditorBody");
  body.innerHTML = `<div class="card"><p class="hint">加载校园生活档案与课表…</p></div>`;
  try {
    lifeCache = await api(`/api/admin/roles/${editingRoleId}/life`);
    renderRoleLifeBody();
  } catch (err) {
    body.innerHTML = `<div class="card"><p class="error">${esc(err.message)}</p></div>`;
  }
}

function openPlaceModal(place) {
  const editing = Boolean(place);
  const cats = lifeCache?.categories || {};
  openModal(`
    <h2 style="margin-top:0">${editing ? "编辑校园/周边地点" : "新增地点与菜品档案"}</h2>
    <form id="rolePlaceForm" style="margin-top:10px">
      <div class="create-grid">
        <label class="field"><span>分类</span>
          <select name="category">
            ${Object.entries(cats).map(([k, l]) => `<option value="${k}" ${(place?.category || "canteen") === k ? "selected" : ""}>${esc(l)}</option>`).join("")}
          </select>
        </label>
        <label class="field"><span>简称（日常口头叫法）</span>
          <input type="text" name="short_name" value="${esc(place?.short_name || "")}" placeholder="例如：新四 / 楼上楼 / 教三">
        </label>
        <label class="field full"><span>正式名称</span>
          <input type="text" name="name" required value="${esc(place?.name || "")}" placeholder="例如：综合食堂四层 · 清真餐厅">
        </label>
        <label class="field"><span>方位 / 步行距离</span>
          <input type="text" name="location_hint" value="${esc(place?.location_hint || "")}">
        </label>
        <label class="field"><span>开放 / 供餐时间</span>
          <input type="text" name="open_hours" value="${esc(place?.open_hours || "")}" placeholder="11:00-13:30, 17:00-20:00">
        </label>
        <label class="field full"><span>具体菜品 / 档口 / 设施（逗号或换行分隔）</span>
          <textarea name="items" rows="4" placeholder="麻辣香锅&#10;大盘鸡&#10;水煮牛三样">${esc((place?.items || []).join("\n"))}</textarea>
        </label>
        <label class="field"><span>标签（逗号分隔）</span>
          <input type="text" name="tags" value="${esc(place?.tags || "")}" placeholder="早餐,招牌,排队">
        </label>
        <label class="field full"><span>角色个人印象 / 习惯备注</span>
          <textarea name="notes" rows="2">${esc(place?.notes || "")}</textarea>
        </label>
      </div>
      <div class="row" style="margin-top:14px"><button class="btn primary" type="submit">保存地点</button></div>
    </form>
  `);
  $("#rolePlaceForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const items = String(f.get("items") || "")
      .split(/[\n,，]+/)
      .map((s) => s.trim())
      .filter(Boolean);
    const body = {
      category: f.get("category"),
      name: f.get("name"),
      short_name: f.get("short_name"),
      location_hint: f.get("location_hint"),
      open_hours: f.get("open_hours"),
      items,
      tags: f.get("tags"),
      notes: f.get("notes"),
    };
    try {
      await api(
        editing
          ? `/api/admin/roles/${editingRoleId}/life/places/${place.id}`
          : `/api/admin/roles/${editingRoleId}/life/places`,
        { method: editing ? "PUT" : "POST", body }
      );
      toast("地点档案已保存");
      closeModal();
      await loadAndRenderRoleLife();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function openCourseModal(course) {
  const editing = Boolean(course);
  openModal(`
    <h2 style="margin-top:0">${editing ? "编辑固定课程/习惯" : "新增固定课程 / 组会 / 周期习惯"}</h2>
    <p class="sync-meta">北邮常规节次：1-2节 08:00-09:35｜3-4节 09:50-11:25｜6-7节 13:00-14:35｜8-9节 14:45-16:25｜10-11节 16:35-18:10｜晚课 18:30-20:55</p>
    <form id="roleCourseForm" style="margin-top:10px">
      <div class="create-grid">
        <label class="field full"><span>名称</span>
          <input type="text" name="name" required value="${esc(course?.name || "")}" placeholder="例如：人工智能安全前沿研讨 / 课题组例会">
        </label>
        <label class="field"><span>类型</span>
          <select name="kind">${Object.entries(COURSE_KINDS).map(([k, l]) => `<option value="${k}" ${(course?.kind || "course") === k ? "selected" : ""}>${l}</option>`).join("")}</select>
        </label>
        <label class="field"><span>星期几</span>
          <select name="weekday">${WEEKDAYS.map((w, i) => `<option value="${i}" ${Number(course?.weekday ?? 0) === i ? "selected" : ""}>${w}</option>`).join("")}</select>
        </label>
        <label class="field"><span>开始时间</span><input type="time" name="start_time" required value="${esc(course?.start_time || "09:50")}"></label>
        <label class="field"><span>结束时间</span><input type="time" name="end_time" required value="${esc(course?.end_time || "11:25")}"></label>
        <label class="field"><span>教室 / 地点</span><input type="text" name="location" value="${esc(course?.location || "")}" placeholder="教三楼 335 教室"></label>
        <label class="field"><span>可打断度</span>
          <select name="interruptibility">${INTERRUPT_OPTS.map(([k, l]) => `<option value="${k}" ${(course?.interruptibility || "low") === k ? "selected" : ""}>${l}</option>`).join("")}</select>
        </label>
        <label class="field full"><span>备注说明</span><input type="text" name="teacher_or_note" value="${esc(course?.teacher_or_note || "")}"></label>
      </div>
      <div class="row" style="margin-top:14px"><button class="btn primary" type="submit">保存</button></div>
    </form>
  `);
  $("#roleCourseForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const body = {
      name: f.get("name"),
      kind: f.get("kind"),
      weekday: Number(f.get("weekday") || 0),
      start_time: f.get("start_time"),
      end_time: f.get("end_time"),
      location: f.get("location"),
      interruptibility: f.get("interruptibility"),
      teacher_or_note: f.get("teacher_or_note"),
    };
    try {
      await api(
        editing
          ? `/api/admin/roles/${editingRoleId}/life/courses/${course.id}`
          : `/api/admin/roles/${editingRoleId}/life/courses`,
        { method: editing ? "PUT" : "POST", body }
      );
      toast("周课表已保存");
      closeModal();
      await loadAndRenderRoleLife();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function renderRoleLifeBody() {
  const body = $("#roleEditorBody");
  const prof = lifeCache.profile || {};
  const sp = prof.sleep_profile || {};
  const places = lifeCache.places || [];
  const courses = lifeCache.courses || [];
  const cats = lifeCache.categories || {};

  const filteredPlaces = placeFilterCat
    ? places.filter((p) => p.category === placeFilterCat)
    : places;

  const weekCols = WEEKDAYS.map((dayName, idx) => {
    const dayItems = courses.filter((c) => Number(c.weekday) === idx);
    return `
      <div class="week-day-col">
        <h4>${dayName}（${dayItems.length}）</h4>
        <div class="stack-sm">
          ${
            dayItems.length
              ? dayItems
                  .map(
                    (c) => `
                    <div class="list-item" style="padding:9px 10px">
                      <div class="row between" style="gap:6px">
                        <strong style="font-size:13px">${esc(c.name)}</strong>
                        <span class="badge">${esc(COURSE_KINDS[c.kind] || c.kind)}</span>
                      </div>
                      <div class="hint mono" style="margin-top:2px">${esc(c.start_time)}–${esc(c.end_time)}</div>
                      ${c.location ? `<div class="timeline-place">📍 ${esc(c.location)}</div>` : ""}
                      ${c.teacher_or_note ? `<div class="hint" style="margin-top:2px">${esc(c.teacher_or_note)}</div>` : ""}
                      <div class="row" style="gap:5px;margin-top:6px">
                        <button class="btn tiny" data-c-edit="${c.id}" type="button">编辑</button>
                        <button class="btn tiny danger" data-c-del="${c.id}" type="button">删</button>
                      </div>
                    </div>`
                  )
                  .join("")
              : `<p class="hint">无固定排课</p>`
          }
        </div>
      </div>`;
  }).join("");

  body.innerHTML = `
    <section class="card">
      <div class="row between wrap" style="margin-bottom:12px">
        <div>
          <h2>学校背景与拟真作息基准</h2>
          <p class="hint">这份静态档案归属该角色，所有绑定该角色的用户共用同一所学校、食堂与固定课表，但各自日程独立推进</p>
        </div>
        <div class="row wrap" style="gap:8px">
          <button class="btn small" id="rlPresetBupt" type="button">一键导入北邮（西土城）预设</button>
          <button class="btn small danger ghost" id="rlPresetBuptReset" type="button">覆盖重置北邮预设</button>
        </div>
      </div>

      <form id="rlProfileForm">
        <div class="settings-grid">
          <label class="field"><span>学校名称</span><input name="school_name" value="${esc(prof.school_name || "")}" placeholder="北京邮电大学"></label>
          <label class="field"><span>校区</span><input name="campus" value="${esc(prof.campus || "")}" placeholder="西土城路校区（校本部）"></label>
          <label class="field"><span>学院</span><input name="college" value="${esc(prof.college || "")}" placeholder="计算机学院"></label>
          <label class="field"><span>年级与专业方向</span><input name="major_grade" value="${esc(prof.major_grade || "")}" placeholder="研二 · 大模型安全方向"></label>
          <label class="field"><span>常住宿舍</span><input name="dorm_name" value="${esc(prof.dorm_name || "")}" placeholder="学十公寓"></label>
          <label class="field"><span>科研工位 / 实验室</span><input name="lab_name" value="${esc(prof.lab_name || "")}" placeholder="教三楼 7 层实验室"></label>
          <label class="field full"><span>地址 / 城市</span><input name="city" value="${esc(prof.city || "")}" placeholder="北京市海淀区西土城路 10 号"></label>
          <label class="field full"><span>日常通勤与生活习惯说明</span><textarea name="habits_summary" rows="3">${esc(prof.habits_summary || "")}</textarea></label>
        </div>

        <h3 style="margin:16px 0 8px">拟真作息与随机睡眠参数</h3>
        <div class="settings-grid">
          <label class="field"><span>工作日基准起床</span><input type="time" name="weekday_wakeup" value="${esc(sp.weekday_wakeup || "07:50")}"></label>
          <label class="field"><span>工作日基准入睡</span><input type="time" name="weekday_bedtime" value="${esc(sp.weekday_bedtime || "23:30")}"></label>
          <label class="field"><span>周末基准起床</span><input type="time" name="weekend_wakeup" value="${esc(sp.weekend_wakeup || "09:15")}"></label>
          <label class="field"><span>周末基准入睡</span><input type="time" name="weekend_bedtime" value="${esc(sp.weekend_bedtime || "00:30")}"></label>
          <label class="field"><span>晚睡/熬夜概率 (0-0.95)</span><input type="number" step="0.02" min="0" max="0.95" name="late_sleep_prob" value="${esc(sp.late_sleep_prob ?? 0.28)}"></label>
          <label class="field"><span>半夜醒来概率 (0-0.95)</span><input type="number" step="0.02" min="0" max="0.95" name="night_wake_prob" value="${esc(sp.night_wake_prob ?? 0.16)}"></label>
          <label class="field"><span>早醒概率 (0-0.95)</span><input type="number" step="0.02" min="0" max="0.95" name="early_wake_prob" value="${esc(sp.early_wake_prob ?? 0.22)}"></label>
          <label class="field"><span>赖床概率 (0-0.95)</span><input type="number" step="0.02" min="0" max="0.95" name="oversleep_prob" value="${esc(sp.oversleep_prob ?? 0.2)}"></label>
          <label class="field"><span>午休概率 (0-0.95)</span><input type="number" step="0.02" min="0" max="0.95" name="nap_prob" value="${esc(sp.nap_prob ?? 0.35)}"></label>
        </div>

        <div class="row" style="justify-content:flex-end;margin-top:14px">
          <button class="btn primary" type="submit">保存基础档案与作息</button>
        </div>
      </form>
    </section>

    <section class="card">
      <div class="row between wrap" style="margin-bottom:10px">
        <div>
          <h2>校园地点与餐饮档案（${places.length} 处）</h2>
          <p class="hint">模型在回答吃了什么、在哪吃饭、去哪自习之前可通过 lookup_life_profile 查这里的真实档口与建筑</p>
        </div>
        <button class="btn small primary" id="rlAddPlace" type="button">+ 新增地点</button>
      </div>
      <div class="subtabs" id="rlPlaceCats">
        <button type="button" data-pcat="" class="${placeFilterCat === "" ? "active" : ""}">全部 (${places.length})</button>
        ${Object.entries(cats)
          .map(([k, l]) => {
            const cnt = places.filter((p) => p.category === k).length;
            return `<button type="button" data-pcat="${k}" class="${placeFilterCat === k ? "active" : ""}">${esc(l)} (${cnt})</button>`;
          })
          .join("")}
      </div>
      <div class="place-grid">
        ${
          filteredPlaces.length
            ? filteredPlaces
                .map(
                  (p) => `
                  <div class="place-card">
                    <div class="row between" style="gap:6px">
                      <strong>${esc(p.name)}</strong>
                      <span class="badge accent">${esc(p.category_label || p.category)}</span>
                    </div>
                    ${p.location_hint ? `<div class="hint">📍 ${esc(p.location_hint)}</div>` : ""}
                    ${p.open_hours ? `<div class="hint">🕒 ${esc(p.open_hours)}</div>` : ""}
                    ${
                      (p.items || []).length
                        ? `<div class="place-items">${p.items.map((d) => `<span class="dish-chip">${esc(d)}</span>`).join("")}</div>`
                        : ""
                    }
                    ${p.notes ? `<div class="sync-meta" style="margin-top:2px">${esc(p.notes)}</div>` : ""}
                    <div class="row" style="gap:6px;margin-top:auto;padding-top:6px">
                      <button class="btn tiny" data-p-edit="${p.id}" type="button">编辑</button>
                      <button class="btn tiny danger" data-p-del="${p.id}" type="button">删除</button>
                    </div>
                  </div>`
                )
                .join("")
            : `<p class="hint">该分类下暂无地点，可点击右上角新增或一键导入北邮预设。</p>`
        }
      </div>
    </section>

    <section class="card">
      <div class="row between wrap" style="margin-bottom:10px">
        <div>
          <h2>固定周课表与周期习惯（${courses.length} 项）</h2>
          <p class="hint">每日生成日程时优先锁定这些课程与组会；严格遵循北邮 1–14 节作息表</p>
        </div>
        <button class="btn small primary" id="rlAddCourse" type="button">+ 新增课程/习惯</button>
      </div>
      <div class="week-grid">${weekCols}</div>
    </section>
  `;

  $("#rlProfileForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const body = {
      school_name: f.get("school_name"),
      campus: f.get("campus"),
      college: f.get("college"),
      major_grade: f.get("major_grade"),
      dorm_name: f.get("dorm_name"),
      lab_name: f.get("lab_name"),
      city: f.get("city"),
      habits_summary: f.get("habits_summary"),
      sleep_profile: {
        weekday_wakeup: f.get("weekday_wakeup"),
        weekday_bedtime: f.get("weekday_bedtime"),
        weekend_wakeup: f.get("weekend_wakeup"),
        weekend_bedtime: f.get("weekend_bedtime"),
        late_sleep_prob: Number(f.get("late_sleep_prob")),
        night_wake_prob: Number(f.get("night_wake_prob")),
        early_wake_prob: Number(f.get("early_wake_prob")),
        oversleep_prob: Number(f.get("oversleep_prob")),
        nap_prob: Number(f.get("nap_prob")),
      },
    };
    try {
      lifeCache = await api(`/api/admin/roles/${editingRoleId}/life`, {
        method: "PUT",
        body,
      });
      toast("角色生活档案与作息基准已保存");
      renderRoleLifeBody();
    } catch (err) {
      toast(err.message, true);
    }
  });

  $("#rlPresetBupt").addEventListener("click", async () => {
    try {
      const res = await api(`/api/admin/roles/${editingRoleId}/life/preset/bupt`, {
        method: "POST",
        body: { overwrite: false },
      });
      toast(`已导入北邮预设（新增地点 ${res.places_inserted}、课程 ${res.courses_inserted}）`);
      lifeCache = res.life;
      renderRoleLifeBody();
    } catch (err) {
      toast(err.message, true);
    }
  });

  $("#rlPresetBuptReset").addEventListener("click", async () => {
    if (!confirm("将清空此角色当前的地点与周课表并重装北京邮电大学（西土城校区）完整预设，确定？")) return;
    try {
      const res = await api(`/api/admin/roles/${editingRoleId}/life/preset/bupt`, {
        method: "POST",
        body: { overwrite: true },
      });
      toast("已重置为北京邮电大学（西土城）预设");
      lifeCache = res.life;
      renderRoleLifeBody();
    } catch (err) {
      toast(err.message, true);
    }
  });

  $$("#rlPlaceCats button[data-pcat]", body).forEach((btn) =>
    btn.addEventListener("click", () => {
      placeFilterCat = btn.dataset.pcat || "";
      renderRoleLifeBody();
    })
  );
  $("#rlAddPlace").addEventListener("click", () => openPlaceModal(null));
  $$("[data-p-edit]", body).forEach((b) =>
    b.addEventListener("click", () => {
      const p = places.find((x) => String(x.id) === b.dataset.pEdit);
      if (p) openPlaceModal(p);
    })
  );
  $$("[data-p-del]", body).forEach((b) =>
    b.addEventListener("click", async () => {
      if (!confirm("删除这个地点档案？")) return;
      try {
        await api(`/api/admin/roles/${editingRoleId}/life/places/${b.dataset.pDel}`, { method: "DELETE" });
        toast("已删除");
        await loadAndRenderRoleLife();
      } catch (err) {
        toast(err.message, true);
      }
    })
  );

  $("#rlAddCourse").addEventListener("click", () => openCourseModal(null));
  $$("[data-c-edit]", body).forEach((b) =>
    b.addEventListener("click", () => {
      const c = courses.find((x) => String(x.id) === b.dataset.cEdit);
      if (c) openCourseModal(c);
    })
  );
  $$("[data-c-del]", body).forEach((b) =>
    b.addEventListener("click", async () => {
      if (!confirm("删除这条固定课程/习惯？")) return;
      try {
        await api(`/api/admin/roles/${editingRoleId}/life/courses/${b.dataset.cDel}`, { method: "DELETE" });
        toast("已删除");
        await loadAndRenderRoleLife();
      } catch (err) {
        toast(err.message, true);
      }
    })
  );
}

export async function loadRolesPage() {
  if (!bound) bound = true;
  await renderRolesList();
}
