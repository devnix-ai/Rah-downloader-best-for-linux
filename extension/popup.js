"use strict";

const id = value => document.getElementById(value);
let tabId;
let watching = false;
let links = [];
let scanRunning = false;

function scanPage() {
  const nodes = [...document.querySelectorAll("video, video source, a[href], link[as=video]")];
  const addresses = [];
  for (const element of nodes) {
    for (const url of [element.currentSrc, element.src, element.href]) {
      if (!url) continue;
      const videoElement = element.matches("video, video source, link[as=video]");
      addresses.push({url, type: element.type || (videoElement ? "video/unknown" : "")});
    }
  }
  for (const resource of performance.getEntriesByType("resource").slice(-500)) {
    addresses.push({url: resource.name, type: ""});
  }
  return addresses;
}

function status(message) {
  id("status").textContent = message;
}

async function copy(value) {
  try {
    await navigator.clipboard.writeText(value);
    status("Copied. Paste direct video links into Rah’s Add links window.");
  } catch {
    status("Could not write to the clipboard.");
  }
}

function render() {
  id("results").replaceChildren();
  id("copy").disabled = !links.length;
  id("watch").textContent = watching ? "Stop watching" : "Watch requests";
  const list = id("results");
  for (const item of links) {
    const url = new URL(item.url);
    const entry = document.createElement("li");
    const text = document.createElement("div");
    const type = document.createElement("strong");
    const address = document.createElement("small");
    type.textContent = item.kind;
    address.textContent = url.host + url.pathname;
    address.title = address.textContent;
    text.append(type, address);
    const button = document.createElement("button");
    button.textContent = "Copy";
    button.setAttribute("aria-label", `Copy ${item.kind} link: ${address.textContent}`);
    button.addEventListener("click", () => copy(item.url));
    entry.append(text, button);
    list.append(entry);
  }
  status(links.length
    ? `${links.length} link${links.length === 1 ? "" : "s"} found.`
    : watching ? "Waiting for a media request. Play the video and reopen this popup." : "No video links found. Play the video, then rescan or watch requests.");
}

async function scan() {
  if (scanRunning || !Number.isInteger(tabId)) return;
  scanRunning = true;
  try {
    const monitored = await chrome.runtime.sendMessage({action: "list", tabId});
    watching = Boolean(monitored?.watching);
    let response = [];
    try {
      response = await chrome.scripting.executeScript({target: {tabId}, func: scanPage});
    } catch {
      if (!watching) {
        status("Open a regular website and try again.");
        return;
      }
    }
    const page = response.flatMap(frame => frame.result || [])
      .map(item => classifyMedia(item.url, item.type)).filter(Boolean);
    const unique = new Map([...page, ...(monitored?.items || [])].map(item => [item.url, item]));
    links = [...unique.values()].slice(0, 80);
    render();
  } catch {
    status("This tab could not be scanned.");
  } finally {
    scanRunning = false;
  }
}

id("scan").addEventListener("click", scan);
id("copy").addEventListener("click", () => copy(links.map(item => item.url).join("\n")));
id("watch").addEventListener("click", async () => {
  if (!Number.isInteger(tabId)) return;
  try {
    if (!watching && !await chrome.permissions.request({origins: ["http://*/*", "https://*/*"]})) {
      status("Permission was declined. Rescan page is still available.");
      return;
    }
    const result = await chrome.runtime.sendMessage({action: watching ? "stop" : "start", tabId});
    if (result?.error) throw Error(result.error);
    await scan();
  } catch (error) {
    status(error.message);
  }
});

chrome.tabs.query({currentWindow: true, active: true}).then(([tab]) => {
  if (!tab?.id) {
    status("Open a website to find video links.");
    return;
  }
  tabId = tab.id;
  scan();
}).catch(() => status("The active tab could not be opened."));
