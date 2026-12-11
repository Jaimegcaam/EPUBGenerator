"use strict";

// Visual-only helper for the "Imprenta" design: draws the placeholder cover of the Review screen with the book's real
// title and author. It reads what app.js already puts on the page and changes no behaviour.

(() => {
  const $ = (id) => document.getElementById(id);

  function span(className, text) {
    const el = document.createElement("span");
    el.className = className;
    el.textContent = text;
    return el;
  }

  function drawCover() {
    const box = $("cover-empty");
    if (box.hidden) return;
    const title = $("book-title").value.trim() || "Sin título";
    box.textContent = "";
    box.append(span("c-kicker", "EPUB"), span("c-title", title), span("c-author", $("book-author").value.trim()));
  }

  const watch = (id, options) => new MutationObserver(drawCover).observe($(id), options);
  watch("screen-review", { attributes: true, attributeFilter: ["hidden"] });
  watch("cover-img", { attributes: true, attributeFilter: ["hidden", "style"] });
  watch("cover-empty", { attributes: true, attributeFilter: ["hidden"] });
  $("book-title").addEventListener("input", drawCover);
  $("book-author").addEventListener("input", drawCover);
  drawCover();
})();
