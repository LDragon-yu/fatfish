import { api } from "../api.js";
import { $, $$, esc, formatTs, toast } from "../ui.js";

let bound = false;

const MODE_LABELS = {
  plugin: "插件自动托管",
  external: "外部独立 Worker",
  stopped: "未运行",
};

export async function loadClaudePage() {
  if (!bound) {
    bound = true;
    $("#claudeRefresh")?.addEventListener("click", () => loadClaudePage());
    $("#claudeRunNow")?.addEventListener("click", async () => {
      const btn = $("#claudeRunNow");
      if (btn) btn.disabled = true;
      try {
        const res = await api("/api/admin/plugins/claude_bridge/run", { method: "POST", body: {} });
        toast(res?.result?.processed ? `已处理 1 条任务（${res.result.backend || "auto"}）` : "队列暂无待处理任务");
        await loadClaudePage();
      } catch (err) {
        toast(err.message, true);
      } finally {
        if (btn) btn.disabled = false;
      }
    });
  }
  const statusEl = $("#claudeStatus");
  const contentEl = $("#claudeContent");
  contentEl.innerHTML = `<div class="card"><p class="hint">加载中…</p></div>`;

  try {
    const [st, tasksRes] = await Promise.all([
      api("/api/admin/claude/status"),
      api("/api/admin/claude/tasks?limit=100"),
    ]);
    const modeText = MODE_LABELS[st.mode] || st.mode || "未知";
    const backendLabel =
      st.backend === "auto"
        ? `auto → ${st.resolved_backend || "未解析"}`
        : st.resolved_backend || st.backend || "auto";
    const backends = Array.isArray(st.available_backends) ? st.available_backends : [];
    const backendChips = backends
      .map(
        (b) =>
          `<span class="badge ${b.available ? "ok" : ""}" title="${esc(b.reason || "")}">${esc(b.id)}${b.available ? " ✓" : ""}</span>`
      )
      .join("");

    statusEl.innerHTML = `
      <div class="row wrap" style="gap:10px;align-items:center">
        ${
          st.worker_alive
            ? `<span class="badge ok">Agent 在线 · ${esc(modeText)}${st.age_seconds != null ? ` · ${Math.round(st.age_seconds)} 秒前心跳` : ""}</span>`
            : `<span class="badge warn">Agent 未运行</span>`
        }
        <span class="badge">当前后端：${esc(backendLabel)}</span>
        ${st.running_task_id ? `<span class="badge warn">正在执行 #${esc(st.running_task_id)}</span>` : ""}
        <span class="sync-meta">研究/学习任务自动进入队列；动作任务需在此批准后执行。</span>
      </div>
      ${
        backendChips
          ? `<div class="row wrap" style="gap:6px;margin-top:10px;align-items:center"><span class="hint">本机后端探测：</span>${backendChips}</div>`
          : ""
      }
      ${
        st.worker_alive
          ? ""
          : `<p class="hint" style="margin-top:8px">可在「插件中心 → 本地 Agent 桥」开启“随核心自动启动后台 Worker”，或手动运行：<code>python scripts\\claude_bridge_worker.py --backend auto</code></p>`
      }`;

    const tasks = tasksRes.items || [];
    if (!tasks.length) {
      contentEl.innerHTML = `<div class="card"><p class="hint">还没有后台 Agent 任务。</p></div>`;
      return;
    }
    contentEl.innerHTML = `<section class="card"><div class="memory-list">${tasks
      .map((t) => {
        const user = t.display_name || t.platform_id || `用户 ${t.user_id}`;
        const cls = t.status === "failed" ? "danger" : t.status === "done" ? "ok" : t.status === "waiting_approval" ? "warn" : "";
        const runner = t.backend || t.worker || "";
        return `
          <div class="memory-item">
            <div class="memory-item-head">
              <div>
                <div class="row wrap" style="gap:6px">
                  <strong>${esc(t.title || `任务 ${t.id}`)}</strong>
                  <span class="badge ${cls}">${esc(t.status_label || t.status)}</span>
                  <span class="badge">${esc(t.kind)}</span>
                  ${runner ? `<span class="badge">${esc(runner)}</span>` : ""}
                  <span class="badge">${esc(user)}</span>
                  <span class="badge">#${t.id}</span>
                </div>
                <div class="hint" style="margin-top:4px">${esc(formatTs(t.created_at))}</div>
              </div>
              <div class="memory-actions">
                ${t.status === "waiting_approval" ? `<button class="btn small primary" data-cl-approve="${t.id}" type="button">批准</button>` : ""}
                ${["pending", "waiting_approval", "running"].includes(t.status) ? `<button class="btn small danger" data-cl-cancel="${t.id}" type="button">取消</button>` : ""}
              </div>
            </div>
            <div class="memory-text"><b>目标：</b>${esc(t.goal || "")}</div>
            ${t.result_summary ? `<div class="memory-text"><b>结果：</b>${esc(t.result_summary)}</div>` : ""}
            ${t.error ? `<div class="error" style="margin-top:6px">${esc(t.error)}</div>` : ""}
          </div>`;
      })
      .join("")}</div></section>`;

    $$("[data-cl-approve]", contentEl).forEach((b) =>
      b.addEventListener("click", async () => {
        if (!confirm("批准执行这个动作任务？")) return;
        try {
          await api(`/api/admin/claude/tasks/${b.dataset.clApprove}/approve`, { method: "POST", body: {} });
          toast("已批准");
          await loadClaudePage();
        } catch (err) {
          toast(err.message, true);
        }
      })
    );
    $$("[data-cl-cancel]", contentEl).forEach((b) =>
      b.addEventListener("click", async () => {
        try {
          await api(`/api/admin/claude/tasks/${b.dataset.clCancel}/cancel`, { method: "POST", body: {} });
          toast("已取消");
          await loadClaudePage();
        } catch (err) {
          toast(err.message, true);
        }
      })
    );
  } catch (err) {
    contentEl.innerHTML = `<div class="card"><p class="error">${esc(err.message)}</p></div>`;
  }
}
