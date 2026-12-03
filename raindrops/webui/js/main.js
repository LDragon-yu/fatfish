import { initGlobalUserSelector, store } from "./store.js";
import { $$, initModal } from "./ui.js";
import { connectChat, loadChatPage, refreshChatInspector } from "./pages/chat.js";
import { loadClaudePage } from "./pages/claude.js";
import { loadKnowledgePage } from "./pages/knowledge.js";
import { loadLifePage } from "./pages/life.js";
import { loadMindPage } from "./pages/mind.js";
import { loadPluginsPage } from "./pages/plugins.js";
import { loadRolesPage } from "./pages/roles.js";
import { loadSystemPage } from "./pages/system.js";
import { loadUsersPage } from "./pages/users.js";
import { loadVoicesPage } from "./pages/voices.js";

const ROUTES = [
  "chat",
  "life",
  "mind",
  "roles",
  "knowledge",
  "voices",
  "claude",
  "users",
  "plugins",
  "system",
];

// 兼容旧版 Hash 路径，保证历史书签和内部跳转不断链
const LEGACY_ROUTES = {
  overview: "system",
  settings: "system",
  memory: "mind",
  roleedit: "roles",
  prompts: "roles",
  userconfig: "users",
  library: "knowledge",
  memewiki: "knowledge",
};

let currentPage = "chat";

function resolveRoute() {
  const raw = location.hash.replace(/^#\/?/, "").split("?")[0] || "chat";
  const mapped = LEGACY_ROUTES[raw] || raw;
  return ROUTES.includes(mapped) ? mapped : "chat";
}

async function navigate() {
  const page = resolveRoute();
  currentPage = page;
  $$(".page").forEach((node) =>
    node.classList.toggle("active", node.id === `page-${page}`)
  );
  $$("#nav a[data-page]").forEach((node) =>
    node.classList.toggle("active", node.dataset.page === page)
  );

  if (page === "chat") await loadChatPage();
  else if (page === "life") await loadLifePage();
  else if (page === "mind") await loadMindPage();
  else if (page === "roles") await loadRolesPage();
  else if (page === "knowledge") await loadKnowledgePage();
  else if (page === "voices") await loadVoicesPage();
  else if (page === "claude") await loadClaudePage();
  else if (page === "users") await loadUsersPage();
  else if (page === "plugins") await loadPluginsPage();
  else if (page === "system") await loadSystemPage();
}

async function boot() {
  initModal();
  initGlobalUserSelector();
  await Promise.all([store.refreshHealth(), store.loadUsers()]);

  store.onUserChange(() => {
    connectChat(true);
    if (currentPage === "chat") refreshChatInspector();
    else if (currentPage === "life") loadLifePage();
    else if (currentPage === "mind") loadMindPage();
    else if (currentPage === "knowledge") loadKnowledgePage();
  });

  window.addEventListener("hashchange", navigate);
  await navigate();

  setInterval(() => {
    store.refreshHealth();
    store.refreshLiveBanner();
  }, 30000);
}

boot();
