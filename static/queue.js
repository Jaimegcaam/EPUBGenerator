"use strict";

// Descargas: every book being downloaded (or waiting, paused, finished) with its progress. Uses helpers from app.js.

(() => {
  const STATE_TEXT = {
    queued: "En cola",
    running: "Descargando",
    paused: "Pausada",
    error: "Se detuvo",
    done: "Lista",
  };
  const items = new Map();        // job id -> {li, signature}
  let timer = null;
  let lastActive = 0;

  const el = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };

  function button(label, className, onClick) {
    const b = el("button", `${className} q-btn small`, label);
    b.type = "button";
    b.addEventListener("click", onClick);
    return b;
  }

  async function act(promise) {
    try {
      await promise;
    } catch (error) {
      toast(error.message);
    }
    refresh();
  }

  function mailPanel(job) {
    const panel = el("div", "job-mail");
    const row = el("div", "inline");
    const input = el("input");
    input.type = "text";
    input.value = state.mail.to || state.mail.email || "";
    input.setAttribute("aria-label", "Enviar a");
    input.spellcheck = false;
    const send = button("Enviar", "primary", async () => {
      send.disabled = true;
      send.textContent = "Enviando…";
      try {
        const result = await api(`/api/jobs/${job.id}/email`, { to: input.value.trim() });
        showMailResult(note, `Enviado a ${result.sent_to}. Puede tardar un minuto en llegar.`, true);
      } catch (error) {
        showMailResult(note, error.message, false);
      } finally {
        send.disabled = false;
        send.textContent = "Enviar";
      }
    });
    send.classList.remove("small");
    row.append(input, send);
    const note = el("p", "message");
    note.hidden = true;
    panel.append(row, el("p", "hint", "También puedes usar la dirección de tu Kindle."), note);
    return panel;
  }

  function discardButton(job) {
    const b = button("Descartar", "secondary", () => {
      if (b.dataset.sure !== "1") {
        b.dataset.sure = "1";
        b.textContent = "¿Seguro? Se borra lo descargado";
        return;
      }
      act(api(`/api/jobs/${job.id}`, undefined, "DELETE"));
    });
    return b;
  }

  function actionsFor(job, li) {
    const box = el("div", "actions job-actions");
    if (job.state === "queued" || job.state === "running") {
      box.append(button("Cancelar", "secondary", () => act(api(`/api/jobs/${job.id}/cancel`, {}))));
    } else if (job.state === "done") {
      if (state.desktop) {
        box.append(
          button("Abrir carpeta", "secondary", () => act(api(`/api/jobs/${job.id}/reveal`, {}))),
          button("Guardar una copia…", "secondary", async () => {
            try {
              const r = await api(`/api/jobs/${job.id}/save-as`, {});
              if (r.saved) toast(`Copia guardada en ${r.saved}`);
            } catch (error) {
              toast(error.message);
            }
          }),
        );
      } else {
        const link = el("a", "button secondary q-btn small", "Descargar EPUB");
        link.href = `/api/jobs/${job.id}/epub`;
        box.append(link);
      }
      box.append(
        button("Enviar por correo", "secondary", () => {
          if (!(state.mail.has_password && state.mail.email)) return openSettings();
          const open = li.querySelector(".job-mail");
          if (open) return open.remove();
          li.append(mailPanel(job));
        }),
      );
      box.append(button("Quitar de la lista", "link", () => act(api(`/api/jobs/${job.id}`, undefined, "DELETE"))));
    } else {
      box.append(
        ...(job.reanalyze && job.source_url
          ? [button("Analizar de nuevo", "primary", () => { $("url").value = job.source_url; showScreen("start"); $("start-form").requestSubmit(); })]
          : []),
        button("Continuar", job.reanalyze ? "secondary" : "primary", () => act(api(`/api/jobs/${job.id}/resume`, {}))),
        discardButton(job),
      );
    }
    return box;
  }

  function statusLine(job) {
    const pieces = [STATE_TEXT[job.state] || job.state];
    if (job.state !== "queued" || job.saved) pieces.push(`${number(job.saved)} de ${number(job.total)} capítulos`);
    if (job.failed && job.state === "running") pieces.push(`${number(job.failed)} sin leer`);
    return pieces.join(" · ");
  }

  function render(job) {
    const li = el("li", "job");
    li.dataset.state = job.state;
    const head = el("div", "job-head");
    const title = el("strong", "job-title", job.title || "Novela");
    head.append(title);
    if (job.site_name) head.append(el("span", "job-site", job.site_name));
    const status = el("p", "job-status", statusLine(job));
    const track = el("div", "progress");
    track.setAttribute("role", "progressbar");
    track.setAttribute("aria-valuemin", "0");
    track.setAttribute("aria-valuemax", String(job.total));
    track.setAttribute("aria-valuenow", String(job.saved));
    track.setAttribute("aria-label", `Progreso de ${job.title}`);
    const fill = el("div");
    fill.id = "";
    fill.className = "progress-fill";
    fill.style.width = `${job.total ? (job.saved / job.total) * 100 : 0}%`;
    track.append(fill);
    li.append(head, status, track);

    const detail = job.error || (job.blocked ? "La web pide una verificación: resuélvela en la ventana que se ha abierto." : job.message);
    if (detail) {
      const p = el("p", job.error || job.blocked ? "message bad" : "job-note", detail);
      li.append(p);
    }
    if (job.state !== "running" && job.state !== "queued" && job.missing && job.state !== "done") {
      li.append(el("p", "hint", `Faltan ${number(job.missing)} capítulos. «Continuar» descarga solo los que faltan.`));
    }
    if (job.state === "done" && job.failures.length) {
      li.append(el("p", "hint", `Faltan ${number(job.missing)} capítulos que la web no dejó leer. «Continuar» lo vuelve a intentar.`));
    }
    li.append(actionsFor(job, li));
    return li;
  }

  const signature = (job) => JSON.stringify([job.state, job.saved, job.total, job.message, job.error, job.failed, job.blocked, job.missing, job.finished, job.reanalyze]);

  function update(jobs) {
    const list = $("queue");
    const seen = new Set();
    jobs.forEach((job, position) => {
      seen.add(job.id);
      const known = items.get(job.id);
      const sig = signature(job);
      if (known && known.signature === sig) return;
      const open = known && known.li.querySelector(".job-mail");
      if (open && job.state === "done") return;          // do not disturb an e-mail being typed
      const li = render(job);
      if (known) known.li.replaceWith(li);
      else list.append(li);
      items.set(job.id, { li, signature: sig });
    });
    for (const [id, item] of items) {
      if (!seen.has(id)) {
        item.li.remove();
        items.delete(id);
      }
    }
    $("queue-empty").hidden = jobs.length > 0;
    const active = jobs.filter((j) => j.state === "queued" || j.state === "running").length;
    $("queue-count").textContent = active ? ` (${active})` : "";
    $("queue-summary").textContent = jobs.length
      ? `${jobs.length} ${jobs.length === 1 ? "libro" : "libros"}` + (active ? ` · ${active} en marcha` : "")
      : "";
    if (lastActive && !active) toast("Las descargas han terminado.");
    lastActive = active;
  }

  async function refresh() {
    try {
      update((await api("/api/queue")).jobs);
    } catch (error) {
      // the server is busy or restarting: try again on the next tick
    }
  }

  function schedule() {
    clearTimeout(timer);
    const onScreen = !$("screen-download").hidden;
    timer = setTimeout(async () => {
      if (!document.hidden) await refresh();
      schedule();
    }, onScreen || lastActive ? 1200 : 5000);
  }

  window.refreshQueue = refresh;
  window.addEventListener("screenchange", (event) => {
    if (event.detail === "download") refresh();
    schedule();
  });
  refresh();
  schedule();
})();
