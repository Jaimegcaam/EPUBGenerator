(function() {
  let pickingMode = null;
  let highlightEl = null;
  let previewMode = null;
  let previewSelector = null;
  let previewElements = [];
  let widgetVisible = false;
  let listPickStage = null;
  let listContainer = null;

  function buildSelector(el) {
    if (!el || el === document.body || el === document.documentElement) return "body";
    if (el.id) return `#${el.id}`;
    if (el.className && typeof el.className === "string") {
      const classes = el.className.trim().split(/\s+/).filter(c => c && !c.startsWith("wte-"));
      if (classes.length > 0) {
        const sel = `${el.tagName.toLowerCase()}.${classes.join(".")}`;
        if (document.querySelectorAll(sel).length === 1) return sel;
      }
    }
    const path = [];
    let current = el;
    while (current && current !== document.body && current !== document.documentElement) {
      let segment = current.tagName.toLowerCase();
      if (current.id) {
        segment = `#${current.id}`;
        path.unshift(segment);
        break;
      }
      const parent = current.parentElement;
      if (parent) {
        const siblings = Array.from(parent.children).filter(s => s.tagName === current.tagName);
        if (siblings.length > 1) {
          const index = siblings.indexOf(current) + 1;
          segment += `:nth-of-type(${index})`;
        }
      }
      path.unshift(segment);
      current = current.parentElement;
    }
    return path.join(" > ");
  }

  function linkPattern(anchor) {
    try {
      const url = new URL(anchor.href, window.location.href);
      return {
        origin: url.origin,
        path: url.pathname.replace(/\/+/g, "/").replace(/\d+/g, "{number}"),
        queryKeys: Array.from(url.searchParams.keys()).sort().join("&"),
      };
    } catch (error) {
      return null;
    }
  }

  function looksLikeChapterContainer(el) {
    const marker = `${el.id || ""} ${typeof el.className === "string" ? el.className : ""}`.toLowerCase();
    return /chapter|chapters|chuong|chương|danh[-_ ]?sach|list|toc|episode/.test(marker);
  }

  function isSameChapterLink(anchor, sample, samplePattern) {
    if (anchor === sample || !anchor.href) return true;
    const pattern = linkPattern(anchor);
    if (!pattern || !samplePattern) return false;
    if (pattern.origin !== samplePattern.origin) return false;

    // This handles both ?chuong=1 and /chuong-1/ URL styles.
    if (pattern.path === samplePattern.path && pattern.queryKeys === samplePattern.queryKeys) {
      return true;
    }

    const text = (anchor.textContent || "").trim();
    return (
      pattern.path === samplePattern.path &&
      /(?:chapter|chap|chuong|chương)\s*[-_.:#]*\d+/i.test(text)
    );
  }

  function refineChapterContainerSelector(candidate, sample, samplePattern) {
    const container = document.querySelector(candidate.selector);
    if (!container) return candidate.selector;

    // Many sites render the chapter list in two columns, with one <ul> per
    // column. Prefer the shared list selector so picking a link in either
    // column does not save only that column's chapters.
    const listGroups = Array.from(container.querySelectorAll("ul, ol")).filter(list => {
      return Array.from(list.querySelectorAll("a[href]"))
        .some(anchor => isSameChapterLink(anchor, sample, samplePattern));
    });
    if (listGroups.length < 2) return candidate.selector;

    const groupedMatches = listGroups.reduce((total, list) => {
      return total + Array.from(list.querySelectorAll("a[href]"))
        .filter(anchor => isSameChapterLink(anchor, sample, samplePattern)).length;
    }, 0);
    if (groupedMatches !== candidate.matches) return candidate.selector;

    const first = listGroups[0];
    const tag = first.tagName.toLowerCase();
    const classes = typeof first.className === "string"
      ? first.className.trim().split(/\s+/).filter(Boolean)
      : [];
    const classSelector = classes.length ? `${tag}.${classes.join(".")}` : tag;
    if (container.querySelectorAll(classSelector).length === listGroups.length) {
      return `${candidate.selector} ${classSelector}`;
    }
    return `${candidate.selector} ${tag}`;
  }

  function findSampleChapterLink(container) {
    const anchors = Array.from(container.querySelectorAll("a[href]"));
    const chapterText = /(?:chapter|chap|chuong|chương)\s*[-_.:#]*\d+/i;
    const chapterPath = /(?:\/chuong[-_/]|[?&]chuong=)/i;
    return (
      anchors.find(anchor => chapterText.test((anchor.textContent || "").trim())) ||
      anchors.find(anchor => chapterPath.test(anchor.href || "")) ||
      null
    );
  }

  function findListContainer(el) {
    const candidates = [];
    let current = el;
    let depth = 0;

    while (current && current !== document.body && current !== document.documentElement) {
      const chapterLinks = Array.from(current.querySelectorAll("a[href]")).filter(anchor => {
        const text = (anchor.textContent || "").trim();
        return /(?:chapter|chap|chuong|chương)\s*[-_.:#]*\d+/i.test(text) ||
          /(?:\/chuong[-_/]|[?&]chuong=)/i.test(anchor.href || "");
      });
      if (chapterLinks.length > 1) {
        candidates.push({
          element: current,
          links: chapterLinks.length,
          named: looksLikeChapterContainer(current),
          depth,
        });
      }
      current = current.parentElement;
      depth += 1;
    }

    candidates.sort((a, b) => {
      if (a.named !== b.named) return b.named - a.named;
      if (a.links !== b.links) return b.links - a.links;
      return a.depth - b.depth;
    });
    return candidates[0] ? candidates[0].element : el;
  }

  function selectorFromPickedContainer(container, sample) {
    const containerSelector = buildSelector(container);
    const samplePattern = linkPattern(sample);
    const matches = Array.from(container.querySelectorAll("a[href]"))
      .filter(anchor => isSameChapterLink(anchor, sample, samplePattern));
    const candidate = {
      selector: containerSelector,
      matches: matches.length,
      total: matches.length,
      precision: 1,
      named: true,
      depth: 0,
    };
    const refinedSelector = refineChapterContainerSelector(candidate, sample, samplePattern);
    return `${refinedSelector} a`;
  }

  function findChapterListSelector(el) {
    const sample = el.closest ? el.closest("a[href]") : null;
    if (!sample) return buildSelector(el);

    const samplePattern = linkPattern(sample);
    const candidates = [];
    let current = sample.parentElement;
    let depth = 0;

    while (current && current !== document.body && current !== document.documentElement) {
      const anchors = Array.from(current.querySelectorAll("a[href]"));
      const matches = anchors.filter(anchor => isSameChapterLink(anchor, sample, samplePattern));

      if (matches.length > 1) {
        const selector = buildSelector(current);
        if (selector && selector !== "body") {
          candidates.push({
            selector,
            matches: matches.length,
            total: anchors.length,
            precision: matches.length / Math.max(anchors.length, 1),
            named: looksLikeChapterContainer(current),
            depth,
          });
        }
      }

      current = current.parentElement;
      depth += 1;
    }

    if (!candidates.length) return buildSelector(sample);

    // Prefer a named, precise container close to the clicked link. This picks
    // #result-danh-sach-chuong instead of a larger page wrapper containing
    // chapter links plus navigation links.
    candidates.sort((a, b) => {
      if (a.named !== b.named) return b.named - a.named;
      if (a.precision !== b.precision) return b.precision - a.precision;
      if (a.matches !== b.matches) return b.matches - a.matches;
      if (a.total !== b.total) return a.total - b.total;
      return a.depth - b.depth;
    });

    const refinedSelector = refineChapterContainerSelector(
      candidates[0],
      sample,
      samplePattern,
    );
    return `${refinedSelector} a`;
  }

  function getSelector(el, mode) {
    if (!el || el === document.body || el === document.documentElement) return "body";

    if (mode === "list") {
      const link = el.closest && el.closest("a[href]");
      if (link) return findChapterListSelector(link);

      // Let users click the list container itself. Find one chapter link
      // inside it and infer the complete link group automatically.
      const sample = findSampleChapterLink(el);
      if (sample) return findChapterListSelector(sample);
    }

    return buildSelector(el);
  }

  function onMouseOver(e) {
    if (!pickingMode) return;
    e.stopPropagation();
    if (highlightEl) {
      highlightEl.style.outline = highlightEl._prevOutline || "";
      highlightEl.style.backgroundColor = highlightEl._prevBg || "";
    }
    highlightEl = e.target;
    highlightEl._prevOutline = highlightEl.style.outline;
    highlightEl._prevBg = highlightEl.style.backgroundColor;
    highlightEl.style.outline = "3px solid #2563eb";
    highlightEl.style.backgroundColor = "rgba(37,99,235,0.15)";
  }

  function onMouseOut(e) {
    if (!pickingMode) return;
    e.stopPropagation();
  }

  function onClick(e) {
    if (!pickingMode) return;
    e.preventDefault();
    e.stopPropagation();
    const el = e.target;
    const mode = pickingMode;

    if (mode === "list" && listPickStage === "container") {
      listContainer = findListContainer(el);
      listPickStage = "sample";
      listContainer._wteListPickOutline = listContainer.style.outline;
      listContainer.style.outline = "3px solid #16a34a";
      const instruction = document.querySelector("#wte-picker-banner span");
      if (instruction) {
        instruction.innerHTML = "Step 2/2: Click one chapter inside the selected list. The extension will select all chapters.<br><small>Press <b>Esc</b> to cancel.</small>";
      }
      return;
    }

    if (mode === "list" && listPickStage === "sample") {
      const sample = el.closest && el.closest("a[href]");
      if (!sample || !listContainer || !listContainer.contains(sample)) return;
      const selector = selectorFromPickedContainer(listContainer, sample);
      listPickStage = null;
      exitPicker();
      showPreview(selector, mode);
      return;
    }

    const selector = getSelector(el, mode);
    exitPicker();
    showPreview(selector, mode);
  }

  function onKeydown(e) {
    if (e.key === "Escape") {
      if (previewMode) {
        exitPreview();
      } else {
        exitPicker();
      }
    }
  }

  function exitPicker() {
    pickingMode = null;
    document.removeEventListener("mouseover", onMouseOver, true);
    document.removeEventListener("mouseout", onMouseOut, true);
    document.removeEventListener("click", onClick, true);
    document.removeEventListener("keydown", onKeydown, true);
    if (highlightEl) {
      highlightEl.style.outline = highlightEl._prevOutline || "";
      highlightEl.style.backgroundColor = highlightEl._prevBg || "";
      highlightEl = null;
    }
    if (listContainer) {
      listContainer.style.outline = listContainer._wteListPickOutline || "";
      delete listContainer._wteListPickOutline;
      listContainer = null;
    }
    listPickStage = null;
    const banner = document.getElementById("wte-picker-banner");
    if (banner) banner.remove();
    document.body.style.cursor = "";
  }

  function showPreview(selector, mode = "content") {
    previewMode = mode;
    previewSelector = selector;
    pickingMode = null;
    
    const elements = document.querySelectorAll(selector);
    previewElements = Array.from(elements);
    
    previewElements.forEach(el => {
      el._wtePrevOutline = el.style.outline;
      el._wtePrevBg = el.style.backgroundColor;
      el.style.outline = "3px solid #16a34a";
      el.style.backgroundColor = "rgba(22,163,74,0.15)";
    });
    
    const banner = document.createElement("div");
    banner.id = "wte-picker-banner";
    const count = previewElements.length;
    const countColor = count > 1 ? "#22c55e" : "#ef4444";
    const countText = count > 1 ? `${count} elements found` : `${count} element (may be too specific)`;
    const confirmDisabled = count === 0 ? "disabled" : "";
    banner.innerHTML = `
      <div style="background:#1f2937;color:white;padding:12px 16px;border-radius:8px;
                  font-family:sans-serif;font-size:13px;display:flex;align-items:center;gap:12px;
                  box-shadow:0 4px 12px rgba(0,0,0,0.3);max-width:600px;">
        <span style="background:${countColor};color:white;padding:2px 8px;border-radius:4px;font-weight:600;font-size:12px;">
          ${countText}
        </span>
        <code style="background:#374151;padding:4px 8px;border-radius:4px;font-size:11px;word-break:break-all;flex:1;">
          ${selector}
        </code>
        <button id="wte-confirm-pick"
                style="background:#16a34a;color:white;border:none;padding:6px 16px;
                       border-radius:4px;cursor:pointer;font-weight:600;font-size:12px;white-space:nowrap;"
                ${confirmDisabled}>
          Confirm
        </button>
        <button id="wte-cancel-pick"
                style="background:#6b7280;color:white;border:none;padding:6px 12px;
                       border-radius:4px;cursor:pointer;font-size:12px;white-space:nowrap;">
          Retry
        </button>
      </div>
    `;
    banner.style.cssText = `position:fixed;top:12px;left:50%;transform:translateX(-50%);z-index:2147483647;`;
    document.body.appendChild(banner);
    
    document.getElementById("wte-confirm-pick").addEventListener("click", confirmPick);
    document.getElementById("wte-cancel-pick").addEventListener("click", exitPreview);
  }

  function confirmPick() {
    const selector = previewSelector;
    const type = previewMode;
    exitPreview();
    
    chrome.storage.local.set({
      pickedElement: {
        selector: selector,
        type: type,
        url: window.location.href,
        timestamp: Date.now()
      }
    });
    
    chrome.runtime.sendMessage({
      action: "elementPicked",
      selector: selector,
      type: type,
      url: window.location.href,
    });
  }

  function exitPreview() {
    previewElements.forEach(el => {
      el.style.outline = el._wtePrevOutline || "";
      el.style.backgroundColor = el._wtePrevBg || "";
    });
    previewElements = [];
    previewMode = null;
    previewSelector = null;
    const banner = document.getElementById("wte-picker-banner");
    if (banner) banner.remove();
  }

  function startPicker(type) {
    pickingMode = type;
    listPickStage = type === "list" ? "container" : null;
    listContainer = null;
    document.addEventListener("mouseover", onMouseOver, true);
    document.addEventListener("mouseout", onMouseOut, true);
    document.addEventListener("click", onClick, true);
    document.addEventListener("keydown", onKeydown, true);
    document.body.style.cursor = "crosshair";
    const banner = document.createElement("div");
    banner.id = "wte-picker-banner";
    const instruction = type === "list"
      ? "Step 1/2: Click the block containing the full chapter list."
      : "Click the main chapter content area. The extension will select the full content.";
    banner.innerHTML = `
      <div style="background:#2563eb;color:white;padding:8px 16px;border-radius:8px;
                  font-family:sans-serif;font-size:14px;display:flex;align-items:center;gap:12px;
                  box-shadow:0 4px 12px rgba(0,0,0,0.3);">
        <span>${instruction}<br><small>Press <b>Esc</b> to cancel.</small></span>
        <button id="wte-picker-cancel"
                style="background:white;color:#2563eb;border:none;padding:4px 12px;
                       border-radius:4px;cursor:pointer;font-weight:600;">Cancel</button>
      </div>
    `;
    banner.style.cssText = `position:fixed;top:12px;left:50%;transform:translateX(-50%);z-index:2147483647;`;
    document.body.appendChild(banner);
    document.getElementById("wte-picker-cancel").addEventListener("click", exitPicker);
  }

  function createWidget() {
    const widget = document.createElement("div");
    widget.id = "wte-widget";
    widget.innerHTML = `
      <div id="wte-widget-toggle" style="
        width:48px;height:48px;border-radius:50%;background:#2563eb;color:white;
        display:flex;align-items:center;justify-content:center;cursor:pointer;
        box-shadow:0 4px 12px rgba(0,0,0,0.3);font-size:20px;font-weight:bold;
        transition:transform 0.2s;">
        W
      </div>
      <div id="wte-widget-panel" style="
        display:none;position:absolute;bottom:56px;right:0;width:200px;
        background:white;border-radius:8px;box-shadow:0 4px 12px rgba(0,0,0,0.2);
        padding:12px;font-family:sans-serif;">
        <div style="font-size:13px;font-weight:600;margin-bottom:8px;color:#1f2937;">
          WebNovelCrawler
        </div>
        <button id="wte-pick-content" style="
          width:100%;padding:8px;margin-bottom:6px;background:#2563eb;color:white;
          border:none;border-radius:4px;cursor:pointer;font-size:12px;font-weight:500;">
          Pick Content
        </button>
        <button id="wte-pick-list" style="
          width:100%;padding:8px;background:#16a34a;color:white;
          border:none;border-radius:4px;cursor:pointer;font-size:12px;font-weight:500;">
          Pick Chapter List
        </button>
      </div>
    `;
    widget.style.cssText = `
      position:fixed;bottom:20px;right:20px;z-index:2147483647;
    `;
    document.body.appendChild(widget);

    const toggle = document.getElementById("wte-widget-toggle");
    const panel = document.getElementById("wte-widget-panel");
    const pickContent = document.getElementById("wte-pick-content");
    const pickList = document.getElementById("wte-pick-list");

    toggle.addEventListener("click", () => {
      widgetVisible = !widgetVisible;
      panel.style.display = widgetVisible ? "block" : "none";
    });

    pickContent.addEventListener("click", () => {
      startPicker("content");
    });

    pickList.addEventListener("click", () => {
      startPicker("list");
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", createWidget);
  } else {
    createWidget();
  }
})();
