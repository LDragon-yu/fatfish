import { api } from "../api.js";
import { store } from "../store.js";
import { $, $$, closeModal, datetimeLocalValue, esc, formatTs, openModal, toast } from "../ui.js";

const REL_LABELS = {
  intimacy: "亲密",
  trust: "信任",
  familiar: "熟悉",
  interest: "兴趣",
  reliance: "依赖",
  grudge: "不满",
};
const FACT_KIND_LABELS = {
  fact: "事实",
  preference: "偏好",
  event: "事件",
  impression: "印象",
  intention: "约定",
  procedural: "经验",
  emotion: "情绪",
};
const TOPIC_STATUS_LABELS = { open: "进行中", waiting: "等待", closed: "已结束" };
const THOUGHT_STATUS_LABELS = {
  pending: "待触发",
  processing: "处理中",
  done: "已完成",
  cancelled: "已取消",
};

let currentTab = "character";
let eventMinLevel = 1;
let extraEvents = [];
let hasMoreEvents = null;
let charCache = null;
let memCache = null;
let bound = false;

function virtueRowHtml(axis) {
  const value = Number(axis.value || 0);
  const active = value > 0 ? axis.virtue : value < 0 ? axis.sin : "中间";
  const desc = value > 0 ? axis.description : value < 0 ? axis.sin_description : "没有明显倾向";
  return `
    <div class="character-axis">
      <div class="character-axis-head">
        <strong>${esc(axis.virtue)} / ${esc(axis.sin)}</strong>
        <span class="badge ${value === 0 ? "" : "accent"}">${esc(active)} ${value > 0 ? "+" : ""}${value}</span>
      </div>
      <input type="range" min="-10" max="10" step="1" value="${value}" data-char-axis="${esc(axis.virtue)}">
      <p class="field-help">${esc(desc)}</p>
    </div>`;
}

function renderCharacterTab(userId, data) {
  charCache = data;
  const root = $("#mindContent");
  const virtue = data.virtue || { axes: [] };
  const mood = data.mood || {};
  const mbti = data.mbti || {};
  const tarot = data.tarot || {};
  const defs = data.definitions || {};
  const moodOptions = (defs.mood_tiers || [])
    .map((t) => `<option value="${t.value}" ${Number(mood.tier) === Number(t.value) ? "selected" : ""}>${esc(t.label)}</option>`)
    .join("");
  const specialOptions = (defs.mood_specials || [])
    .map((s) => `<option value="${esc(s.id)}">${esc(s.id)} · ${esc(s.hint || "")}</option>`)
    .join("");
  const activeSpecials = (mood.specials || [])
    .map((s) => `<span class="badge accent">${esc(s.id)}${s.cause ? ` · ${esc(s.cause)}` : ""} <button class="tiny-x" data-clear-special="${esc(s.id)}" type="button">×</button></span>`)
    .join(" ");
  const radar = mbti.radar_week || {};
  const radarRows = (defs.mbti_functions || [])
    .map((fn) => {
      const val = Math.round(Number(radar[fn.key] || 0));
      return `<div class="radar-row"><span>${esc(fn.key)}</span><div class="radar-track"><i style="width:${Math.max(2, Math.min(100, val))}%"></i></div><span>${val}</span></div>`;
    })
    .join("");
  const card = mbti.card || {};
  const cardRules = (card.speak || []).map((line) => `<li>${esc(line)}</li>`).join("");

  root.innerHTML = `
    <div class="stats-grid">
      <div class="stat-card">
        <h3>当前心情</h3>
        <div class="stat-line"><span>档位</span><span>${esc(mood.label || "平静")}（${Number(mood.tier ?? 3) + 1}/7）</span></div>
        ${activeSpecials ? `<div class="stat-line"><span>特殊情绪</span><span>${activeSpecials}</span></div>` : ""}
        <p class="sync-meta" style="margin-top:6px">${esc(mood.style || "")}</p>
      </div>
      <div class="stat-card">
        <h3>MBTI 实时推导</h3>
        <div class="stat-line"><span>当前型码</span><span>${esc(mbti.code || "—")}${mbti.shaky ? "（观察中）" : ""}</span></div>
        <div class="stat-line"><span>近 7 天</span><span>${esc(mbti.week_code || "—")}</span></div>
        <div class="stat-line"><span>此刻偏</span><span>${esc(mbti.now_code || "—")}</span></div>
        <p class="sync-meta" style="margin-top:6px">${esc(mbti.line || "")}</p>
      </div>
      <div class="stat-card">
        <h3>今日牌灵（调节情绪敏感度）</h3>
        <div class="stat-line"><span>牌</span><span>${esc(tarot.name || "未抽牌")}${tarot.orientation ? ` · ${esc(tarot.orientation)}` : ""}</span></div>
        <p class="sync-meta" style="margin-top:6px">${esc(tarot.today || tarot.title || "")}</p>
        <div class="row wrap" style="margin-top:8px;gap:6px">
          <button class="btn small" id="charTarotReroll" type="button">重新抽牌</button>
          <button class="btn small ghost" id="charTarotToggle" type="button">${tarot.enabled === false ? "启用牌灵" : "关闭牌灵"}</button>
          <button class="btn small danger ghost" id="charReset" type="button">重置人格</button>
        </div>
      </div>
    </div>

    <section class="card">
      <h2>心情微调与 MBTI 八维</h2>
      <div class="settings-grid" style="margin-top:10px">
        <label class="field"><span>手动设心情档</span><select id="charMoodTier">${moodOptions}</select></label>
        <label class="field"><span>起因</span><input id="charMoodCause" type="text" value="${esc(mood.cause || "")}" placeholder="例如：刚被夸了"></label>
        <label class="field"><span>叠加特殊情绪</span><select id="charMoodSpecial"><option value="">不添加</option>${specialOptions}</select></label>
      </div>
      <div class="row wrap" style="margin-top:10px">
        <button class="btn primary" id="charApplyMood" type="button">应用心情</button>
        <button class="btn ghost" id="charClearSpecials" type="button">清空特殊情绪</button>
      </div>
      <div class="radar-list" style="margin-top:16px">${radarRows}</div>
      ${cardRules ? `<p class="sync-meta" style="margin-top:10px">${esc(card.name || "")} 表达倾向：</p><ul style="margin:6px 0 0 18px;font-size:12.5px;color:var(--muted)">${cardRules}</ul>` : ""}
    </section>

    <section class="card">
      <div class="row between wrap">
        <div>
          <h2>性格十轴</h2>
          <p class="hint">负值偏宗罪端，正值偏美德端；会随对话事件缓慢演化并参与注意力与情绪敏感度计算</p>
        </div>
        <button class="btn small primary" id="charSaveVirtue" type="button">保存十轴</button>
      </div>
      <div class="character-axes">${(virtue.axes || []).map(virtueRowHtml).join("")}</div>
    </section>
  `;

  $("#charSaveVirtue").addEventListener("click", async () => {
    const axes = {};
    $$("[data-char-axis]", root).forEach((el) => {
      axes[el.dataset.charAxis] = Number(el.value);
    });
    try {
      const next = await api(`/api/admin/users/${userId}/character/virtue`, {
        method: "PUT",
        body: { axes },
      });
      toast("性格十轴已保存");
      renderCharacterTab(userId, next);
    } catch (err) {
      toast(err.message, true);
    }
  });
  $("#charApplyMood").addEventListener("click", async () => {
    try {
      const next = await api(`/api/admin/users/${userId}/character/mood`, {
        method: "PUT",
        body: {
          tier: Number($("#charMoodTier").value),
          cause: $("#charMoodCause").value,
          special: $("#charMoodSpecial").value,
        },
      });
      toast("心情已更新");
      renderCharacterTab(userId, next);
    } catch (err) {
      toast(err.message, true);
    }
  });
  $("#charClearSpecials").addEventListener("click", async () => {
    try {
      const next = await api(`/api/admin/users/${userId}/character/mood`, {
        method: "PUT",
        body: { clear_all: true },
      });
      toast("特殊情绪已清空");
      renderCharacterTab(userId, next);
    } catch (err) {
      toast(err.message, true);
    }
  });
  $$("[data-clear-special]", root).forEach((btn) =>
    btn.addEventListener("click", async () => {
      try {
        const next = await api(`/api/admin/users/${userId}/character/mood`, {
          method: "PUT",
          body: { clear_special: btn.dataset.clearSpecial },
        });
        renderCharacterTab(userId, next);
      } catch (err) {
        toast(err.message, true);
      }
    })
  );
  $("#charTarotReroll").addEventListener("click", async () => {
    try {
      const next = await api(`/api/admin/users/${userId}/character/tarot/reroll`, {
        method: "POST",
        body: {},
      });
      toast("已重新抽牌");
      renderCharacterTab(userId, next);
    } catch (err) {
      toast(err.message, true);
    }
  });
  $("#charTarotToggle").addEventListener("click", async () => {
    try {
      const next = await api(`/api/admin/users/${userId}/character/tarot`, {
        method: "PUT",
        body: { enabled: tarot.enabled === false },
      });
      renderCharacterTab(userId, next);
    } catch (err) {
      toast(err.message, true);
    }
  });
  $("#charReset").addEventListener("click", async () => {
    if (!confirm("重置人格、心情、MBTI 和今日牌灵为初始状态？行为账本会保留。")) return;
    try {
      const next = await api(`/api/admin/users/${userId}/character/reset`, {
        method: "POST",
        body: {},
      });
      toast("已重置");
      renderCharacterTab(userId, next);
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function renderLedgerTab(userId, data) {
  charCache = data;
  const root = $("#mindContent");
  const baseEvents = (data.events || [])
    .filter((e) => Number(e.level || 0) >= eventMinLevel)
    .slice(0, 60);
  const events = baseEvents.concat(extraEvents);
  const eventRows = events.length
    ? events
        .map(
          (ev) => `
          <div class="memory-item">
            <div class="memory-item-head">
              <div class="row wrap" style="gap:6px">
                <span class="badge ${Number(ev.level) >= 2 ? "warn" : ""}">${esc(ev.level_label || (Number(ev.level) >= 2 ? "重要" : "记录"))}</span>
                <span class="badge accent">${esc(ev.label || ev.kind)}</span>
                <span class="badge">${esc(formatTs(ev.ts))}</span>
                ${ev.source ? `<span class="badge">${esc(ev.source)}</span>` : ""}
              </div>
            </div>
            <div class="memory-text">${esc(ev.summary || "")}</div>
          </div>`
        )
        .join("")
    : `<p class="hint">没有符合条件的记录。</p>`;

  const decisions = (data.decisions || []).slice(0, 20);
  const decRows = decisions.length
    ? decisions
        .map((row) => {
          const payload = row.decision || {};
          const calls = (payload.calls || [])
            .map((c) => `${c.name}(${JSON.stringify(c.arguments || {})})`)
            .join(" · ");
          const outgoing = (payload.outgoing || [])
            .map((i) => `[${i.kind || "text"}] ${i.text || ""}`)
            .join(" / ");
          return `
            <div class="memory-item">
              <div class="memory-item-head">
                <div class="row wrap" style="gap:6px">
                  <span class="badge accent">${esc(row.trigger === "proactive" ? "主动/自主" : row.trigger || "回合")}</span>
                  <span class="badge">${esc(formatTs(row.ts))}</span>
                  ${row.model ? `<span class="badge">${esc(row.model)}</span>` : ""}
                </div>
              </div>
              <div class="memory-text">${esc(row.summary || "")}</div>
              ${row.reasoning ? `<details class="decision-thought"><summary>展开思考链（reasoning）</summary><pre>${esc(row.reasoning)}</pre></details>` : ""}
              ${calls ? `<div class="sync-meta">工具：${esc(calls)}</div>` : ""}
              ${outgoing ? `<div class="sync-meta">发出：${esc(outgoing)}</div>` : ""}
              ${payload.error ? `<div class="sync-meta error">错误：${esc(payload.error)}</div>` : ""}
            </div>`;
        })
        .join("")
    : `<p class="hint">还没有决策日志。</p>`;

  const notes = data.knowledge || [];
  const noteRows = notes.length
    ? notes
        .map(
          (n) => `
          <div class="memory-item">
            <div class="row wrap" style="gap:6px">
              <span class="badge accent">${esc(n.title || "未命名")}</span>
              ${n.topic ? `<span class="badge">${esc(n.topic)}</span>` : ""}
              <span class="badge">${esc(formatTs(n.ts))}</span>
            </div>
            <div class="memory-text">${esc(n.summary || "")}</div>
          </div>`
        )
        .join("")
    : `<p class="hint">暂无最近学习笔记。</p>`;

  root.innerHTML = `
    <section class="card">
      <div class="row between wrap">
        <div>
          <h2>行为账本</h2>
          <p class="hint">记录思考、学习、状态切换与具体行动，支持按重要度筛选和向更早翻页</p>
        </div>
        <div class="row wrap" style="gap:8px">
          <select id="ledgerMinLevel" style="width:165px">
            <option value="1" ${eventMinLevel === 1 ? "selected" : ""}>思考 / 学习 / 行动</option>
            <option value="2" ${eventMinLevel === 2 ? "selected" : ""}>只看重要</option>
          </select>
          <button class="btn small" id="ledgerReload" type="button">刷新</button>
        </div>
      </div>
      <div class="memory-list" style="margin-top:12px">${eventRows}</div>
      <div class="row" style="margin-top:12px">
        <button class="btn small" id="ledgerMore" type="button" ${hasMoreEvents === false ? "disabled" : ""}>
          ${hasMoreEvents === false ? "已经到最早了" : "加载更多（更早）"}
        </button>
      </div>
    </section>

    <section class="card">
      <h2>最近决策与思考过程</h2>
      <p class="hint" style="margin-bottom:10px">核对每一轮模型调用的工具与内部 reasoning 思考链</p>
      <div class="memory-list">${decRows}</div>
    </section>

    <section class="card">
      <h2>最近学习笔记（速览）</h2>
      <div class="memory-list" style="margin-top:10px">${noteRows}</div>
    </section>
  `;

  $("#ledgerMinLevel").addEventListener("change", (e) => {
    eventMinLevel = Number(e.target.value) || 1;
    loadMindTab();
  });
  $("#ledgerReload").addEventListener("click", () => loadMindTab());
  $("#ledgerMore").addEventListener("click", async () => {
    const oldest = events[events.length - 1];
    if (!oldest) {
      hasMoreEvents = false;
      renderLedgerTab(userId, data);
      return;
    }
    try {
      const params = new URLSearchParams({
        limit: "60",
        min_level: String(eventMinLevel),
        before_ts: String(oldest.ts),
        before_id: String(oldest.id),
      });
      const res = await api(`/api/admin/users/${userId}/character/events?${params}`);
      const seen = new Set(events.map((i) => i.id));
      const fresh = (res.items || []).filter((i) => !seen.has(i.id));
      extraEvents = extraEvents.concat(fresh);
      hasMoreEvents = Boolean(res.has_more) && fresh.length > 0;
      renderLedgerTab(userId, data);
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function openFactModal(userId, fact) {
  const editing = Boolean(fact);
  openModal(`
    <h2 style="margin-top:0">${editing ? "编辑记忆" : "添加长期记忆"}</h2>
    <form id="mindFactForm" style="margin-top:10px">
      <div class="create-grid">
        <label class="field"><span>类型</span>
          <select name="kind">${Object.entries(FACT_KIND_LABELS).map(([k, l]) => `<option value="${k}" ${fact?.kind === k ? "selected" : ""}>${l}</option>`).join("")}</select>
        </label>
        <label class="field"><span>重要度 (1-5)</span>
          <input type="number" name="importance" min="1" max="5" value="${fact ? fact.importance : 3}">
        </label>
        <label class="field full"><span>关键词/话题</span>
          <input type="text" name="topic" value="${esc(fact?.topic || "")}">
        </label>
        <label class="field full"><span>内容</span>
          <textarea name="content" rows="4" required>${esc(fact?.content || "")}</textarea>
        </label>
      </div>
      <div class="row" style="margin-top:14px"><button class="btn primary" type="submit">保存</button></div>
    </form>
  `);
  $("#mindFactForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const body = {
      kind: f.get("kind"),
      importance: Number(f.get("importance") || 3),
      topic: f.get("topic") || "",
      content: f.get("content") || "",
    };
    try {
      await api(
        editing ? `/api/admin/users/${userId}/facts/${fact.id}` : `/api/admin/users/${userId}/facts`,
        { method: editing ? "PUT" : "POST", body }
      );
      closeModal();
      toast("记忆已保存");
      await loadMindTab();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function openTagModal(userId, tag) {
  const editing = Boolean(tag);
  openModal(`
    <h2 style="margin-top:0">${editing ? "编辑标签" : "添加标签"}</h2>
    <form id="mindTagForm" style="margin-top:10px">
      <div class="create-grid">
        <label class="field"><span>标签</span><input type="text" name="tag" required value="${esc(tag?.tag || "")}" ${editing ? "readonly" : ""}></label>
        <label class="field"><span>值</span><input type="text" name="value" required value="${esc(tag?.value || "")}"></label>
        <label class="field"><span>置信度 (0-1)</span><input type="number" name="confidence" min="0" max="1" step="0.05" value="${tag ? tag.confidence : 0.6}"></label>
        <label class="field full"><span>证据</span><input type="text" name="evidence" value="${esc(tag?.evidence || "")}"></label>
      </div>
      <div class="row" style="margin-top:14px"><button class="btn primary" type="submit">保存</button></div>
    </form>
  `);
  $("#mindTagForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    try {
      await api(`/api/admin/users/${userId}/tags`, {
        method: "PUT",
        body: {
          tag: f.get("tag"),
          value: f.get("value"),
          confidence: Number(f.get("confidence") || 0.5),
          evidence: f.get("evidence") || "",
        },
      });
      closeModal();
      toast("标签已保存");
      await loadMindTab();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function openTopicModal(userId, topic) {
  const editing = Boolean(topic);
  openModal(`
    <h2 style="margin-top:0">${editing ? "编辑话题" : "添加话题"}</h2>
    <form id="mindTopicForm" style="margin-top:10px">
      <div class="create-grid">
        <label class="field"><span>话题名</span><input type="text" name="name" required value="${esc(topic?.name || "")}" ${editing ? "readonly" : ""}></label>
        <label class="field"><span>状态</span>
          <select name="status">${Object.entries(TOPIC_STATUS_LABELS).map(([k, l]) => `<option value="${k}" ${topic?.status === k ? "selected" : ""}>${l}</option>`).join("")}</select>
        </label>
        <label class="field"><span>重要度</span><input type="number" name="importance" min="1" max="5" value="${topic ? topic.importance : 3}"></label>
        <label class="field"><span>下次检查</span><input type="datetime-local" name="next_check" value="${topic ? datetimeLocalValue(topic.next_check_at) : ""}"></label>
      </div>
      <div class="row" style="margin-top:14px"><button class="btn primary" type="submit">保存</button></div>
    </form>
  `);
  $("#mindTopicForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const next = String(f.get("next_check") || "");
    try {
      await api(`/api/admin/users/${userId}/topics`, {
        method: "PUT",
        body: {
          name: f.get("name"),
          status: f.get("status"),
          importance: Number(f.get("importance") || 3),
          next_check_at: next ? new Date(next).getTime() / 1000 : null,
        },
      });
      closeModal();
      toast("话题已保存");
      await loadMindTab();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function openThoughtModal(userId) {
  openModal(`
    <h2 style="margin-top:0">添加待触发念头</h2>
    <form id="mindThoughtForm" style="margin-top:10px">
      <div class="create-grid">
        <label class="field"><span>多少分钟后</span><input type="number" name="in_minutes" min="1" value="30"></label>
        <label class="field"><span>话题（可选）</span><input type="text" name="topic"></label>
        <label class="field full"><span>原因</span><input type="text" name="reason" value="主动想想"></label>
      </div>
      <div class="row" style="margin-top:14px"><button class="btn primary" type="submit">添加</button></div>
    </form>
  `);
  $("#mindThoughtForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    try {
      await api(`/api/admin/users/${userId}/thoughts`, {
        method: "POST",
        body: {
          in_minutes: Number(f.get("in_minutes") || 30),
          topic: f.get("topic") || "",
          reason: f.get("reason") || "主动想想",
        },
      });
      closeModal();
      toast("已添加");
      await loadMindTab();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function renderMemoryTab(userId, data) {
  memCache = data;
  const root = $("#mindContent");
  const rel = data.relationship || {};
  const behavior = data.behavior || {};
  const facts = data.facts || [];
  const tags = data.tags || [];
  const topics = data.topics || [];

  root.innerHTML = `
    <div class="grid-2">
      <section class="card">
        <div class="row between">
          <div>
            <h2>关系六维</h2>
            <p class="hint">消息 ${behavior.user_messages || 0} · 助手轮次 ${behavior.assistant_turns || 0} · 主动 ${behavior.proactive_turns || 0}</p>
          </div>
          <button class="btn small primary" id="mindSaveRel" type="button">保存关系</button>
        </div>
        <div class="settings-grid" style="margin-top:12px">
          ${Object.entries(REL_LABELS)
            .map(
              ([k, l]) => `<label class="field"><span>${l}</span><input type="number" min="0" max="100" data-rel="${k}" value="${Math.round(Number(rel[k] ?? 0))}"></label>`
            )
            .join("")}
        </div>
      </section>

      <section class="card">
        <div class="row between">
          <div>
            <h2>关系近况</h2>
            <p class="hint">每轮注入上下文 [关系近况]，清空后不再注入</p>
          </div>
          <button class="btn small primary" id="mindSaveNotes" type="button">保存近况</button>
        </div>
        <textarea id="mindNotes" rows="6" maxlength="300" style="margin-top:10px">${esc(data.notes || "")}</textarea>
      </section>
    </div>

    <section class="card">
      <div class="row between wrap" style="margin-bottom:10px">
        <h2>长期记忆（${facts.length} 条）</h2>
        <button class="btn small primary" id="mindAddFact" type="button">+ 添加记忆</button>
      </div>
      <div class="memory-list">
        ${
          facts.length
            ? facts
                .map(
                  (f) => `
                  <div class="memory-item">
                    <div class="memory-item-head">
                      <div class="row wrap" style="gap:6px">
                        <span class="badge accent">${esc(FACT_KIND_LABELS[f.kind] || f.kind)}</span>
                        ${f.topic ? `<span class="badge">${esc(f.topic)}</span>` : ""}
                        <span class="badge">重要度 ${f.importance}</span>
                        ${f.ts ? `<span class="badge">${esc(formatTs(f.ts))}</span>` : ""}
                        ${f.status === "superseded" ? '<span class="badge danger">已取代</span>' : f.active ? "" : '<span class="badge danger">已停用</span>'}
                      </div>
                      <div class="memory-actions">
                        <button class="btn tiny" data-fact-edit="${f.id}" type="button">编辑</button>
                        <button class="btn tiny" data-fact-toggle="${f.id}" type="button">${f.active ? "停用" : "启用"}</button>
                        <button class="btn tiny danger" data-fact-del="${f.id}" type="button">删</button>
                      </div>
                    </div>
                    <div class="memory-text">${esc(f.content)}</div>
                  </div>`
                )
                .join("")
            : `<p class="hint">暂无长期记忆</p>`
        }
      </div>
    </section>

    <div class="grid-2">
      <section class="card">
        <div class="row between" style="margin-bottom:10px">
          <h2>用户标签（${tags.length}）</h2>
          <button class="btn small" id="mindAddTag" type="button">+ 添加</button>
        </div>
        <div class="memory-list">
          ${
            tags.length
              ? tags
                  .map(
                    (t) => `
                    <div class="memory-item">
                      <div class="memory-item-head">
                        <div class="row wrap" style="gap:6px">
                          <span class="badge accent">${esc(t.tag)}</span>
                          <span class="badge">${esc(t.value)}</span>
                          <span class="badge">${Number(t.confidence).toFixed(2)}</span>
                        </div>
                        <div class="memory-actions">
                          <button class="btn tiny" data-tag-edit="${esc(t.tag)}" type="button">编辑</button>
                          <button class="btn tiny danger" data-tag-del="${esc(t.tag)}" type="button">删</button>
                        </div>
                      </div>
                      ${t.evidence ? `<div class="hint" style="margin-top:4px">证据：${esc(t.evidence)}</div>` : ""}
                    </div>`
                  )
                  .join("")
              : `<p class="hint">暂无标签</p>`
          }
        </div>
      </section>

      <section class="card">
        <div class="row between" style="margin-bottom:10px">
          <h2>跟踪话题（${topics.length}）</h2>
          <button class="btn small" id="mindAddTopic" type="button">+ 添加</button>
        </div>
        <div class="memory-list">
          ${
            topics.length
              ? topics
                  .map(
                    (t) => `
                    <div class="memory-item">
                      <div class="memory-item-head">
                        <div class="row wrap" style="gap:6px">
                          <span class="badge accent">${esc(TOPIC_STATUS_LABELS[t.status] || t.status)}</span>
                          <span class="badge">${esc(t.name)}</span>
                          <span class="badge">重要度 ${t.importance}</span>
                        </div>
                        <div class="memory-actions">
                          <button class="btn tiny" data-topic-edit="${esc(t.name)}" type="button">编辑</button>
                          <button class="btn tiny danger" data-topic-del="${esc(t.name)}" type="button">删</button>
                        </div>
                      </div>
                      ${t.next_check_at ? `<div class="hint" style="margin-top:4px">下次检查：${esc(formatTs(t.next_check_at))}</div>` : ""}
                    </div>`
                  )
                  .join("")
              : `<p class="hint">暂无话题</p>`
          }
        </div>
      </section>
    </div>
  `;

  $("#mindSaveRel").addEventListener("click", async () => {
    const relationship = {};
    $$("[data-rel]", root).forEach((el) => {
      relationship[el.dataset.rel] = Number(el.value);
    });
    try {
      await api(`/api/admin/users/${userId}/state`, {
        method: "PUT",
        body: { mood: {}, relationship },
      });
      toast("关系数值已保存");
      await loadMindTab();
    } catch (err) {
      toast(err.message, true);
    }
  });
  $("#mindSaveNotes").addEventListener("click", async () => {
    try {
      await api(`/api/admin/users/${userId}/notes`, {
        method: "PUT",
        body: { notes: $("#mindNotes").value },
      });
      toast("关系近况已保存");
    } catch (err) {
      toast(err.message, true);
    }
  });
  $("#mindAddFact").addEventListener("click", () => openFactModal(userId, null));
  $("#mindAddTag").addEventListener("click", () => openTagModal(userId, null));
  $("#mindAddTopic").addEventListener("click", () => openTopicModal(userId, null));

  $$("[data-fact-edit]", root).forEach((b) =>
    b.addEventListener("click", () => {
      const f = facts.find((x) => String(x.id) === b.dataset.factEdit);
      if (f) openFactModal(userId, f);
    })
  );
  $$("[data-fact-toggle]", root).forEach((b) =>
    b.addEventListener("click", async () => {
      const f = facts.find((x) => String(x.id) === b.dataset.factToggle);
      if (!f) return;
      try {
        await api(`/api/admin/users/${userId}/facts/${f.id}`, {
          method: "PUT",
          body: { active: !f.active },
        });
        await loadMindTab();
      } catch (err) {
        toast(err.message, true);
      }
    })
  );
  $$("[data-fact-del]", root).forEach((b) =>
    b.addEventListener("click", async () => {
      if (!confirm("删除这条记忆？")) return;
      try {
        await api(`/api/admin/users/${userId}/facts/${b.dataset.factDel}`, { method: "DELETE" });
        toast("已删除");
        await loadMindTab();
      } catch (err) {
        toast(err.message, true);
      }
    })
  );
  $$("[data-tag-edit]", root).forEach((b) =>
    b.addEventListener("click", () => {
      const t = tags.find((x) => x.tag === b.dataset.tagEdit);
      if (t) openTagModal(userId, t);
    })
  );
  $$("[data-tag-del]", root).forEach((b) =>
    b.addEventListener("click", async () => {
      if (!confirm("删除这个标签？")) return;
      try {
        await api(`/api/admin/users/${userId}/tags?tag=${encodeURIComponent(b.dataset.tagDel)}`, { method: "DELETE" });
        await loadMindTab();
      } catch (err) {
        toast(err.message, true);
      }
    })
  );
  $$("[data-topic-edit]", root).forEach((b) =>
    b.addEventListener("click", () => {
      const t = topics.find((x) => x.name === b.dataset.topicEdit);
      if (t) openTopicModal(userId, t);
    })
  );
  $$("[data-topic-del]", root).forEach((b) =>
    b.addEventListener("click", async () => {
      if (!confirm("删除这个话题？")) return;
      try {
        await api(`/api/admin/users/${userId}/topics?name=${encodeURIComponent(b.dataset.topicDel)}`, { method: "DELETE" });
        await loadMindTab();
      } catch (err) {
        toast(err.message, true);
      }
    })
  );
}

function renderThoughtsTab(userId, data) {
  const root = $("#mindContent");
  const thoughts = data.thoughts || [];
  root.innerHTML = `
    <section class="card">
      <div class="row between wrap" style="margin-bottom:12px">
        <div>
          <h2>待触发念头（${thoughts.length}）</h2>
          <p class="hint">包括主动思考、话题追问和自主时间排队；熟睡期间会自动顺延至醒来</p>
        </div>
        <button class="btn small primary" id="mindAddThought" type="button">+ 添加待触发</button>
      </div>
      <div class="memory-list">
        ${
          thoughts.length
            ? thoughts
                .map(
                  (t) => `
                  <div class="memory-item">
                    <div class="memory-item-head">
                      <div class="row wrap" style="gap:6px">
                        <span class="badge ${t.status === "pending" ? "accent" : ""}">${esc(THOUGHT_STATUS_LABELS[t.status] || t.status)}</span>
                        <span class="badge">${esc(formatTs(t.due_at))}</span>
                        ${t.topic ? `<span class="badge info">${esc(t.topic)}</span>` : ""}
                      </div>
                      <div class="memory-actions">
                        ${t.status === "pending" ? `<button class="btn tiny" data-t-delay="${t.id}" type="button">延后 30 分</button>` : ""}
                        ${t.status === "pending" ? `<button class="btn tiny" data-t-cancel="${t.id}" type="button">取消</button>` : ""}
                        <button class="btn tiny danger" data-t-del="${t.id}" type="button">删除</button>
                      </div>
                    </div>
                    <div class="memory-text">${esc(t.reason)}</div>
                  </div>`
                )
                .join("")
            : `<p class="hint">当前没有待触发念头</p>`
        }
      </div>
    </section>
  `;
  $("#mindAddThought").addEventListener("click", () => openThoughtModal(userId));
  $$("[data-t-delay]", root).forEach((b) =>
    b.addEventListener("click", async () => {
      try {
        await api(`/api/admin/users/${userId}/thoughts/${b.dataset.tDelay}`, {
          method: "PUT",
          body: { in_minutes: 30 },
        });
        toast("已延后 30 分钟");
        await loadMindTab();
      } catch (err) {
        toast(err.message, true);
      }
    })
  );
  $$("[data-t-cancel]", root).forEach((b) =>
    b.addEventListener("click", async () => {
      try {
        await api(`/api/admin/users/${userId}/thoughts/${b.dataset.tCancel}`, {
          method: "PUT",
          body: { status: "cancelled" },
        });
        toast("已取消");
        await loadMindTab();
      } catch (err) {
        toast(err.message, true);
      }
    })
  );
  $$("[data-t-del]", root).forEach((b) =>
    b.addEventListener("click", async () => {
      if (!confirm("删除这条待触发？")) return;
      try {
        await api(`/api/admin/users/${userId}/thoughts/${b.dataset.tDel}`, { method: "DELETE" });
        await loadMindTab();
      } catch (err) {
        toast(err.message, true);
      }
    })
  );
}

function renderMessagesTab(userId, rows, query = "") {
  const root = $("#mindContent");
  const botName = store.botNameFor(userId);
  root.innerHTML = `
    <section class="card">
      <div class="row between" style="margin-bottom:10px">
        <h2>聊天记录</h2>
        <span class="hint">删除不可恢复</span>
      </div>
      <div class="search-row">
        <input type="text" id="mindMsgSearch" value="${esc(query)}" placeholder="搜索关键词，留空查看最近 50 条">
        <button class="btn small" id="mindMsgSearchBtn" type="button">搜索</button>
      </div>
      <div class="memory-list">
        ${
          rows.length
            ? rows
                .map(
                  (r) => `
                  <div class="message-row">
                    <span class="message-role">${r.role === "assistant" ? esc(botName) : "对方"}</span>
                    <div class="message-body">
                      <div class="hint">${esc(formatTs(r.ts))} · ${esc(r.channel || "text")}</div>
                      ${esc(r.text)}
                    </div>
                    <button class="btn tiny danger" data-msg-del="${r.id}" type="button">删除</button>
                  </div>`
                )
                .join("")
            : `<p class="hint">没有匹配的消息</p>`
        }
      </div>
    </section>
  `;
  const doSearch = async () => {
    const q = $("#mindMsgSearch").value.trim();
    const res = await api(
      `/api/admin/users/${userId}/messages?limit=50${q ? `&query=${encodeURIComponent(q)}` : ""}`
    );
    renderMessagesTab(userId, res.items || [], q);
  };
  $("#mindMsgSearchBtn").addEventListener("click", () => doSearch().catch((e) => toast(e.message, true)));
  $("#mindMsgSearch").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      doSearch().catch((err) => toast(err.message, true));
    }
  });
  $$("[data-msg-del]", root).forEach((b) =>
    b.addEventListener("click", async () => {
      if (!confirm("删除这条聊天记录？不可恢复。")) return;
      try {
        await api(`/api/admin/users/${userId}/messages/${b.dataset.msgDel}`, { method: "DELETE" });
        toast("已删除");
        await doSearch();
      } catch (err) {
        toast(err.message, true);
      }
    })
  );
}

async function loadMindTab() {
  const root = $("#mindContent");
  const userId = store.activeUserId;
  if (!userId) {
    root.innerHTML = `<div class="card"><p class="hint">请先在左侧选择一个用户。</p></div>`;
    return;
  }
  root.innerHTML = `<div class="card"><p class="hint">加载中…</p></div>`;
  try {
    if (currentTab === "character" || currentTab === "ledger") {
      extraEvents = [];
      hasMoreEvents = null;
      const data = await api(
        `/api/admin/users/${userId}/character?event_min_level=${eventMinLevel}`
      );
      if (currentTab === "character") renderCharacterTab(userId, data);
      else renderLedgerTab(userId, data);
    } else {
      const data = await api(`/api/admin/users/${userId}/memory`);
      if (currentTab === "memory") renderMemoryTab(userId, data);
      else if (currentTab === "thoughts") renderThoughtsTab(userId, data);
      else renderMessagesTab(userId, data.messages || [], "");
    }
  } catch (err) {
    root.innerHTML = `<div class="card"><p class="error">${esc(err.message)}</p></div>`;
  }
}

export async function loadMindPage() {
  if (!bound) {
    bound = true;
    $$("#mindTabs button[data-mindtab]").forEach((btn) =>
      btn.addEventListener("click", () => {
        currentTab = btn.dataset.mindtab;
        $$("#mindTabs button[data-mindtab]").forEach((b) =>
          b.classList.toggle("active", b === btn)
        );
        loadMindTab();
      })
    );
    $("#mindRefresh")?.addEventListener("click", () => loadMindTab());
  }
  await loadMindTab();
}
