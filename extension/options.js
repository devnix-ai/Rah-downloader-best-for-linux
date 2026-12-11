"use strict";

const $ = id => document.getElementById(id);

function fill(settings) {
  $("capture").checked = settings.capture;
  $("overlay").checked = settings.overlay;
  $("types").value = settings.types;
  $("minSize").value = settings.minSize;
  $("exclude").value = String(settings.exclude || "").split(/[\s,;]+/).filter(Boolean).join("\n");
}

function saved() {
  $("notice").textContent = "Saved.";
  $("notice").classList.add("good");
  $("notice").hidden = false;
  setTimeout(() => ($("notice").hidden = true), 1800);
}

$("form").addEventListener("submit", async event => {
  event.preventDefault();
  await saveSettings({
    capture: $("capture").checked,
    overlay: $("overlay").checked,
    types: $("types").value.toLowerCase().split(/[\s,;.]+/).filter(Boolean).join(" "),
    minSize: Math.max(0, Math.floor($("minSize").valueAsNumber || 0)),
    exclude: $("exclude").value.split(/[\s,;]+/).filter(Boolean).join(" "),
  });
  saved();
});

$("reset").addEventListener("click", async () => {
  await api.storage.local.set({settings: {...DEFAULT_SETTINGS}});
  fill(DEFAULT_SETTINGS);
  saved();
});

getSettings().then(fill);
