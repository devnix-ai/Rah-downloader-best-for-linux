"use strict";
/* Rah page helper: the "Download this video" button over players, and link collection. */

(() => {
  if (window.__rahContent) return;
  window.__rahContent = true;
  const ext = globalThis.browser || globalThis.chrome;
  let enabled = true;
  let current = null;
  let hideTimer = 0;

  const host = document.createElement("rah-video-button");
  const shadow = host.attachShadow({mode: "closed"});
  shadow.innerHTML = `
    <style>
      :host { all: initial; }
      button { position: fixed; z-index: 2147483647; display: none; align-items: center; gap: 6px;
        font: 600 13px/1 system-ui, sans-serif; color: #12282a; background: #adffd6; border: 0;
        border-radius: 999px; padding: 7px 12px 7px 9px; cursor: pointer; box-shadow: 0 4px 16px #0006; }
      button:hover { background: #c9ffe6; }
      button:focus-visible { outline: 2px solid #fff; outline-offset: 2px; }
      svg { width: 16px; height: 16px; }
    </style>
    <button type="button" title="Download this video with Rah">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v11m-5-5 5 5 5-5M5 20h14" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/></svg>
      <span>Download this video</span>
    </button>`;
  const button = shadow.querySelector("button");

  function place(video) {
    const box = video.getBoundingClientRect();
    if (box.width < 240 || box.height < 135 || box.bottom < 0 || box.top > innerHeight) {
      hide();
      return;
    }
    current = video;
    if (!host.isConnected) (document.body || document.documentElement).append(host);
    button.style.display = "flex";
    button.style.top = `${Math.max(8, box.top + 10)}px`;
    button.style.left = `${Math.min(innerWidth - button.offsetWidth - 8, box.right - button.offsetWidth - 10)}px`;
  }

  function hide() {
    button.style.display = "none";
    current = null;
  }

  document.addEventListener("mouseover", event => {
    if (!enabled) return;
    const target = event.target;
    if (target === host) {
      clearTimeout(hideTimer);
      return;
    }
    const video = target instanceof HTMLVideoElement ? target : findVideoAt(event.clientX, event.clientY);
    if (video) {
      clearTimeout(hideTimer);
      place(video);
    } else if (current) {
      clearTimeout(hideTimer);
      hideTimer = setTimeout(hide, 1200);
    }
  }, true);

  function findVideoAt(x, y) {
    // Players often cover the <video> with controls, so look at what lies under the pointer.
    for (const element of document.elementsFromPoint(x, y)) {
      if (element instanceof HTMLVideoElement) return element;
    }
    return null;
  }

  addEventListener("scroll", () => current && place(current), {passive: true, capture: true});
  addEventListener("resize", () => current && place(current), {passive: true});

  button.addEventListener("click", event => {
    event.preventDefault();
    event.stopPropagation();
    const source = current?.currentSrc || current?.src || "";
    ext.runtime.sendMessage({type: "open-chooser", page: location.href, src: source.startsWith("http") ? source : "", title: document.title});
    hide();
  });

  function applySettings(settings) {
    enabled = settings?.overlay !== false;
    if (!enabled) hide();
  }

  ext.storage.local.get("settings").then(stored => applySettings(stored.settings), () => {});
  ext.storage.onChanged.addListener((changes, area) => {
    if (area === "local" && changes.settings) applySettings(changes.settings.newValue);
  });

  function collectLinks(selectionOnly) {
    const selection = getSelection();
    const results = new Map();
    const add = (url, text) => {
      if (!/^https?:/i.test(url || "") || results.has(url)) return;
      results.set(url, {url, text: (text || "").trim().replace(/\s+/g, " ").slice(0, 200)});
    };
    for (const anchor of document.querySelectorAll("a[href]")) {
      if (selectionOnly && selection && !selection.containsNode(anchor, true)) continue;
      add(anchor.href, anchor.textContent || anchor.title);
    }
    if (!selectionOnly) {
      for (const media of document.querySelectorAll("video[src], audio[src], video source[src], audio source[src]")) {
        add(media.src, "Media");
      }
    }
    return [...results.values()].slice(0, 2000);
  }

  ext.runtime.onMessage.addListener((message, _sender, reply) => {
    if (message?.type === "collect-links") {
      if (window.top !== window) return false; // Answer once, from the top frame.
      reply(collectLinks(message.selectionOnly));
    }
    return false;
  });
})();
