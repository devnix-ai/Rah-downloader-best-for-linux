"use strict";
/* Quality chooser, opened from the video button, the context menu or the popup. */

const $ = id => document.getElementById(id);
const params = new URLSearchParams(location.search);
const page = params.get("page") || "";
const source = params.get("src") || "";
let media = null;

function notice(message, good = false) {
  $("notice").textContent = message;
  $("notice").classList.toggle("good", good);
  $("notice").hidden = !message;
}

function status(message, busy = false) {
  $("status").replaceChildren();
  if (busy) {
    const spinner = document.createElement("span");
    spinner.className = "spinner";
    $("status").append(spinner);
  }
  $("status").append(message);
  $("status").hidden = !message;
}

function duration(seconds) {
  if (!seconds) return "";
  const h = Math.floor(seconds / 3600), m = Math.floor(seconds / 60) % 60, s = seconds % 60;
  return (h ? [h, String(m).padStart(2, "0")] : [m]).concat(String(s).padStart(2, "0")).join(":");
}

function render() {
  $("title").textContent = media.title;
  $("meta").textContent = [media.site, duration(media.duration)].filter(Boolean).join(" · ");
  if (media.thumbnail) {
    $("thumb").src = media.thumbnail;
    $("thumb").hidden = false;
  }
  const box = $("options");
  box.replaceChildren();
  media.options.forEach((option, index) => {
    const label = document.createElement("label");
    label.className = "option";
    const radio = document.createElement("input");
    radio.type = "radio";
    radio.name = "quality";
    radio.value = String(index);
    radio.checked = index === 0;
    const text = document.createElement("span");
    text.textContent = `${option.label} · ${option.detail}`;
    const size = document.createElement("small");
    size.textContent = option.size ? `≈ ${humanSize(option.size)}` : "";
    label.append(radio, text, size);
    box.append(label);
  });
  box.hidden = false;
  $("download").disabled = false;
}

async function load() {
  $("title").textContent = params.get("title") || "Video";
  const candidates = [page];
  const streamed = source && classifyMedia(source);
  if (streamed && streamed.kind !== "Video") candidates.unshift(source);
  let lastError;
  for (const address of candidates.filter(isWebUrl)) {
    try {
      media = await probeMedia(address, page);
      status("Choose a quality:");
      render();
      return;
    } catch (error) {
      lastError = error;
    }
  }
  status("");
  notice(lastError ? lastError.message : "This page has no address Rah can read.");
  if (isWebUrl(source)) $("direct").hidden = false;
}

$("download").addEventListener("click", async () => {
  const choice = document.querySelector("input[name=quality]:checked");
  if (!media || !choice) return;
  $("download").disabled = true;
  notice("");
  try {
    await sendMedia(media, media.options[Number(choice.value)], page);
    notice("Rah is downloading it. You can close this window.", true);
    setTimeout(() => window.close(), 1400);
  } catch (error) {
    notice(error.message);
    $("download").disabled = false;
  }
});

$("direct").addEventListener("click", async () => {
  $("direct").disabled = true;
  try {
    await sendLinks([await describeDownload(source, page, nameFromUrl(source))]);
    notice("Rah is downloading the file. You can close this window.", true);
    setTimeout(() => window.close(), 1400);
  } catch (error) {
    notice(error.message);
    $("direct").disabled = false;
  }
});

$("close").addEventListener("click", () => window.close());
load();
