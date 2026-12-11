"use strict";

const $ = (id) => document.getElementById(id);
const number = (n) => n.toLocaleString("es-ES");
const MAX_COVER_BYTES = 10 * 1024 * 1024;

const state = {
  url: "",
  chapters: [],        // {title, url, number, warnings, selected}
  chapterListSelector: "",
  paginationPattern: "",
  contentSelector: "",
  language: "",
  cover: "",           // data: address of the cover, or ""
  current: null,       // index of the chapter shown in the preview
  taskId: null,
  jobId: null,
  desktop: false,
  mail: { email: "", to: "", has_password: false },
  presets: [],
};

// --- Screens, messages and status --------------------------------------------------

function showScreen(name) {
  for (const screen of ["start", "review", "download", "explore"]) $(`screen-${screen}`).hidden = screen !== name;
  const step = { start: "1", review: "2", download: "3" }[name];
  document.querySelectorAll(".steps li").forEach((li) => li.classList.toggle("current", li.dataset.step === step));
  document.querySelectorAll("[data-goto]").forEach((el) => el.classList.toggle("here", el.dataset.goto === name));
  if (name === "start") loadUnfinished();
  window.scrollTo(0, 0);
  window.dispatchEvent(new CustomEvent("screenchange", { detail: name }));
}
document.querySelectorAll("[data-goto]").forEach((el) => el.addEventListener("click", () => showScreen(el.dataset.goto)));
document.querySelectorAll(".steps li").forEach((li) => {
  li.tabIndex = 0;
  li.setAttribute("role", "link");
  const go = () => {
    const name = { 1: "start", 2: "review", 3: "download" }[li.dataset.step];
    if (name === "review" && !state.chapters.length) return toast("Primero elige una novela para revisarla.");
    showScreen(name);
  };
  li.addEventListener("click", go);
  li.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); go(); } });
});

let toastTimer;
function toast(message) {
  const el = $("toast");
  el.textContent = message;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.hidden = true), 7000);
}
$("toast").addEventListener("click", () => ($("toast").hidden = true));

function setBusy(busy) {
  document.querySelectorAll("main button:not(.link):not(.q-btn):not(.chip):not(.novel):not(#load-more), #start-form input").forEach((el) => {
    el.disabled = busy;
  });
  $("open-settings").disabled = busy;
  if (!busy) updateReviewButtons();
}

async function api(path, body, method) {
  const verb = method || (body === undefined ? "GET" : "POST");
  const response = await fetch(path, {
    method: verb,
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const failure = new Error(data.error || "No se pudo completar la acción.");
    failure.taskId = data.task_id;
    throw failure;
  }
  return data;
}

/** Follow a running task until it ends. Resolves with its result, or null if cancelled. */
async function followTask(taskId, { onUpdate, showStatus = true } = {}) {
  setBusy(true);
  state.taskId = taskId;
  $("status").hidden = !showStatus;
  try {
    for (;;) {
      const task = await api(`/api/tasks/${taskId}`);
      $("status-text").textContent = task.message || "Trabajando…";
      $("status").classList.toggle("blocked", task.blocked);
      if (onUpdate) onUpdate(task);
      if (task.status === "done") return task.result;
      if (task.status === "cancelled") return null;
      if (task.status === "error") throw new Error(task.error);
      await new Promise((resolve) => setTimeout(resolve, 600));
    }
  } finally {
    state.taskId = null;
    $("status").hidden = true;
    $("status").classList.remove("blocked");
    setBusy(false);
  }
}

/** Start a task and follow it. If another task is already running, show it (so it can be cancelled). */
async function runTask(path, body, options) {
  setBusy(true);
  let started;
  try {
    started = await api(path, body);
  } catch (error) {
    setBusy(false);
    if (error.taskId) {
      throw new Error("Ya se está leyendo otra novela. Espera a que termine o pulsa «Cancelar» en la franja de arriba.");
    }
    throw error;
  }
  return followTask(started.task_id, options);
}

function cancelTask() {
  if (state.taskId) api(`/api/tasks/${state.taskId}/cancel`, {});
}
$("status-cancel").addEventListener("click", cancelTask);

/** After a page reload, pick up a task that is still running on the server. */
async function resumeRunningTask() {
  const { task } = await api("/api/tasks/current").catch(() => ({ task: null }));
  if (task) await followTask(task.id).catch(() => null);
}

// --- Step 1 · Address ------------------------------------------------------------

$("start-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("start-error").hidden = true;
  state.url = $("url").value.trim();
  try {
    const result = await runTask("/api/analyze", { url: state.url });
    if (result) applyAnalysis(result, true);
  } catch (error) {
    $("start-error").textContent = error.message;
    $("start-error").hidden = false;
  }
});

function applyAnalysis(result, fresh) {
  state.chapters = result.chapters.map((chapter) => ({ ...chapter, selected: true }));
  state.chapterListSelector = result.chapter_list_selector;
  state.paginationPattern = result.pagination_pattern;
  state.contentSelector = result.content_selector;
  state.current = null;
  if (fresh) {
    $("book-title").value = result.book.title;
    $("book-author").value = result.book.author;
    $("site-name").value = result.site_name || "";
    state.language = result.book.language;
    setCover(result.cover || "");
  }
  applyCheck(result.summary);
  renderContentState();
  if (result.content_selector && result.content_consistent === false) {
    toast("El texto no se lee igual en todos los capítulos de prueba. Pulsa «Probar 3 capítulos» antes de crear el EPUB.");
  }
  renderChapters();
  clearPreview();
  $("test-results").hidden = true;
  showScreen("review");
  if (result.sample) showPreview(result.sample, 1);
}

/** Unfinished downloads: shown on the start screen so nothing has to be started over. */
async function loadUnfinished() {
  let jobs = [];
  try {
    jobs = (await api("/api/jobs")).jobs;
  } catch (error) {
    jobs = [];
  }
  const list = $("unfinished-list");
  list.textContent = "";
  jobs.forEach((job) => {
    const item = document.createElement("li");
    const text = document.createElement("div");
    const name = document.createElement("strong");
    name.textContent = job.title || "Novela sin título";
    const detail = document.createElement("span");
    detail.className = "muted";
    detail.textContent = `${number(job.saved)} de ${number(job.total)} capítulos guardados` + (job.site_name ? ` · ${job.site_name}` : "");
    text.append(name, detail);

    const actions = document.createElement("div");
    actions.className = "actions";
    const resume = document.createElement("button");
    resume.className = "primary";
    resume.type = "button";
    resume.textContent = "Continuar";
    resume.addEventListener("click", () => enqueue(`/api/jobs/${job.id}/resume`, {}));
    const discard = document.createElement("button");
    discard.className = "secondary";
    discard.type = "button";
    discard.textContent = "Descartar";
    discard.addEventListener("click", async () => {
      if (discard.dataset.sure !== "1") {
        discard.dataset.sure = "1";
        discard.textContent = "¿Seguro?";
        return;
      }
      try {
        await api(`/api/jobs/${job.id}`, undefined, "DELETE");
      } catch (error) {
        toast(error.message);
      }
      loadUnfinished();
    });
    actions.append(resume, discard);
    item.append(text, actions);
    list.append(item);
  });
  $("unfinished").hidden = jobs.length === 0;
}

// --- Step 2 · Review ----------------------------------------------------------------

function renderChapters() {
  const body = $("chapters-body");
  body.textContent = "";
  state.chapters.forEach((chapter, index) => {
    const row = document.createElement("tr");
    row.className = (chapter.selected ? "" : "off ") + (index === state.current ? "selected" : "");
    row.dataset.index = index;

    const check = document.createElement("td");
    check.className = "check";
    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = chapter.selected;
    box.setAttribute("aria-label", `Incluir ${chapter.title || "capítulo " + (index + 1)}`);
    check.append(box);

    const num = document.createElement("td");
    num.className = "num";
    num.textContent = index + 1;

    const title = document.createElement("td");
    title.className = "title-cell";
    title.textContent = chapter.title || "(sin título)";
    title.title = chapter.title;

    const flag = document.createElement("td");
    flag.className = "flag";
    if (chapter.warnings && chapter.warnings.length) {
      const tag = document.createElement("span");
      tag.className = "tag";
      tag.textContent = chapter.warnings[0];
      tag.title = chapter.warnings.join(" · ");
      flag.append(tag);
    }

    row.append(check, num, title, flag);
    body.append(row);
  });
  updateSummary();
}

function updateSummary() {
  const total = state.chapters.length;
  const selected = state.chapters.filter((c) => c.selected).length;
  const warnings = state.chapters.filter((c) => c.warnings && c.warnings.length).length;
  $("chapters-summary").textContent =
    `${number(total)} capítulos` + (warnings ? ` · ${number(warnings)} con aviso` : "");
  $("bar-count").textContent = `${number(selected)} de ${number(total)} capítulos seleccionados`;
  $("select-all").checked = selected === total;
  $("select-all").indeterminate = selected > 0 && selected < total;
  updateReviewButtons();
}

function updateReviewButtons() {
  const selected = state.chapters.filter((c) => c.selected).length;
  const hasText = Boolean(state.contentSelector);
  $("create").disabled = !selected || !hasText;
  $("test").disabled = !selected || !hasText;
}

function renderContentState() {
  const el = $("content-state");
  el.className = "state " + (state.contentSelector ? "ok" : "bad");
  el.textContent = state.contentSelector ? "Detectado" : "No encontrado";
}

function applyCheck(summary) {
  $("reversed-note").hidden = !summary.reversed;
}

$("chapters-body").addEventListener("click", (event) => {
  const row = event.target.closest("tr");
  if (!row || state.taskId) return;
  const index = Number(row.dataset.index);
  if (event.target.type === "checkbox") {
    state.chapters[index].selected = event.target.checked;
    row.classList.toggle("off", !event.target.checked);
    updateSummary();
    return;
  }
  previewChapters([index]).then((results) => results && showPreview(results[0], index));
});

$("select-all").addEventListener("change", (event) => {
  state.chapters.forEach((chapter) => (chapter.selected = event.target.checked));
  renderChapters();
});

async function reverseOrder() {
  state.chapters.reverse();
  state.current = null;
  try {
    const check = await api("/api/check", { chapters: state.chapters.map(({ title, url }) => ({ title, url })) });
    state.chapters.forEach((chapter, i) => Object.assign(chapter, check.chapters[i]));
    applyCheck({ ...check.summary, reversed: false });
  } catch (error) {
    $("reversed-note").hidden = true;
  }
  renderChapters();
}
$("reverse").addEventListener("click", reverseOrder);
$("reverse-note").addEventListener("click", reverseOrder);

$("review-cancel").addEventListener("click", () => {
  state.chapters = [];
  clearPreview();
  showScreen("start");
});

// Cover ----------------------------------------------------------------------------------

function setCover(dataUri) {
  state.cover = dataUri;
  const box = $("cover-img");
  box.hidden = !dataUri;
  box.style.backgroundImage = dataUri ? `url("${dataUri}")` : "";
  $("cover-empty").hidden = Boolean(dataUri);
  $("cover-remove").hidden = !dataUri;
}

$("cover-change").addEventListener("click", () => $("cover-file").click());
$("cover-remove").addEventListener("click", () => setCover(""));
$("cover-file").addEventListener("change", (event) => {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file) return;
  if (file.size > MAX_COVER_BYTES) return toast("Esa imagen pesa demasiado. Elige una de menos de 10 MB.");
  const reader = new FileReader();
  reader.onload = () => setCover(String(reader.result));
  reader.onerror = () => toast("No se pudo leer esa imagen.");
  reader.readAsDataURL(file);
});

// Preview ------------------------------------------------------------------------------

function clearPreview() {
  $("preview-frame").hidden = true;
  $("preview-warning").hidden = true;
  $("preview-empty").hidden = false;
  $("preview-meta").textContent = "";
}

function showPreview(sample, index) {
  state.current = index;
  document.querySelectorAll("#chapters-body tr").forEach((row) => row.classList.toggle("selected", Number(row.dataset.index) === index));
  $("preview-empty").hidden = true;
  $("preview-meta").textContent = `${number(sample.chars)} caracteres`;
  $("preview-warning").hidden = sample.ok;
  if (!sample.ok) $("preview-warning").textContent = `Este capítulo no se leyó bien: ${sample.reason.toLowerCase()}.`;
  $("preview-frame").hidden = !sample.document;
  $("preview-frame").srcdoc = sample.document;
}

async function previewChapters(indexes) {
  const items = indexes.map((i) => ({ title: state.chapters[i].title, url: state.chapters[i].url }));
  try {
    return await runTask(
      "/api/preview",
      { content_selector: state.contentSelector, chapters: items, indexes },
    );
  } catch (error) {
    toast(error.message);
    return null;
  }
}

$("test").addEventListener("click", async () => {
  const picked = state.chapters.map((c, i) => (c.selected ? i : -1)).filter((i) => i >= 0);
  const indexes = [...new Set([picked[0], picked[Math.floor(picked.length / 2)], picked[picked.length - 1]])];
  const results = await previewChapters(indexes);
  if (!results) return;

  const list = $("test-results");
  list.textContent = "";
  results.forEach((result) => {
    const item = document.createElement("li");
    item.className = result.ok ? "" : "fail";
    const name = document.createElement("span");
    name.textContent = `${result.index + 1}. ${result.title || "(sin título)"}`;
    const status = document.createElement("span");
    status.textContent = result.ok ? `${number(result.chars)} caracteres` : result.reason;
    item.append(name, status);
    item.addEventListener("click", () => showPreview(result, result.index));
    list.append(item);
  });
  list.hidden = false;
  const firstProblem = results.find((r) => !r.ok) || results[0];
  showPreview(firstProblem, firstProblem.index);
});

// Fixing a selection in the browser window --------------------------------------------------

async function pickInBrowser(kind, url) {
  try {
    const result = await runTask("/api/pick", { kind, url });
    return result && !result.cancelled ? result.selector : null;
  } catch (error) {
    toast(error.message);
    return null;
  }
}

$("fix-list").addEventListener("click", async () => {
  const selector = await pickInBrowser("list", state.url);
  if (!selector) return;
  try {
    const result = await runTask("/api/analyze", {
      url: state.url,
      chapter_list_selector: selector,
      content_selector: state.contentSelector,
    });
    if (result) applyAnalysis(result, false);
  } catch (error) {
    toast(error.message);
  }
});

$("fix-content").addEventListener("click", async () => {
  const index = state.current ?? Math.min(1, state.chapters.length - 1);
  const selector = await pickInBrowser("content", state.chapters[index].url);
  if (!selector) return;
  state.contentSelector = selector;
  renderContentState();
  updateReviewButtons();
  const results = await previewChapters([index]);
  if (results) showPreview(results[0], index);
});

// --- Step 3 · Download ----------------------------------------------------------------------------

function downloadPayload() {
  return {
    chapters: state.chapters.filter((c) => c.selected).map(({ title, url }) => ({ title, url })),
    content_selector: state.contentSelector,
    chapter_list_selector: state.chapterListSelector,
    pagination_pattern: state.paginationPattern,
    cover: state.cover,
    source: { site_name: $("site-name").value.trim(), url: state.url },
    book: {
      title: $("book-title").value.trim(),
      author: $("book-author").value.trim(),
      language: state.language,
    },
  };
}

/** Add a book to the download queue and show the Descargas screen. */
async function enqueue(path, body) {
  try {
    await api(path, body);
  } catch (error) {
    toast(error.message);
    return;
  }
  showScreen("download");
  if (window.refreshQueue) window.refreshQueue();
}

$("create").addEventListener("click", () => enqueue("/api/download", downloadPayload()));

// --- E-mail ---------------------------------------------------------------------------------------

function showMailResult(element, message, ok) {
  element.textContent = message;
  element.className = "message " + (ok ? "good" : "bad");
  element.hidden = false;
}

// Settings dialog ---------------------------------------------------------------------------------

function presetFor(email) {
  const domain = (email.split("@")[1] || "").trim().toLowerCase();
  return state.presets.find((preset) => preset.domains.includes(domain)) || null;
}

function updateSettingsHelp() {
  const email = $("set-email").value.trim();
  const preset = presetFor(email);
  const custom = Boolean(email.includes("@") && !preset);
  $("set-custom").hidden = !custom;
  $("set-help-link").hidden = !preset;
  if (preset) {
    $("set-help").textContent = `${preset.help} Es una clave especial de 16 letras, distinta de tu contraseña normal.`;
    $("set-help-link").textContent = `Crear la contraseña de aplicación de ${preset.label}`;
    $("set-help-link").dataset.url = preset.help_url;
  } else if (custom) {
    $("set-help").textContent =
      "Usa la contraseña de tu correo o, si tiene verificación en dos pasos, una contraseña de aplicación. Pide a tu proveedor los datos del servidor SMTP.";
  } else {
    $("set-help").textContent = "Funciona con Gmail, Outlook, iCloud, Yahoo y cualquier otro correo.";
  }
}

async function openSettings() {
  await loadSettings();
  const mail = state.mail;
  $("set-email").value = mail.email;
  $("set-password").value = "";
  $("set-password").placeholder = mail.has_password ? "Ya guardada (déjalo vacío para conservarla)" : "";
  $("set-to").value = mail.to && mail.to !== mail.email ? mail.to : "";
  $("set-host").value = mail.provider === "custom" ? mail.host : "";
  $("set-port").value = mail.provider === "custom" && mail.port ? mail.port : "";
  $("set-security").value = mail.security || "ssl";
  $("set-message").hidden = true;
  updateSettingsHelp();
  $("settings-dialog").showModal();
}

async function loadSettings() {
  try {
    const data = await api("/api/settings");
    state.mail = data.mail;
    state.presets = data.presets;
  } catch (error) {
    toast(error.message);
  }
}

async function saveSettings() {
  const email = $("set-email").value.trim();
  const preset = presetFor(email);
  const body = {
    email,
    password: $("set-password").value,
    to: $("set-to").value.trim(),
    provider: preset ? preset.key : "custom",
    host: $("set-host").value.trim(),
    port: $("set-port").value.trim(),
    security: $("set-security").value,
  };
  const data = await api("/api/settings", body);
  state.mail = data.mail;
  $("set-password").value = "";
  $("set-password").placeholder = "Ya guardada (déjalo vacío para conservarla)";
  if (window.refreshQueue) window.refreshQueue();
}

$("open-settings").addEventListener("click", openSettings);
$("set-email").addEventListener("input", updateSettingsHelp);
$("set-close").addEventListener("click", () => $("settings-dialog").close());
$("set-help-link").addEventListener("click", (event) => {
  api("/api/open-url", { url: event.currentTarget.dataset.url }).catch((e) => toast(e.message));
});
$("set-save").addEventListener("click", async () => {
  try {
    await saveSettings();
    showMailResult($("set-message"), "Guardado.", true);
  } catch (error) {
    showMailResult($("set-message"), error.message, false);
  }
});
$("set-test").addEventListener("click", async () => {
  const button = $("set-test");
  button.disabled = true;
  try {
    await saveSettings();
    showMailResult($("set-message"), "Enviando un correo de prueba…", true);
    const result = await api("/api/settings/test", {});
    showMailResult($("set-message"), `Listo: te hemos enviado un correo de prueba a ${result.sent_to}.`, true);
  } catch (error) {
    showMailResult($("set-message"), error.message, false);
  } finally {
    button.disabled = false;
  }
});

// --- Updates ----------------------------------------------------------------------------------------

async function checkForUpdate() {
  try {
    const update = await api("/api/update");
    if (!update.available) return;
    $("update-text").textContent = `Hay una versión nueva de EPUBGenerator (${update.version}).`;
    $("update").hidden = false;
  } catch (error) {
    // No news is fine.
  }
}
$("update-later").addEventListener("click", () => ($("update").hidden = true));
$("update-install").addEventListener("click", async () => {
  const button = $("update-install");
  button.disabled = true;
  $("update-text").textContent = "Descargando la actualización…";
  try {
    const result = await api("/api/update/install", {});
    $("update-text").textContent =
      result.outcome === "restart"
        ? "Instalando… la aplicación se cerrará y volverá a abrirse sola."
        : "Se ha abierto el instalador: arrastra EPUBGenerator a Aplicaciones para terminar.";
  } catch (error) {
    $("update-text").textContent = error.message;
    button.disabled = false;
  }
});

// --- Start ------------------------------------------------------------------------------------------

async function init() {
  showScreen("start");
  try {
    const info = await api("/api/info");
    state.desktop = info.desktop;
    $("version").textContent = `EPUBGenerator ${info.version}`;
  } catch (error) {
    // The page still works; it just shows the browser-style download link.
  }
  await loadSettings();
  checkForUpdate();
  resumeRunningTask();
}
init();
