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
  for (const screen of ["start", "review", "download"]) $(`screen-${screen}`).hidden = screen !== name;
  const step = { start: "1", review: "2", download: "3" }[name];
  document.querySelectorAll(".steps li").forEach((li) => li.classList.toggle("current", li.dataset.step === step));
  if (name === "start") loadUnfinished();
}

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
  document.querySelectorAll("main button:not(.link), #start-form input").forEach((el) => {
    if (el.id !== "download-cancel") el.disabled = busy;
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
      await followTask(error.taskId).catch(() => null);
      throw new Error("Había otra tarea en marcha. Ya terminó: vuelve a pulsar el botón.");
    }
    throw error;
  }
  return followTask(started.task_id, options);
}

function cancelTask() {
  if (state.taskId) api(`/api/tasks/${state.taskId}/cancel`, {});
}
$("status-cancel").addEventListener("click", cancelTask);
$("download-cancel").addEventListener("click", cancelTask);

/** After a page reload, pick up a task that is still running on the server. */
async function resumeRunningTask() {
  const { task } = await api("/api/tasks/current").catch(() => ({ task: null }));
  if (!task) return;
  if (task.kind === "download") {
    prepareDownloadScreen();
    try {
      const result = await followTask(task.id, { onUpdate: showProgress, showStatus: false });
      if (result) showDone(result);
      else downloadStopped("Descarga cancelada. Lo que ya estaba descargado se ha guardado.");
    } catch (error) {
      downloadFailed(error);
    }
    return;
  }
  await followTask(task.id).catch(() => null);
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
    resume.addEventListener("click", () => runDownload(`/api/jobs/${job.id}/resume`, {}));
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

function showProgress(task) {
  const percent = task.total ? (task.done / task.total) * 100 : 0;
  $("progress-fill").style.width = `${percent}%`;
  $("progress-text").textContent = task.total
    ? `${number(task.done)} de ${number(task.total)}` + (task.failed ? ` · ${number(task.failed)} sin leer` : "")
    : "Preparando…";
  $("progress-current").textContent = task.message;
}

function prepareDownloadScreen() {
  showScreen("download");
  $("download-working").hidden = false;
  $("download-done").hidden = true;
  $("download-error").hidden = true;
  $("download-back").hidden = true;
  showProgress({ done: 0, total: 0, message: "" });
}

function downloadFailed(error) {
  $("download-working").hidden = true;
  $("download-done").hidden = true;
  $("download-error").textContent = `${error.message} Lo que ya estaba descargado se ha guardado: puedes continuar desde el inicio.`;
  $("download-error").hidden = false;
  $("download-back").hidden = false;
}

function downloadStopped(message) {
  showScreen("start");
  toast(message);
}

async function runDownload(path, body) {
  prepareDownloadScreen();
  try {
    const result = await runTask(path, body, { onUpdate: showProgress, showStatus: false });
    if (!result) return downloadStopped("Descarga cancelada. Lo que ya estaba descargado se ha guardado: puedes continuar cuando quieras.");
    showDone(result);
  } catch (error) {
    downloadFailed(error);
  }
}

function showDone(result) {
  state.jobId = result.job_id;
  $("download-working").hidden = true;
  $("download-done").hidden = false;
  $("done-title").textContent = result.stopped ? "Descarga a medias" : "Tu EPUB está listo";
  $("done-text").textContent =
    `${number(result.saved)} de ${number(result.total)} capítulos guardados en el EPUB.` +
    (result.stopped ? ` ${result.stopped}` : "");
  $("done-path").textContent = result.output ? `Guardado en ${result.output}` : "";

  $("download-link").hidden = state.desktop;
  $("download-link").href = `/api/jobs/${result.job_id}/epub`;
  $("show-folder").hidden = !state.desktop;
  $("save-as").hidden = !state.desktop;
  renderMailPanel();

  const shown = result.failures.slice(0, 40);
  $("failures").hidden = result.missing === 0;
  if (result.missing) {
    $("failures-title").textContent =
      result.missing === 1 ? "Falta 1 capítulo" : `Faltan ${number(result.missing)} capítulos`;
    const list = $("failures-list");
    list.textContent = "";
    shown.forEach((failure) => {
      const item = document.createElement("li");
      item.className = "fail";
      const name = document.createElement("span");
      name.textContent = `${failure.index + 1}. ${failure.title}`;
      const reason = document.createElement("span");
      reason.textContent = failure.reason;
      item.append(name, reason);
      list.append(item);
    });
    list.hidden = shown.length === 0;
  }
}

$("create").addEventListener("click", () => runDownload("/api/download", downloadPayload()));
$("retry").addEventListener("click", () => runDownload(`/api/jobs/${state.jobId}/resume`, {}));
$("download-back").addEventListener("click", () => showScreen("start"));
$("restart").addEventListener("click", () => {
  $("url").value = "";
  showScreen("start");
});

$("show-folder").addEventListener("click", () => api(`/api/jobs/${state.jobId}/reveal`, {}).catch((e) => toast(e.message)));
$("save-as").addEventListener("click", async () => {
  try {
    const result = await api(`/api/jobs/${state.jobId}/save-as`, {});
    if (result.saved) toast(`Copia guardada en ${result.saved}`);
  } catch (error) {
    toast(error.message);
  }
});

// --- E-mail ---------------------------------------------------------------------------------------

function renderMailPanel() {
  const ready = state.mail.has_password && state.mail.email;
  $("mail-ready").hidden = !ready;
  $("mail-setup").hidden = Boolean(ready);
  $("mail-result").hidden = true;
  if (ready) $("mail-to").value = state.mail.to || state.mail.email;
}

function showMailResult(element, message, ok) {
  element.textContent = message;
  element.className = "message " + (ok ? "good" : "bad");
  element.hidden = false;
}

$("mail-send").addEventListener("click", async () => {
  const button = $("mail-send");
  button.disabled = true;
  button.textContent = "Enviando…";
  $("mail-result").hidden = true;
  try {
    const result = await api(`/api/jobs/${state.jobId}/email`, { to: $("mail-to").value.trim() });
    showMailResult($("mail-result"), `Enviado a ${result.sent_to}. Puede tardar un minuto en llegar.`, true);
  } catch (error) {
    showMailResult($("mail-result"), error.message, false);
  } finally {
    button.disabled = false;
    button.textContent = "Enviar";
  }
});
$("mail-configure").addEventListener("click", openSettings);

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
  if (!$("download-done").hidden) renderMailPanel();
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
