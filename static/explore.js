"use strict";

// Explorar: move around the catalogue of a website (sections such as "Popular" or "Latest", genres, search) without
// leaving the app. Choosing a novel hands its address to the normal flow. Uses helpers from app.js.

(() => {
  const LANGUAGES = { es: "Español", en: "English" };
  const view = { sites: [], site: null, mode: null, page: 1, loading: false, more: false, loaded: false };

  const remember = (value) => { try { localStorage.setItem("epubgen.site", value); } catch (e) { /* optional */ } };
  const recall = () => { try { return localStorage.getItem("epubgen.site") || ""; } catch (e) { return ""; } };

  function message(text, kind) {
    const box = $("search-message");
    box.hidden = !text;
    box.textContent = text || "";
    box.className = "message" + (kind ? ` ${kind}` : "");
  }

  function pressed(container, index) {
    container.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(Number(b.dataset.index) === index)));
  }

  function renderSections() {
    const box = $("section-chips");
    box.textContent = "";
    (view.site.sections || []).forEach((section, index) => {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "chip secondary";
      chip.dataset.index = index;
      chip.textContent = section.label;
      chip.setAttribute("aria-pressed", "false");
      chip.addEventListener("click", () => {
        $("genre-select").value = "";
        $("search-q").value = "";
        go({ type: "section", index });
      });
      box.append(chip);
    });
  }

  function renderGenres() {
    const select = $("genre-select");
    select.textContent = "";
    const first = document.createElement("option");
    first.value = "";
    first.textContent = "Todos los géneros";
    select.append(first);
    (view.site.genres || []).forEach((genre, index) => {
      const option = document.createElement("option");
      option.value = String(index);
      option.textContent = genre.label;
      select.append(option);
    });
    $("genre-box").hidden = !(view.site.genres || []).length;
  }

  function selectSite(id) {
    view.site = view.sites.find((s) => s.id === id) || view.sites[0];
    remember(view.site.id);
    document.querySelectorAll("#site-chips .chip").forEach((chip) => chip.setAttribute("aria-pressed", String(chip.dataset.site === view.site.id)));
    $("site-note").hidden = !view.site.note;
    $("site-note").textContent = view.site.note || "";
    $("search-form").hidden = !view.site.search;
    $("search-q").value = "";
    renderSections();
    renderGenres();
    $("results").textContent = "";
    $("load-more").hidden = true;
    message("");
    if (view.site.sections && view.site.sections.length) go({ type: "section", index: 0 });
  }

  function renderSites() {
    const box = $("site-chips");
    box.textContent = "";
    for (const lang of Object.keys(LANGUAGES)) {
      const group = view.sites.filter((s) => s.lang === lang);
      if (!group.length) continue;
      const label = document.createElement("span");
      label.className = "lang";
      label.textContent = LANGUAGES[lang];
      box.append(label);
      group.forEach((site) => {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "chip secondary";
        chip.dataset.site = site.id;
        chip.textContent = site.name;
        chip.setAttribute("aria-pressed", "false");
        chip.addEventListener("click", () => selectSite(site.id));
        box.append(chip);
      });
    }
  }

  function card(novel) {
    const item = document.createElement("li");
    const open = document.createElement("button");
    open.type = "button";
    open.className = "novel";
    open.title = novel.title;
    const fallback = () => {
      const box = document.createElement("span");
      box.className = "novel-cover novel-fallback";
      box.textContent = novel.title;
      return box;
    };
    if (novel.cover) {
      const img = document.createElement("img");
      img.className = "novel-cover";
      img.alt = "";
      img.loading = "lazy";
      img.referrerPolicy = "no-referrer";
      img.src = novel.cover;
      img.addEventListener("error", () => img.replaceWith(fallback()));
      open.append(img);
    } else {
      open.append(fallback());
    }
    const title = document.createElement("span");
    title.className = "novel-title";
    title.textContent = novel.title;
    open.append(title);
    open.addEventListener("click", () => {
      $("url").value = novel.url;
      showScreen("start");
      $("start-form").requestSubmit();
    });
    item.append(open);
    return item;
  }

  function body(mode, page) {
    const data = { site: view.site.id, page };
    if (mode.type === "search") data.query = mode.query;
    else data[mode.type] = mode.index;
    return data;
  }

  /** Show page 1 of *mode* (a section, a genre or a search), replacing what is on screen. */
  function go(mode) {
    view.mode = mode;
    view.page = 1;
    pressed($("section-chips"), mode.type === "section" ? mode.index : -1);
    $("results").textContent = "";
    $("load-more").hidden = true;
    return load();
  }

  async function load() {
    if (view.loading || !view.mode) return;
    view.loading = true;
    message("");
    $("load-more").disabled = true;
    try {
      const results = await runTask("/api/search", body(view.mode, view.page));
      if (results === null) return;
      const known = new Set([...$("results").querySelectorAll(".novel")].map((n) => n.title));
      const fresh = results.filter((novel) => !known.has(novel.title));
      fresh.forEach((novel) => $("results").append(card(novel)));
      const paged = view.mode.type !== "search";
      view.more = paged && fresh.length > 0;
      $("load-more").hidden = !view.more;
      if (!$("results").children.length) {
        message("No encontré novelas aquí. Prueba con otra sección, otro género u otra web.", "warn");
      } else if (view.page > 1 && !fresh.length) {
        message("No hay más novelas en esta lista.", "warn");
      }
    } catch (error) {
      message(error.message, "bad");
      if (view.page > 1) view.page -= 1;
    } finally {
      view.loading = false;
      $("load-more").disabled = false;
    }
  }

  $("genre-select").addEventListener("change", (event) => {
    $("search-q").value = "";
    if (event.target.value === "") go({ type: "section", index: 0 });
    else go({ type: "genre", index: Number(event.target.value) });
  });
  $("search-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const query = $("search-q").value.trim();
    if (!query) return message("Escribe el nombre de la novela.", "warn");
    $("genre-select").value = "";
    go({ type: "search", query });
  });
  $("load-more").addEventListener("click", () => {
    view.page += 1;
    load();
  });

  async function init() {
    try {
      view.sites = (await api("/api/catalog")).sites;
    } catch (error) {
      view.sites = [];
    }
    document.querySelectorAll("[data-goto=explore]").forEach((b) => (b.hidden = view.sites.length === 0));
    if (!view.sites.length) return;
    renderSites();
    view.site = view.sites.find((s) => s.id === recall()) || view.sites[0];
    view.loaded = false;
  }

  // The first time the screen opens, show the default section of the chosen site.
  window.addEventListener("screenchange", (event) => {
    if (event.detail === "explore" && view.site && !view.loaded) {
      view.loaded = true;
      selectSite(view.site.id);
    }
  });

  init();
})();
