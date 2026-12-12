"use strict";

const byId = id => document.getElementById(id);
const token = document.querySelector('meta[name="rah-token"]').content;
const selected = new Set();
const rowNodes = new Map();
const states = {
  queued: "Queued", paused: "Paused", pausing: "Pausing", downloading: "Downloading",
  complete: "Completed", failed: "Failed",
};
let activeFilter = "all";
let state = {jobs: [], settings: {}, destination: "", tools: {}};
let probed = null;
let visible = [];
const DESCENDING_FIRST = new Set(["created", "tried", "finished", "speed", "progress"]);
const MIN_WIDTH = {name: 140, status: 80, progress: 110, speed: 64, created: 76, tried: 76, finished: 76};
let sort = {key: "created", descending: true};  // Newest added first.
let viewLoaded = false;  // The saved sort order and column widths come with the first state.

function saveView(view) {
  request("/api/view", view).catch(error => show(error.message));
}

function columnHeaders() {
  return [...document.querySelectorAll("th[data-sort]")];
}

/* Fixed pixel widths for every column; the File column takes any space left over. */
function applyWidths(widths) {
  const table = byId("rows").closest("table");
  if (!widths) {
    columnHeaders().forEach(header => (header.style.width = ""));
    table.style.width = table.style.minWidth = "";
    return;
  }
  const values = columnHeaders().map(header => {
    const key = header.dataset.sort;
    return [header, Math.max(MIN_WIDTH[key] || 60, Math.round(widths[key] || header.offsetWidth))];
  });
  const fixed = document.querySelector("th.select").offsetWidth;
  let total = fixed + values.reduce((sum, [, width]) => sum + width, 0);
  const room = table.parentElement.clientWidth - total;
  if (room > 0) {
    values.find(([header]) => header.dataset.sort === "name")[1] += room;
    total += room;
  }
  for (const [header, width] of values) header.style.width = `${width}px`;
  table.style.minWidth = "0";
  table.style.width = `${total}px`;
}

function currentWidths() {
  return Object.fromEntries(columnHeaders().map(header => [header.dataset.sort, Math.round(header.offsetWidth)]));
}

function startResize(header, handle) {
  let startX = 0, startWidth = 0, widths = null, moved = false;
  const move = event => {
    if (!moved && Math.abs(event.clientX - startX) < 3) return;
    moved = true;
    widths[header.dataset.sort] = startWidth + event.clientX - startX;
    applyWidths(widths);
  };
  handle.addEventListener("pointerdown", event => {
    event.preventDefault();
    widths = currentWidths();
    moved = false;
    startX = event.clientX;
    startWidth = header.offsetWidth;
    handle.setPointerCapture(event.pointerId);
    handle.addEventListener("pointermove", move);
    document.body.classList.add("resizing");
  });
  const finish = () => {
    if (!widths) return;
    handle.removeEventListener("pointermove", move);
    document.body.classList.remove("resizing");
    widths = null;
    if (moved) saveView({columns: currentWidths()});
  };
  handle.addEventListener("pointerup", finish);
  handle.addEventListener("pointercancel", finish);
  handle.addEventListener("keydown", event => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    const sizes = currentWidths();
    sizes[header.dataset.sort] += event.key === "ArrowRight" ? 16 : -16;
    applyWidths(sizes);
    saveView({columns: currentWidths()});
  });
  handle.addEventListener("dblclick", () => {
    applyWidths(null);  // Back to the standard layout.
    saveView({columns: {}});
  });
}
let pollBusy = false;
let refreshingId;

async function request(path, data) {
  const options = data === undefined ? {} : {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-Rah-Token": token},
    body: JSON.stringify(data),
  };
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) throw Error(result.error);
  return result;
}

function humanSize(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  const exponent = Math.min(4, Math.floor(Math.log(bytes) / Math.log(1024)));
  return `${(bytes / 1024 ** exponent).toFixed(1)} ${["B", "KiB", "MiB", "GiB", "TiB"][exponent]}`;
}

function show(message, area = byId("notice")) {
  area.textContent = message;
  area.hidden = !message;
}

function newRow(job) {
  const row = document.createElement("tr");
  const checkbox = document.createElement("input");
  checkbox.type = "checkbox";
  checkbox.addEventListener("change", () => {
    if (checkbox.checked) selected.add(job.id);
    else selected.delete(job.id);
    updateControls();
  });
  row.insertCell().append(checkbox);
  const file = row.insertCell();
  const name = document.createElement("strong");
  name.className = "filename";
  const detail = document.createElement("small");
  file.append(name, detail);
  const status = row.insertCell();
  status.className = "status";
  const progressCell = row.insertCell();
  const bar = document.createElement("progress");
  const amount = document.createElement("small");
  progressCell.append(bar, amount);
  const speed = row.insertCell();
  speed.className = "speed";
  const dates = ["created", "tried", "finished"].map(() => {
    const cell = row.insertCell();
    cell.className = "when";
    return cell;
  });
  return {row, checkbox, name, detail, status, bar, amount, speed, dates};
}

const dayFormat = new Intl.DateTimeFormat(undefined, {day: "numeric", month: "short"});
const yearFormat = new Intl.DateTimeFormat(undefined, {day: "numeric", month: "short", year: "numeric"});
const timeFormat = new Intl.DateTimeFormat(undefined, {hour: "2-digit", minute: "2-digit"});
const fullFormat = new Intl.DateTimeFormat(undefined, {dateStyle: "full", timeStyle: "short"});

function shortDate(seconds) {
  if (!seconds) return "—";
  const date = new Date(seconds * 1000);
  const now = new Date();
  if (date.toDateString() === now.toDateString()) return `Today ${timeFormat.format(date)}`;
  if (date.getFullYear() === now.getFullYear()) return `${dayFormat.format(date)}, ${timeFormat.format(date)}`;
  return yearFormat.format(date);
}

const statusOrder = ["downloading", "pausing", "queued", "paused", "failed", "complete"];

function sortValue(job, key) {
  if (key === "name") return job.name.toLocaleLowerCase();
  if (key === "status") return statusOrder.indexOf(job.status);
  if (key === "progress") return job.status === "complete" ? 1 : job.total ? job.done / job.total : 0;
  if (key === "speed") return job.speed || 0;
  return job[key] || 0;
}

function compareJobs(a, b) {
  const first = sortValue(a, sort.key), second = sortValue(b, sort.key);
  const dated = ["created", "tried", "finished"].includes(sort.key);
  if (dated && !first !== !second) return first ? -1 : 1;  // Never-tried and unfinished go last.
  let order = typeof first === "string" ? first.localeCompare(second, undefined, {numeric: true}) : first - second;
  if (sort.descending) order = -order;
  return order || (b.created || 0) - (a.created || 0);
}

function renderSortHeaders() {
  for (const header of document.querySelectorAll("th[data-sort]")) {
    if (header.dataset.sort === sort.key) header.setAttribute("aria-sort", sort.descending ? "descending" : "ascending");
    else header.removeAttribute("aria-sort");
  }
}

function renderRow(node, job) {
  node.checkbox.checked = selected.has(job.id);
  node.checkbox.setAttribute("aria-label", `Select ${job.name}`);
  node.name.textContent = job.name;
  node.name.title = job.path || job.name;
  const future = job.status === "queued" && job.scheduled > Date.now() / 1000;
  const kind = job.kind === "media" && job.quality ? `${job.category} ${job.quality}` : job.category;
  node.detail.textContent = job.error || (future
    ? `Starts ${new Date(job.scheduled * 1000).toLocaleString()}`
    : `${kind} · ${job.host}`);
  node.detail.title = node.detail.textContent;
  node.status.textContent = future ? "Scheduled" : (job.note && job.status === "downloading" ? `${job.note}…` : states[job.status]);
  node.status.dataset.state = job.status;
  node.bar.max = job.total || 1;
  node.bar.setAttribute("aria-label", `Progress for ${job.name}`);
  if (job.status === "downloading" && !job.total) node.bar.removeAttribute("value");
  else node.bar.value = job.status === "complete" ? node.bar.max : job.done;
  node.amount.textContent = job.total ? `${humanSize(job.done)} / ${humanSize(job.total)}` : humanSize(job.done);
  node.speed.textContent = job.speed ? `${humanSize(job.speed)}/s` : "—";
  ["created", "tried", "finished"].forEach((key, index) => {
    const cell = node.dates[index];
    const text = shortDate(job[key]);
    if (cell.textContent !== text) cell.textContent = text;
    cell.title = job[key] ? fullFormat.format(new Date(job[key] * 1000)) : "";
  });
}

function updateControls() {
  const jobs = visible.filter(job => selected.has(job.id));
  const selectAll = byId("select-all");
  selectAll.checked = jobs.length > 0 && jobs.length === visible.length;
  selectAll.indeterminate = jobs.length > 0 && !selectAll.checked;
  selectAll.disabled = !visible.length;
  byId("start").disabled = !jobs.some(job => ["paused", "failed", "queued"].includes(job.status));
  byId("pause").disabled = !jobs.some(job => ["downloading", "queued"].includes(job.status));
  byId("remove").disabled = !jobs.length || jobs.some(job => ["downloading", "pausing"].includes(job.status));
  byId("refresh").disabled = jobs.length !== 1 || !["paused", "failed"].includes(jobs[0].status);
}

function render() {
  const search = byId("search").value.trim().toLowerCase();
  const category = byId("category").value;
  const counts = {all: state.jobs.length};
  for (const job of state.jobs) counts[job.status] = (counts[job.status] || 0) + 1;
  visible = state.jobs.filter(job => (
    (activeFilter === "all" || job.status === activeFilter) &&
    (!category || category === job.category) &&
    (!search || `${job.name} ${job.host}`.toLowerCase().includes(search))
  ));
  visible.sort(compareJobs);
  const ids = new Set(visible.map(job => job.id));
  for (const [id, node] of rowNodes) {
    if (!ids.has(id)) {
      node.row.remove();
      rowNodes.delete(id);
      selected.delete(id);
    }
  }
  const body = byId("rows");
  visible.forEach((job, index) => {
    if (!rowNodes.has(job.id)) rowNodes.set(job.id, newRow(job));
    const node = rowNodes.get(job.id);
    if (body.children[index] !== node.row) body.insertBefore(node.row, body.children[index] || null);
    renderRow(node, job);
  });
  renderSortHeaders();
  for (const button of byId("status-filters").querySelectorAll("button")) {
    const filter = button.dataset.filter;
    button.setAttribute("aria-pressed", String(filter === activeFilter));
    byId(`filter-${filter}`).textContent = counts[filter] || 0;
  }
  byId("empty").hidden = visible.length > 0;
  byId("empty-title").textContent = state.jobs.length ? "No matching downloads" : "No downloads yet";
  byId("empty-text").textContent = state.jobs.length ? "Change your search or filters." : "Add a link or paste a list of links to start.";
  const speed = state.jobs.reduce((sum, job) => sum + job.speed, 0);
  byId("summary").textContent = `${counts.downloading || 0} active · ${counts.queued || 0} queued · ${humanSize(speed)}/s`;
  byId("destination").textContent = `Saving to ${state.destination}`;
  renderTools();
  updateControls();
}

function renderTools() {
  const tools = state.tools || {};
  const ytdlp = byId("tool-ytdlp");
  ytdlp.textContent = tools.installing ? "Installing…" : tools.ytdlp ? `Version ${tools.ytdlp}` : "Not installed";
  ytdlp.dataset.ok = String(Boolean(tools.ytdlp));
  byId("install-ytdlp").textContent = tools.ytdlp && tools.deno ? "Update" : "Install";
  byId("install-ytdlp").disabled = Boolean(tools.installing);
  const deno = byId("tool-deno");
  deno.textContent = tools.installing ? "Installing…" : tools.deno ? `Version ${tools.deno}` : "Not installed — needed for YouTube";
  deno.dataset.ok = String(Boolean(tools.deno));
  const ffmpeg = byId("tool-ffmpeg");
  ffmpeg.textContent = tools.ffmpeg ? "Installed" : "Missing — run: sudo apt install ffmpeg";
  ffmpeg.dataset.ok = String(Boolean(tools.ffmpeg));
  show(tools.error || "", byId("tool-error"));
}

function durationText(seconds) {
  if (!seconds) return "";
  const parts = [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60];
  return (parts[0] ? parts : parts.slice(1)).map((value, index) => index ? String(value).padStart(2, "0") : value).join(":");
}

function resetVideo(url = "") {
  probed = null;
  byId("video-form").reset();
  byId("video-url").value = url;
  byId("video-result").hidden = true;
  byId("video-submit").disabled = true;
  byId("video-options").querySelectorAll(".option").forEach(node => node.remove());
}

async function findQualities() {
  const dialog = byId("video-dialog");
  const notice = dialog.querySelector(".notice");
  const url = byId("video-url").value.trim();
  if (!byId("video-url").reportValidity()) return;
  byId("video-find").disabled = true;
  byId("video-submit").disabled = true;
  byId("video-result").hidden = true;
  show("Reading the page and its qualities…", notice);
  try {
    const {media} = await request("/api/media/probe", {url});
    probed = media;
    show("", notice);
    byId("video-title").textContent = media.title;
    byId("video-meta").textContent = [media.site, durationText(media.duration)].filter(Boolean).join(" · ");
    byId("video-thumb").hidden = !media.thumbnail;
    if (media.thumbnail) byId("video-thumb").src = media.thumbnail;
    const box = byId("video-options");
    box.querySelectorAll(".option").forEach(node => node.remove());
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
    byId("video-result").hidden = false;
    byId("video-submit").disabled = false;
  } catch (error) {
    show(error.message, notice);
  } finally {
    byId("video-find").disabled = false;
  }
}

window.rahOffer = url => {
  const dialog = byId("add-dialog");
  const field = byId("urls");
  if (dialog.open) {
    if (!field.value.split("\n").map(line => line.trim()).includes(url)) {
      field.value = `${field.value.trim()}\n${url}`.trim();
    }
  } else {
    byId("add-form").reset();
    field.value = url;
    openDialog("add-dialog");
  }
  show("Rah found a download link on your clipboard.", byId("add-hint"));
};

async function reload() {
  if (pollBusy) return;
  pollBusy = true;
  try {
    state = await request("/api/state");
    if (!viewLoaded) {
      viewLoaded = true;
      const view = state.settings.view || {};
      if (view.sort) sort = view.sort;
      if (view.columns) applyWidths(view.columns);
    }
    if (byId("notice").dataset.offline === "true") {
      delete byId("notice").dataset.offline;
      show("");
    }
    render();
  } catch {
    byId("notice").dataset.offline = "true";
    show("Rah is disconnected. Restart the local app to reconnect.");
  } finally {
    pollBusy = false;
  }
}

function openDialog(id) {
  const dialog = byId(id);
  dialog.querySelectorAll(".notice").forEach(notice => show("", notice));
  dialog.showModal();
}

async function submit(event, path, payload, afterSuccess = () => {}) {
  event.preventDefault();
  const form = event.target;
  const submitButton = form.querySelector('button:not([type="button"])');
  submitButton.disabled = true;
  try {
    await request(path, payload);
    form.closest("dialog").close();
    afterSuccess();
    await reload();
  } catch (error) {
    show(error.message, form.querySelector(":scope > .notice"));
  } finally {
    submitButton.disabled = false;
  }
}

byId("add-button").addEventListener("click", () => {
  show("", byId("add-hint"));
  openDialog("add-dialog");
});
byId("video-button").addEventListener("click", () => {
  resetVideo();
  openDialog("video-dialog");
});
byId("video-find").addEventListener("click", findQualities);
byId("video-url").addEventListener("keydown", event => {
  if (event.key === "Enter" && !probed) {
    event.preventDefault();
    findQualities();
  }
});
byId("video-url").addEventListener("input", () => {
  probed = null;
  byId("video-submit").disabled = true;
});
byId("video-form").addEventListener("submit", event => {
  if (!probed) {
    event.preventDefault();
    findQualities();
    return;
  }
  const choice = byId("video-form").querySelector("input[name=quality]:checked");
  const option = probed.options[Number(choice?.value || 0)];
  submit(event, "/api/media/add", {
    url: probed.url, title: probed.title, format: option.format, audio: option.audio || "",
    label: `${option.label} ${option.detail}`.replace("Audio only ", ""),
  }, () => resetVideo());
});
byId("install-ytdlp").addEventListener("click", async () => {
  try {
    await request("/api/tools", {action: "install-ytdlp"});
    await reload();
  } catch (error) {
    show(error.message, byId("tool-error"));
  }
});
for (const header of document.querySelectorAll("th[data-sort]")) {
  header.querySelector("button").addEventListener("click", () => {
    const key = header.dataset.sort;
    sort = key === sort.key ? {key, descending: !sort.descending} : {key, descending: DESCENDING_FIRST.has(key)};
    saveView({sort});
    render();
  });
  const handle = document.createElement("span");
  handle.className = "resizer";
  handle.tabIndex = 0;
  handle.setAttribute("role", "separator");
  handle.setAttribute("aria-orientation", "vertical");
  handle.setAttribute("aria-label", `Resize the ${header.textContent.trim()} column (arrow keys; double-click to reset)`);
  handle.title = "Drag to resize · double-click to reset";
  header.append(handle);
  startResize(header, handle);
}
byId("choose-folder").addEventListener("click", async () => {
  try {
    const {folder} = await request("/api/choose-folder", {});
    if (folder) byId("destination-input").value = folder;
  } catch (error) {
    show(error.message, byId("settings-form").querySelector(":scope > .notice"));
  }
});
byId("settings-button").addEventListener("click", () => {
  byId("destination-input").value = state.destination;
  for (const key of ["parallel", "connections", "rate"]) byId(key).value = state.settings[key] ?? "";
  byId("clipboard").checked = state.settings.clipboard !== false;
  byId("on-close").value = state.settings.on_close || "minimize";
  byId("autostart").checked = Boolean(state.autostart);
  openDialog("settings-dialog");
  renderTools();
});
byId("refresh").addEventListener("click", () => {
  refreshingId = visible.find(job => selected.has(job.id)).id;
  byId("replacement").value = "";
  openDialog("refresh-dialog");
});
document.querySelectorAll("[data-close]").forEach(button => button.addEventListener("click", () => button.closest("dialog").close()));
byId("add-form").addEventListener("submit", event => submit(event, "/api/add", {
  urls: byId("urls").value,
  scheduled: byId("scheduled").value ? new Date(byId("scheduled").value).getTime() / 1000 : 0,
  checksum: byId("checksum").value.trim(),
  paused: byId("paused").checked,
}, () => event.target.reset()));
byId("settings-form").addEventListener("submit", event => submit(event, "/api/settings", {
  parallel: byId("parallel").valueAsNumber, connections: byId("connections").valueAsNumber,
  rate: byId("rate").valueAsNumber, clipboard: byId("clipboard").checked,
  on_close: byId("on-close").value, autostart: byId("autostart").checked,
  destination: byId("destination-input").value.trim(),
}));
byId("refresh-form").addEventListener("submit", event => submit(event, "/api/action", {
  action: "refresh", ids: [refreshingId], url: byId("replacement").value.trim(),
}));
byId("status-filters").addEventListener("click", event => {
  const button = event.target.closest("button");
  if (button) {
    activeFilter = button.dataset.filter;
    render();
  }
});
byId("category").addEventListener("change", render);
byId("search").addEventListener("input", render);
byId("select-all").addEventListener("change", event => {
  for (const job of visible) {
    if (event.target.checked) selected.add(job.id);
    else selected.delete(job.id);
  }
  render();
});
for (const action of ["start", "pause", "remove"]) {
  byId(action).addEventListener("click", async () => {
    if (action === "remove" && !window.confirm("Remove selected entries from Rah? Finished files stay on disk.")) return;
    try {
      await request("/api/action", {action, ids: visible.filter(job => selected.has(job.id)).map(job => job.id)});
      show("");
      await reload();
    } catch (error) {
      show(error.message);
    }
  });
}
reload();
setInterval(reload, 1000);
