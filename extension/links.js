"use strict";
/* "Download all links" window, like IDM's link grabber: filter, tick and send to Rah. */

const $ = id => document.getElementById(id);
const key = new URLSearchParams(location.search).get("key");
const storage = api.storage.session || api.storage.local;
const chosen = new Set();
let links = [];
let page = "";
let typeFilter = "";
let shown = [];

function notice(message, good = false) {
  $("notice").textContent = message;
  $("notice").classList.toggle("good", good);
  $("notice").hidden = !message;
}

function typeOf(link) {
  return extensionOf(nameFromUrl(link.url));
}

function render() {
  const query = $("search").value.trim().toLowerCase();
  const filesOnly = $("files-only").checked;
  shown = links.filter(link => {
    const type = typeOf(link);
    if (filesOnly && !type) return false;
    if (filesOnly && ["html", "htm", "php", "asp", "aspx", "jsp"].includes(type)) return false;
    if (typeFilter && type !== typeFilter) return false;
    return !query || `${link.url} ${link.text}`.toLowerCase().includes(query);
  });
  const body = $("rows");
  body.replaceChildren();
  for (const link of shown.slice(0, 1500)) {
    const row = body.insertRow();
    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = chosen.has(link.url);
    box.setAttribute("aria-label", `Select ${link.url}`);
    box.addEventListener("change", () => {
      if (box.checked) chosen.add(link.url);
      else chosen.delete(link.url);
      update();
    });
    row.insertCell().append(box);
    const cell = row.insertCell();
    const name = document.createElement("span");
    name.textContent = nameFromUrl(link.url) || link.url;
    const detail = document.createElement("small");
    detail.textContent = link.text ? `${link.text} — ${link.url}` : link.url;
    detail.title = link.url;
    cell.append(name, detail);
    row.insertCell().textContent = typeOf(link).toUpperCase() || "—";
  }
  update();
}

function update() {
  const visibleChosen = shown.filter(link => chosen.has(link.url)).length;
  $("all").checked = shown.length > 0 && visibleChosen === shown.length;
  $("all").indeterminate = visibleChosen > 0 && visibleChosen < shown.length;
  $("count").textContent = `${shown.length} shown · ${chosen.size} selected`;
  $("download").disabled = chosen.size === 0;
}

function chips() {
  const counts = new Map();
  for (const link of links) {
    const type = typeOf(link);
    if (type && !["html", "htm", "php", "asp", "aspx", "jsp"].includes(type)) counts.set(type, (counts.get(type) || 0) + 1);
  }
  const box = $("chips");
  const make = (label, value) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = label;
    button.setAttribute("aria-pressed", String(typeFilter === value));
    button.addEventListener("click", () => {
      typeFilter = value;
      box.querySelectorAll("button").forEach(node => node.setAttribute("aria-pressed", String(node === button)));
      render();
    });
    box.append(button);
  };
  make("All types", "");
  [...counts].sort((a, b) => b[1] - a[1]).slice(0, 14).forEach(([type, count]) => make(`${type.toUpperCase()} (${count})`, type));
}

$("search").addEventListener("input", render);
$("files-only").addEventListener("change", render);
$("all").addEventListener("change", event => {
  for (const link of shown) {
    if (event.target.checked) chosen.add(link.url);
    else chosen.delete(link.url);
  }
  render();
});
$("close").addEventListener("click", () => window.close());
$("download").addEventListener("click", async () => {
  $("download").disabled = true;
  notice("");
  const selected = links.filter(link => chosen.has(link.url));
  try {
    for (let start = 0; start < selected.length; start += 50) {
      const batch = await Promise.all(selected.slice(start, start + 50)
        .map(link => describeDownload(link.url, page, nameFromUrl(link.url))));
      await sendLinks(batch, {show: start === 0});
    }
    notice(`Sent ${selected.length} link${selected.length === 1 ? "" : "s"} to Rah.`, true);
    setTimeout(() => window.close(), 1400);
  } catch (error) {
    notice(error.message);
    $("download").disabled = false;
  }
});

storage.get(key).then(stored => {
  const data = stored[key] || {links: []};
  storage.remove(key);
  page = data.page || "";
  $("page").textContent = data.title || page || "Rah Download Manager";
  links = [...new Map((data.links || []).filter(link => isWebUrl(link.url)).map(link => [link.url, link])).values()];
  chips();
  render();
  if (!links.length) notice("No links were found on this page.");
});
