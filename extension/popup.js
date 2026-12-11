"use strict";

const $ = id => document.getElementById(id);
let tab = null;

function notice(message, good = false) {
  $("notice").textContent = message;
  $("notice").classList.toggle("good", good);
  $("notice").hidden = !message;
}

async function checkRah() {
  try {
    const status = await rah("status");
    $("dot").dataset.on = "true";
    $("state").textContent = status.running ? `Rah ${status.version} is running` : "Rah starts when you send it a download";
    if (status.running && status.tools && !status.tools.ytdlp) {
      $("state").textContent += " · for videos, open Rah’s Settings and choose Install";
    }
  } catch (error) {
    $("dot").dataset.on = "false";
    $("state").textContent = error.message;
  }
}

async function showFound() {
  if (!tab?.id) return;
  const {items = []} = await api.runtime.sendMessage({type: "media-list", tabId: tab.id}) || {};
  $("found").hidden = $("found-title").hidden = !items.length;
  $("found").replaceChildren(...items.slice().reverse().map(item => {
    const row = document.createElement("li");
    const text = document.createElement("div");
    const kind = document.createElement("strong");
    const address = document.createElement("small");
    kind.textContent = item.kind === "Video" ? "Video file" : `${item.kind} stream`;
    const url = new URL(item.url);
    address.textContent = url.host + url.pathname;
    address.title = item.url;
    text.append(kind, address);
    const button = document.createElement("button");
    button.textContent = "Download";
    button.addEventListener("click", async () => {
      if (item.kind === "Video") {
        try {
          await sendLinks([await describeDownload(item.url, tab.url, nameFromUrl(item.url))], {show: true});
          notice("Sent to Rah.", true);
        } catch (error) {
          notice(error.message);
        }
      } else {
        await api.runtime.sendMessage({type: "open-chooser", page: tab.url, src: item.url, title: tab.title});
        window.close();
      }
    });
    row.append(text, button);
    return row;
  }));
}

$("capture").addEventListener("change", event => saveSettings({capture: event.target.checked}));
$("video").addEventListener("click", async () => {
  if (!tab || !isWebUrl(tab.url)) {
    notice("Open a web page with a video first.");
    return;
  }
  await api.runtime.sendMessage({type: "open-chooser", page: tab.url, src: "", title: tab.title});
  window.close();
});
$("all").addEventListener("click", async () => {
  const reply = await api.runtime.sendMessage({type: "collect-links"});
  if (reply?.error) notice(reply.error);
  else window.close();
});
$("skip").addEventListener("click", async () => {
  await api.runtime.sendMessage({type: "skip-next"});
  notice("For the next minute, downloads stay in the browser.", true);
});
$("open").addEventListener("click", async () => {
  try {
    await rah("show");
    window.close();
  } catch (error) {
    notice(error.message);
  }
});
$("options").addEventListener("click", () => api.runtime.openOptionsPage());

(async () => {
  $("capture").checked = (await getSettings()).capture;
  [tab] = await api.tabs.query({active: true, currentWindow: true});
  showFound().catch(() => {});
  checkRah();
})();
