import { api } from "../api.js";
import { store } from "../store.js";
import { $, $$, closeModal, esc, meterHtml, openModal, toast } from "../ui.js";

const ACTIVITY_OPTIONS = [
  ["research", "科研/跑实验"],
  ["study", "自习/读论文"],
  ["class", "上课/研讨课"],
  ["meeting", "开组会/讨论"],
  ["meal", "吃饭"],
  ["leisure", "休闲放松"],
  ["exercise", "运动锻炼"],
  ["nap", "午休小憩"],
  ["sleep", "睡觉"],
  ["wake_routine", "起床洗漱"],
  ["commute", "在路上"],
  ["chores", "日常杂事"],
];

const SLEEP_OPTIONS = [
  ["awake", "清醒"],
  ["drowsy", "犯困准备睡"],
  ["sleeping", "熟睡中"],
  ["night_awake", "半夜短暂醒了"],
  ["waking_up", "刚醒有点迷糊"],
];

const STATUS_BADGE = {
  planned: ["计划中", ""],
  active: ["进行中", "accent"],
  done: ["已完成", "ok"],
  skipped: ["已跳过", "warn"],
};

let lastSnapshot = null;
let bound = false;

export function openStatusOverrideModal(userId, currentStatus, onSaved) {
  const st = currentStatus || {};
  openModal(`
    <h2 style="margin-top:0">切换此刻真实状态</h2>
    <p class="sync-meta">切换后会立刻同步到她的上下文和今日足迹，在持续时间内不会被日程表自动覆盖。</p>
    <form id="lifeStatusForm" style="margin-top:12px">
      <div class="create-grid">
        <label class="field full"><span>正在做什么</span>
          <input type="text" name="activity" required value="${esc(st.activity || "")}" placeholder="例如：去新四吃麻辣香锅 / 在教三楼写代码">
        </label>
        <label class="field"><span>活动类别</span>
          <select name="activity_type">
            ${ACTIVITY_OPTIONS.map(([k, l]) => `<option value="${k}" ${st.activity_type === k ? "selected" : ""}>${l}</option>`).join("")}
          </select>
        </label>
        <label class="field"><span>清醒 / 睡眠态</span>
          <select name="sleep_state">
            ${SLEEP_OPTIONS.map(([k, l]) => `<option value="${k}" ${(st.sleep_state || "awake") === k ? "selected" : ""}>${l}</option>`).join("")}
          </select>
        </label>
        <label class="field"><span>真实地点</span>
          <input type="text" name="place_name" value="${esc(st.place_name || "")}" placeholder="例如：综合食堂四层 · 清真餐厅">
        </label>
        <label class="field"><span>预计持续（分钟）</span>
          <input type="number" name="duration_minutes" min="5" max="600" value="45">
        </label>
        <label class="field full"><span>细节补充（可选）</span>
          <input type="text" name="detail" value="${esc(st.detail || "")}" placeholder="例如：点了微辣牛肉加藕片，排队十来分钟">
        </label>
      </div>
      <div class="row wrap" style="margin-top:16px">
        <button class="btn primary" type="submit">保存状态</button>
        <button class="btn ghost" id="lifeStatusRestoreAuto" type="button">恢复按日程自动推进</button>
      </div>
    </form>
  `);
  $("#lifeStatusForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    try {
      await api(`/api/admin/users/${userId}/life/status`, {
        method: "PUT",
        body: {
          activity: form.get("activity"),
          activity_type: form.get("activity_type"),
          sleep_state: form.get("sleep_state"),
          place_name: form.get("place_name"),
          detail: form.get("detail"),
          duration_minutes: Number(form.get("duration_minutes") || 45),
        },
      });
      toast("此刻状态已更新");
      closeModal();
      if (onSaved) await onSaved();
    } catch (err) {
      toast(err.message, true);
    }
  });
  $("#lifeStatusRestoreAuto").addEventListener("click", async () => {
    try {
      await api(`/api/admin/users/${userId}/life/status`, {
        method: "PUT",
        body: { auto: true },
      });
      toast("已恢复按日程自动推进");
      closeModal();
      if (onSaved) await onSaved();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function openScheduleItemModal(userId, item, onSaved) {
  const editing = Boolean(item);
  openModal(`
    <h2 style="margin-top:0">${editing ? "编辑日程项" : "新增今日日程"}</h2>
    <form id="lifeItemForm" style="margin-top:12px">
      <div class="create-grid">
        <label class="field full"><span>事项标题</span>
          <input type="text" name="title" required value="${esc(item?.title || "")}" placeholder="例如：去楼上楼吃北邮凉面">
        </label>
        <label class="field"><span>开始时间</span>
          <input type="time" name="start_time" required value="${esc(item?.start_time || "12:00")}">
        </label>
        <label class="field"><span>结束时间</span>
          <input type="time" name="end_time" required value="${esc(item?.end_time || "12:45")}">
        </label>
        <label class="field"><span>活动类别</span>
          <select name="activity_type">
            ${ACTIVITY_OPTIONS.map(([k, l]) => `<option value="${k}" ${(item?.activity_type || "leisure") === k ? "selected" : ""}>${l}</option>`).join("")}
          </select>
        </label>
        <label class="field"><span>状态</span>
          <select name="status">
            ${Object.entries(STATUS_BADGE).map(([k, [l]]) => `<option value="${k}" ${(item?.status || "planned") === k ? "selected" : ""}>${l}</option>`).join("")}
          </select>
        </label>
        <label class="field full"><span>地点</span>
          <input type="text" name="place_name" value="${esc(item?.place_name || "")}" placeholder="例如：教三楼 7 层实验室">
        </label>
        <label class="field full"><span>细节 / 菜品 / 备注</span>
          <textarea name="detail" rows="2">${esc(item?.detail || "")}</textarea>
        </label>
      </div>
      <div class="row wrap" style="margin-top:16px">
        <button class="btn primary" type="submit">保存</button>
      </div>
    </form>
  `);
  $("#lifeItemForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const body = {
      title: form.get("title"),
      start_time: form.get("start_time"),
      end_time: form.get("end_time"),
      activity_type: form.get("activity_type"),
      status: form.get("status"),
      place_name: form.get("place_name"),
      detail: form.get("detail"),
    };
    try {
      if (editing) {
        await api(`/api/admin/users/${userId}/life/schedule/items/${item.id}`, {
          method: "PUT",
          body,
        });
      } else {
        await api(`/api/admin/users/${userId}/life/schedule/items`, {
          method: "POST",
          body,
        });
      }
      toast("日程已保存");
      closeModal();
      if (onSaved) await onSaved();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function openAddLogModal(userId, onSaved) {
  openModal(`
    <h2 style="margin-top:0">补记一条今日客观足迹</h2>
    <p class="sync-meta">足迹会直接注入上下文的 [今日足迹与日程]，作为她真实做过这件事的依据。</p>
    <form id="lifeLogForm" style="margin-top:12px">
      <div class="create-grid">
        <label class="field full"><span>发生了什么</span>
          <input type="text" name="summary" required placeholder="例如：在老食堂三层吃了北邮凉面配鸭馅饼">
        </label>
        <label class="field full"><span>地点（可选）</span>
          <input type="text" name="place_name" placeholder="例如：老食堂三层 · 楼上楼餐厅">
        </label>
      </div>
      <div class="row wrap" style="margin-top:14px">
        <button class="btn primary" type="submit">写入足迹</button>
      </div>
    </form>
  `);
  $("#lifeLogForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    try {
      await api(`/api/admin/users/${userId}/life/logs`, {
        method: "POST",
        body: {
          summary: form.get("summary"),
          place_name: form.get("place_name"),
        },
      });
      toast("已写入今日足迹");
      closeModal();
      if (onSaved) await onSaved();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function renderLifePage(userId, snap) {
  lastSnapshot = snap;
  const root = $("#lifeContent");
  const st = snap.status || {};
  const att = snap.attention || {};
  const sched = snap.schedule || {};
  const prof = snap.profile_summary;
  const ev = sched.sleep_events || {};
  const items = snap.items || [];
  const logs = snap.logs || [];
  const isSleep = st.sleep_state === "sleeping";

  const sleepBadgeCls = isSleep
    ? "sleep"
    : st.sleep_state === "awake"
      ? "ok"
      : "warn";
  const expText = st.expected_end_at
    ? new Date(Number(st.expected_end_at) * 1000).toLocaleTimeString([], {
        hour: "2-digit",
        minute: "2-digit",
      })
    : "未定";

  const sleepLines = [
    `<div class="stat-line"><span>今日起床</span><span>${esc(sched.wake_time || "—")}${ev.wake_shift_mins ? ` (${ev.wake_shift_mins > 0 ? "+" : ""}${ev.wake_shift_mins}分)` : ""}</span></div>`,
    `<div class="stat-line"><span>计划入睡</span><span>${esc(sched.planned_bedtime || "—")}${ev.late_sleep_mins > 15 ? ` (晚睡 +${ev.late_sleep_mins}分)` : ""}</span></div>`,
    `<div class="stat-line"><span>半夜短暂醒</span><span>${ev.night_wake ? `${esc(ev.night_wake.start)}–${esc(ev.night_wake.end)}` : "无"}</span></div>`,
    `<div class="stat-line"><span>午休安排</span><span>${ev.nap_planned ? "有" : "无"}</span></div>`,
  ];
  if (ev.chat_extended_mins) {
    sleepLines.push(`<div class="stat-line"><span>深夜聊天顺延</span><span>+${ev.chat_extended_mins} 分钟</span></div>`);
  }

  const timelineHtml = items.length
    ? items
        .map((it) => {
          const [sLabel, sCls] = STATUS_BADGE[it.status] || [it.status, ""];
          const rowCls =
            it.status === "active"
              ? "is-active"
              : it.status === "done"
                ? "is-done"
                : it.status === "skipped"
                  ? "is-skipped"
                  : "";
          return `
            <div class="timeline-item ${rowCls}">
              <div class="timeline-time">${esc(it.start_time)}–${esc(it.end_time)}</div>
              <div>
                <div class="row wrap" style="gap:6px">
                  <span class="timeline-title">${esc(it.title)}</span>
                  <span class="badge ${sCls}">${esc(sLabel)}</span>
                  <span class="badge">${esc(it.activity_label || it.activity_type)}</span>
                  ${it.source === "weekly_template" ? '<span class="badge info">固定课表</span>' : ""}
                </div>
                ${it.place_name ? `<div class="timeline-place">📍 ${esc(it.place_name)}</div>` : ""}
                ${it.detail ? `<div class="timeline-detail">${esc(it.detail)}</div>` : ""}
              </div>
              <div class="memory-actions">
                ${it.status !== "done" ? `<button class="btn tiny" data-item-done="${it.id}" type="button">完成</button>` : ""}
                ${it.status !== "skipped" && it.status !== "done" ? `<button class="btn tiny" data-item-skip="${it.id}" type="button">跳过</button>` : ""}
                <button class="btn tiny" data-item-edit="${it.id}" type="button">编辑</button>
                <button class="btn tiny danger" data-item-del="${it.id}" type="button">删</button>
              </div>
            </div>`;
        })
        .join("")
    : `<p class="hint">今天还没有日程项，点上方「重排今日日程」自动生成。</p>`;

  const logsHtml = logs.length
    ? logs
        .map(
          (lg) => `
          <div class="footprint-item">
            <span class="footprint-time">${esc(lg.time_str)}</span>
            <div style="flex:1">
              <div style="font-size:13px;font-weight:500">${esc(lg.summary)}</div>
              ${lg.place_name ? `<div class="hint">📍 ${esc(lg.place_name)}</div>` : ""}
            </div>
          </div>`
        )
        .join("")
    : `<p class="hint">今天还没有沉淀足迹；日程项结束、模型调用外部工具或切换状态时会自动写入。</p>`;

  root.innerHTML = `
    <section class="life-hero ${isSleep ? "is-sleeping" : ""}">
      <div style="flex:1 1 320px">
        <div class="row wrap" style="gap:6px">
          <span class="badge ${sleepBadgeCls}">${esc(st.sleep_state_label || "清醒")}</span>
          <span class="badge accent">${esc(st.activity_label || st.activity_type)}</span>
          <span class="badge">${esc(snap.day_date)}</span>
          ${st.is_override ? '<span class="badge warn">临时覆盖态</span>' : '<span class="badge">随日程自动推进</span>'}
        </div>
        <div class="life-hero-title">${esc(st.activity || "暂时空闲")}</div>
        <div class="sync-meta">
          ${st.place_name ? `📍 ${esc(st.place_name)} · ` : ""}已持续约 ${att.elapsed_minutes || 0} 分钟 · 预计到 ${esc(expText)}
        </div>
        ${st.detail ? `<p class="memory-text" style="margin:6px 0 0">${esc(st.detail)}</p>` : ""}
        ${
          prof
            ? `<p class="hint" style="margin-top:8px">校园背景：${esc(prof.school_name)} · ${esc(prof.campus)} · ${esc(prof.major_grade)}（宿舍 ${esc(prof.dorm_name)} / 实验室 ${esc(prof.lab_name)}）</p>`
            : `<p class="hint" style="margin-top:8px">当前用户绑定的角色尚未配置校园生活档案，可在 <a href="#/roles" style="color:var(--accent-ink);text-decoration:underline">角色与生活档案</a> 一键导入北邮（西土城）预设。</p>`
        }
      </div>
      <div class="row wrap" style="gap:8px">
        ${st.is_override ? '<button class="btn small" id="lifeClearOverride" type="button">恢复自动推进</button>' : ""}
        <button class="btn small primary" id="lifeHeroSwitch" type="button">修改此刻状态</button>
      </div>
    </section>

    <div class="grid-2">
      <section class="card stack-sm">
        <div class="row between">
          <h2>情绪驱动注意力</h2>
          <span class="badge accent">${esc(att.attention_label || "—")} · ${esc(att.interruptibility_label || "")}</span>
        </div>
        ${meterHtml("手头专注度（Focus）", att.focus, 100, "info")}
        ${meterHtml("社交精力（Social Bandwidth）", att.social_bandwidth, 100, "ok")}
        ${meterHtml("可打断度（Interruptibility）", att.interruptibility_score, 100, isSleep ? "sleep" : "")}
        ${(att.factors || []).length ? `<div class="row wrap" style="gap:6px">${att.factors.map((f) => `<span class="badge">${esc(f)}</span>`).join("")}</div>` : ""}
        <p class="sync-meta"><strong>软驱动提示：</strong>${esc(att.guidance || "")}</p>
      </section>

      <section class="card">
        <div class="row between" style="margin-bottom:8px">
          <h2>今日拟真作息与主线</h2>
          <span class="badge">${sched.generated_by === "llm" ? "模型润色" : "规则生成"}</span>
        </div>
        ${sleepLines.join("")}
        ${sched.day_theme ? `<p class="sync-meta" style="margin-top:10px"><b>今日主线：</b>${esc(sched.day_theme)}</p>` : ""}
        ${ev.wake_note ? `<p class="hint" style="margin-top:4px">今早：${esc(ev.wake_note)}</p>` : ""}
        ${ev.late_reason ? `<p class="hint" style="margin-top:4px">晚睡倾向：${esc(ev.late_reason)}</p>` : ""}
        ${ev.night_wake?.reason ? `<p class="hint" style="margin-top:4px">半夜醒来：${esc(ev.night_wake.reason)}</p>` : ""}
      </section>
    </div>

    <div class="life-split">
      <section class="card">
        <div class="row between wrap">
          <div>
            <h2>今日时间轴（${items.length} 项）</h2>
            <p class="hint">时间推进会自动把过去项标为已完成并写入右侧足迹</p>
          </div>
          <div class="row wrap" style="gap:6px">
            <button class="btn small" id="lifeRegenLlm" type="button">模型润色重排</button>
            <button class="btn small primary" id="lifeAddItem" type="button">+ 新增日程</button>
          </div>
        </div>
        <div class="timeline">${timelineHtml}</div>
      </section>

      <section class="card">
        <div class="row between wrap" style="margin-bottom:10px">
          <div>
            <h2>今日客观足迹（${logs.length} 条）</h2>
            <p class="hint">回答“今天干了嘛/吃了什么”的唯一事实依据</p>
          </div>
          <button class="btn small" id="lifeAddLog" type="button">+ 补记足迹</button>
        </div>
        <div class="stack-sm">${logsHtml}</div>
      </section>
    </div>
  `;

  $("#lifeHeroSwitch")?.addEventListener("click", () =>
    openStatusOverrideModal(userId, st, () => {
      loadLifePage();
      store.refreshLiveBanner();
    })
  );
  $("#lifeClearOverride")?.addEventListener("click", async () => {
    try {
      await api(`/api/admin/users/${userId}/life/status`, {
        method: "PUT",
        body: { auto: true },
      });
      toast("已恢复随日程自动推进");
      await loadLifePage();
      store.refreshLiveBanner();
    } catch (err) {
      toast(err.message, true);
    }
  });
  $("#lifeAddItem")?.addEventListener("click", () =>
    openScheduleItemModal(userId, null, () => loadLifePage())
  );
  $("#lifeAddLog")?.addEventListener("click", () =>
    openAddLogModal(userId, () => loadLifePage())
  );
  $("#lifeRegenLlm")?.addEventListener("click", () => regenerateSchedule(userId, true));

  $$("[data-item-done]", root).forEach((btn) =>
    btn.addEventListener("click", async () => {
      try {
        await api(`/api/admin/users/${userId}/life/schedule/items/${btn.dataset.itemDone}`, {
          method: "PUT",
          body: { status: "done" },
        });
        toast("已标记完成并记入足迹");
        await loadLifePage();
      } catch (err) {
        toast(err.message, true);
      }
    })
  );
  $$("[data-item-skip]", root).forEach((btn) =>
    btn.addEventListener("click", async () => {
      try {
        await api(`/api/admin/users/${userId}/life/schedule/items/${btn.dataset.itemSkip}`, {
          method: "PUT",
          body: { status: "skipped" },
        });
        toast("已跳过该日程项");
        await loadLifePage();
      } catch (err) {
        toast(err.message, true);
      }
    })
  );
  $$("[data-item-edit]", root).forEach((btn) =>
    btn.addEventListener("click", () => {
      const target = items.find((i) => String(i.id) === btn.dataset.itemEdit);
      if (target) openScheduleItemModal(userId, target, () => loadLifePage());
    })
  );
  $$("[data-item-del]", root).forEach((btn) =>
    btn.addEventListener("click", async () => {
      if (!confirm("删除这条日程？")) return;
      try {
        await api(`/api/admin/users/${userId}/life/schedule/items/${btn.dataset.itemDel}`, {
          method: "DELETE",
        });
        toast("已删除");
        await loadLifePage();
      } catch (err) {
        toast(err.message, true);
      }
    })
  );
}

async function regenerateSchedule(userId, useLlm = false) {
  if (!confirm(useLlm ? "使用模型润色并重新生成今天的日程？" : "按角色校园档案和固定课表重新生成今天日程？")) return;
  try {
    await api(`/api/admin/users/${userId}/life/schedule/regenerate`, {
      method: "POST",
      body: { use_llm: useLlm, enable_random_sleep: true },
    });
    toast("今日日程已重新生成");
    await loadLifePage();
    store.refreshLiveBanner();
  } catch (err) {
    toast(err.message, true);
  }
}

function bindHeaderButtons() {
  if (bound) return;
  bound = true;
  $("#lifeRefresh")?.addEventListener("click", () => loadLifePage());
  $("#lifeRegenRule")?.addEventListener("click", () => {
    if (store.activeUserId) regenerateSchedule(store.activeUserId, false);
  });
  $("#lifeOverrideBtn")?.addEventListener("click", () => {
    if (store.activeUserId) {
      openStatusOverrideModal(store.activeUserId, lastSnapshot?.status, () => {
        loadLifePage();
        store.refreshLiveBanner();
      });
    }
  });
}

export async function loadLifePage() {
  bindHeaderButtons();
  const root = $("#lifeContent");
  const userId = store.activeUserId;
  if (!userId) {
    root.innerHTML = `<div class="card"><p class="hint">请先在左侧选择或添加一个用户。</p></div>`;
    return;
  }
  root.innerHTML = `<div class="card"><p class="hint">加载今日状态与日程…</p></div>`;
  try {
    const snap = await api(`/api/admin/users/${userId}/life`);
    renderLifePage(userId, snap);
  } catch (err) {
    root.innerHTML = `<div class="card"><p class="error">${esc(err.message)}</p></div>`;
  }
}
