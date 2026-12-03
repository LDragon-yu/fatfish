import { api } from "./api.js";
import { $, esc } from "./ui.js";

const STORAGE_KEY = "raindrops_active_user_id";

const listeners = new Set();

export const store = {
  users: [],
  activeUserId: Number(localStorage.getItem(STORAGE_KEY) || 0) || null,
  defaultBotName: "",
  health: null,

  get activeUser() {
    return this.users.find((u) => Number(u.id) === Number(this.activeUserId)) || null;
  },

  botNameFor(userId = this.activeUserId) {
    const user = this.users.find((u) => Number(u.id) === Number(userId));
    return (
      (user && (user.effective_bot_name || user.bot_name)) ||
      this.defaultBotName ||
      "她"
    );
  },

  onUserChange(fn) {
    listeners.add(fn);
    return () => listeners.delete(fn);
  },

  setActiveUser(userId, { silent = false } = {}) {
    const next = Number(userId) || null;
    if (!next) return;
    const changed = next !== this.activeUserId;
    this.activeUserId = next;
    localStorage.setItem(STORAGE_KEY, String(next));
    const sel = $("#globalUserSelect");
    if (sel && String(sel.value) !== String(next)) {
      sel.value = String(next);
    }
    this.refreshLiveBanner();
    if (changed && !silent) {
      listeners.forEach((fn) => {
        try {
          fn(next);
        } catch (err) {
          console.error(err);
        }
      });
    }
  },

  async loadUsers() {
    const data = await api("/api/admin/users");
    this.users = data.items || [];
    const sel = $("#globalUserSelect");
    if (sel) {
      sel.innerHTML = this.users.length
        ? this.users
            .map((user) => {
              const name = user.display_name || `QQ ${user.platform_id}`;
              const bot = user.effective_bot_name || user.bot_name || "";
              const role = user.role === "owner" ? " · owner" : "";
              const tag = user.status !== "active" ? ` [${user.status}]` : "";
              return `<option value="${user.id}">${esc(name)}${bot ? ` · ${esc(bot)}` : ""}${role}${tag}</option>`;
            })
            .join("")
        : `<option value="">暂无用户</option>`;
    }
    const existing = this.users.find((u) => Number(u.id) === Number(this.activeUserId));
    const fallback =
      this.users.find((u) => u.role === "owner" && u.status === "active") ||
      this.users.find((u) => u.status === "active") ||
      this.users[0] ||
      null;
    const chosen = existing || fallback;
    if (chosen) {
      this.activeUserId = Number(chosen.id);
      localStorage.setItem(STORAGE_KEY, String(this.activeUserId));
      if (sel) sel.value = String(this.activeUserId);
    } else {
      this.activeUserId = null;
    }
    await this.refreshLiveBanner();
    return this.activeUserId;
  },

  async refreshHealth() {
    const modelBadge = $("#modelBadge");
    const qqBadge = $("#onebotBadge");
    try {
      const health = await api("/api/health");
      this.health = health;
      if (health.bot_name) this.defaultBotName = health.bot_name;
      if (modelBadge) {
        modelBadge.textContent = health.mock ? "mock 模型" : health.model;
        modelBadge.className = `badge ${health.mock ? "warn" : "ok"}`;
      }
      if (qqBadge) {
        const ob = health.onebot || {};
        qqBadge.textContent = ob.connected ? "QQ 已连" : ob.enabled ? "QQ 未连" : "QQ 关闭";
        qqBadge.className = `badge ${ob.connected ? "ok" : ob.enabled ? "warn" : ""}`;
      }
    } catch {
      if (modelBadge) {
        modelBadge.textContent = "core 未连接";
        modelBadge.className = "badge danger";
      }
    }
  },

  async refreshLiveBanner() {
    const box = $("#globalUserLive");
    if (!box) return;
    if (!this.activeUserId) {
      box.className = "global-user-live";
      box.querySelector(".live-text").textContent = "未选择用户";
      return;
    }
    try {
      const snap = await api(`/api/admin/users/${this.activeUserId}/life`);
      const st = snap.status || {};
      const att = snap.attention || {};
      const isSleep = st.sleep_state === "sleeping";
      const isBusy = att.interruptibility === "low" || att.interruptibility === "very_low";
      box.className = `global-user-live${isSleep ? " is-sleeping" : isBusy ? " is-busy" : ""}`;
      const loc = st.place_name ? `${st.place_name} · ` : "";
      box.querySelector(".live-text").textContent = `${loc}${st.activity || "空闲"}`;
      box.title = `${att.attention_label || ""}（专注 ${Math.round(att.focus || 0)} / 社交 ${Math.round(att.social_bandwidth || 0)}）`;
    } catch {
      box.className = "global-user-live";
      box.querySelector(".live-text").textContent = "暂无状态";
    }
  },
};

export function initGlobalUserSelector() {
  const sel = $("#globalUserSelect");
  if (!sel) return;
  sel.addEventListener("change", () => {
    const id = Number(sel.value);
    if (id) store.setActiveUser(id);
  });
}
