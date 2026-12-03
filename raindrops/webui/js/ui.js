export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

export function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[ch]));
}

export function fmtBytes(bytes) {
  const n = Number(bytes || 0);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  return `${(n / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

export function formatTs(ts) {
  return ts ? new Date(Number(ts) * 1000).toLocaleString() : "—";
}

export function datetimeLocalValue(ts) {
  if (!ts) return "";
  const date = new Date(Number(ts) * 1000);
  const pad = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export function meterHtml(label, value, max = 100, tone = "") {
  const pct = Math.max(0, Math.min(100, (Number(value || 0) / max) * 100));
  return `
    <div class="meter">
      <div class="meter-head">
        <span>${esc(label)}</span>
        <strong>${Math.round(Number(value || 0))}/${max}</strong>
      </div>
      <div class="meter-track ${tone}"><i style="width:${pct.toFixed(1)}%"></i></div>
    </div>`;
}

let toastTimer = null;
export function toast(message, isError = false) {
  const node = $("#toast");
  if (!node) return;
  node.textContent = message;
  node.className = `toast show${isError ? " error" : ""}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    node.className = "toast";
  }, 2600);
}

export function openModal(html) {
  $("#modalBody").innerHTML = html;
  $("#modal").classList.remove("hidden");
  const box = $("#modalBody").closest(".modal-box");
  if (box) box.scrollTop = 0;
}

export function closeModal() {
  $("#modal").classList.add("hidden");
}

export function initModal() {
  $("#modalClose")?.addEventListener("click", closeModal);
  $("#modal")?.addEventListener("click", (event) => {
    if (event.target === $("#modal")) closeModal();
  });
}
