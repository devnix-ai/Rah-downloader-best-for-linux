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
let anchorId;   // Where a Shift+click range starts.
let currentId;  // The row that the keyboard is on.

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
  row.dataset.id = job.id;
  row.tabIndex = -1;
  const checkbox = document.createElement("input");
  checkbox.type = "checkbox";
  checkbox.addEventListener("change", () => {
    if (checkbox.checked) selected.add(job.id);
    else selected.delete(job.id);
    anchorId = currentId = job.id;
    render();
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
  const map = document.createElement("div");
  map.className = "segment-map";
  map.setAttribute("aria-hidden", "true");
  map.hidden = true;
  progressCell.append(bar, map, amount);
  const speed = row.insertCell();
  speed.className = "speed";
  const dates = ["created", "tried", "finished"].map(() => {
    const cell = row.insertCell();
    cell.className = "when";
    return cell;
  });
  return {row, checkbox, name, detail, status, bar, map, amount, speed, dates};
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

/* Paint the pieces of a download on one bar, each filling from its own starting point. */
function paintSegments(map, job) {
  const pieces = job.segments || [];
  map.hidden = pieces.length < 2;
  if (map.hidden) return;
  const percent = value => `${(value / job.total * 100).toFixed(3)}%`;
  const stops = pieces.flatMap(([start, end, done, busy]) => {
    const color = busy ? "var(--accent)" : "var(--saved)";
    return [`${color} ${percent(start)} ${percent(start + done)}`, `var(--track) ${percent(start + done)} ${percent(end)}`];
  });
  map.style.background = `linear-gradient(to right, ${stops.join(", ")})`;
}

function connectionText(job) {
  if (job.status !== "downloading" || !job.connections) return "";
  return job.connections === 1 ? "1 connection" : `${job.connections} connections`;
}

/* The list of pieces in Properties, kept up to date while the window is open. */
function renderPieces() {
  const job = byId("properties-dialog").open && state.jobs.find(item => item.id === propertiesId);
  const pieces = job && job.segments || [];
  byId("pieces").hidden = !pieces.length;
  if (!pieces.length) return;
  paintSegments(byId("pieces-map"), job);
  byId("pieces-title").textContent = ["Pieces", connectionText(job)].filter(Boolean).join(" · ");
  const body = byId("pieces-rows");
  while (body.rows.length > pieces.length) body.deleteRow(-1);
  pieces.forEach(([start, end, done, busy], index) => {
    const row = body.rows[index] || body.insertRow();
    while (row.cells.length < 4) row.insertCell();
    const size = end - start;
    [index + 1, `${humanSize(done)} / ${humanSize(size)}`, `${Math.floor(done / size * 100)}%`,
      done >= size ? "Finished" : busy ? "Receiving" : "Waiting"].forEach((text, cell) => { row.cells[cell].textContent = text; });
  });
}

function renderRow(node, job) {
  node.row.tabIndex = job.id === currentId ? 0 : -1;
  node.checkbox.checked = selected.has(job.id);
  node.checkbox.setAttribute("aria-label", `Select ${job.name}`);
  node.name.textContent = job.name;
  node.name.title = job.path || job.name;
  const future = job.status === "queued" && job.scheduled > Date.now() / 1000;
  const kind = job.kind === "media" && job.quality ? `${job.category} ${job.quality}` : job.category;
  node.detail.textContent = job.error || (future
    ? `Starts ${new Date(job.scheduled * 1000).toLocaleString()}`
    : [kind, job.host, connectionText(job)].filter(Boolean).join(" · "));
  node.detail.title = node.detail.textContent;
  node.status.textContent = future ? "Scheduled" : (job.note && job.status === "downloading" ? `${job.note}…` : states[job.status]);
  node.status.dataset.state = job.status;
  node.bar.max = job.total || 1;
  node.bar.setAttribute("aria-label", `Progress for ${job.name}`);
  if (job.status === "downloading" && !job.total) node.bar.removeAttribute("value");
  else node.bar.value = job.status === "complete" ? node.bar.max : job.done;
  paintSegments(node.map, job);
  node.bar.classList.toggle("covered", !node.map.hidden);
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
  if (!visible.some(job => job.id === currentId)) currentId = visible[0]?.id;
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
  renderPieces();
  updateControls();
  updateMenu();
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
byId("refresh").addEventListener("click", replaceLink);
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
for (const action of ["start", "pause", "remove"]) byId(action).addEventListener("click", () => act(action));

/* ---- Selecting rows, and what you can do with them ---- */

const isActive = job => ["downloading", "pausing"].includes(job.status);
const isFinished = job => job.status === "complete";
const every = test => jobs => jobs.length > 0 && jobs.every(test);
const some = test => jobs => jobs.some(test);
const single = test => jobs => jobs.length === 1 && test(jobs[0]);

function selectedJobs() {
  return visible.filter(job => selected.has(job.id));
}

async function attempt(work) {
  try {
    show("");
    await work();
  } catch (error) {
    show(error.message);
  }
}

function act(action) {
  const jobs = selectedJobs();
  const ids = jobs.map(job => job.id);
  const what = ids.length === 1 ? `“${jobs[0].name}”` : `${ids.length} downloads`;
  const question = {
    remove: `Remove ${what} from the list? Finished files stay on disk.`,
    trash: `Move ${ids.length === 1 ? what : `the files of ${what}`} to the Trash and remove ${ids.length === 1 ? "it" : "them"} from the list?`,
    redownload: jobs.some(job => !isFinished(job) && job.done > 0) &&
      `Download ${what} again from the beginning? The part that is already downloaded will be lost.`,
  }[action];
  if (!ids.length || (question && !window.confirm(question))) return undefined;
  return attempt(async () => {
    try {
      await request("/api/action", {action, ids});
    } finally {
      await reload();
    }
  });
}

function openSelected(target) {
  const [job] = selectedJobs();
  if (job) attempt(() => request("/api/open", {id: job.id, target}));
}

function replaceLink() {
  refreshingId = selectedJobs()[0].id;
  byId("replacement").value = "";
  openDialog("refresh-dialog");
}

function copyLinks() {
  attempt(async () => {
    const {links, copied} = await request("/api/links", {ids: selectedJobs().map(job => job.id), copy: true});
    if (!copied) await navigator.clipboard.writeText(links.join("\n"));
  });
}

let propertiesId = "";

function showProperties() {
  const [job] = selectedJobs();
  if (!job) return;
  attempt(async () => {
    const {links} = await request("/api/links", {ids: [job.id]});
    const date = seconds => seconds ? fullFormat.format(new Date(seconds * 1000)) : "—";
    const list = byId("properties");
    list.replaceChildren();
    for (const [label, value] of [
      ["Name", job.name],
      ["Status", job.error ? `${states[job.status]}: ${job.error}` : states[job.status]],
      ["Type", [job.category, job.quality].filter(Boolean).join(" · ")],
      ["Size", job.total ? `${humanSize(job.total)} (${job.total.toLocaleString()} bytes)` : "Unknown"],
      ["Downloaded", isFinished(job) || !job.done ? "" : humanSize(job.done)],
      ["Saved in", job.path || job.folder],
      ["Link", links[0]],
      ["Added", date(job.created)],
      ["Last tried", date(job.tried)],
      ["Finished", date(job.finished)],
      ["SHA-256", job.checksum],
    ]) {
      if (!value) continue;
      const term = document.createElement("dt");
      const detail = document.createElement("dd");
      term.textContent = label;
      detail.textContent = value;
      detail.dir = "auto";
      list.append(term, detail);
    }
    propertiesId = job.id;
    openDialog("properties-dialog");
    renderPieces();
  });
}

function selectOnly(id) {
  selected.clear();
  selected.add(id);
  anchorId = currentId = id;
}

/* Click selects one row, Ctrl+click adds or removes a row, Shift+click selects a range. */
function selectRow(id, {toggle = false, range = false} = {}) {
  const from = visible.findIndex(job => job.id === anchorId);
  if (range && from >= 0) {
    const to = visible.findIndex(job => job.id === id);
    if (!toggle) selected.clear();
    visible.slice(Math.min(from, to), Math.max(from, to) + 1).forEach(job => selected.add(job.id));
    currentId = id;
  } else if (toggle) {
    if (!selected.delete(id)) selected.add(id);
    anchorId = currentId = id;
  } else {
    selectOnly(id);
  }
  render();
}

const rowId = event => event.target.closest("tr[data-id]")?.dataset.id;

function openRow() {
  const [job] = selectedJobs();
  if (job && isFinished(job)) openSelected("file");
  else showProperties();
}

byId("rows").addEventListener("mousedown", event => {
  if (event.shiftKey) event.preventDefault();  // Shift+click selects rows, not text.
});
byId("rows").addEventListener("click", event => {
  const id = rowId(event);
  if (!id || event.target.matches("input")) return;
  selectRow(id, {toggle: event.ctrlKey || event.metaKey || event.target.cellIndex === 0, range: event.shiftKey});
  rowNodes.get(id)?.row.focus({preventScroll: true});
});
byId("rows").addEventListener("dblclick", event => {
  if (!rowId(event) || event.target.matches("input") || event.target.cellIndex === 0) return;
  if (!event.ctrlKey && !event.metaKey && !event.shiftKey) openRow();
});
byId("rows").addEventListener("keydown", event => {
  const id = rowId(event);
  if (!id) return;
  const command = event.ctrlKey || event.metaKey;
  const index = visible.findIndex(job => job.id === id);
  const next = {ArrowDown: index + 1, ArrowUp: index - 1, Home: 0, End: visible.length - 1}[event.key];
  if (next !== undefined) {
    const job = visible[Math.max(0, Math.min(visible.length - 1, next))];
    selectRow(job.id, {range: event.shiftKey});
    rowNodes.get(job.id).row.focus();
  } else if (command && event.key.toLowerCase() === "a") {
    visible.forEach(job => selected.add(job.id));
    render();
  } else if (event.target.matches("input")) {
    return;  // Space and Enter keep their usual meaning on the checkbox.
  } else if (event.key === " ") {
    selectRow(id, {toggle: true});
  } else if (event.key === "Enter") {
    if (!selected.has(id) || selected.size > 1) selectRow(id);
    openRow();
  } else if (event.key === "Delete") {
    if (!selected.has(id)) selectRow(id);
    if (!byId("remove").disabled) act("remove");
  } else if (event.key === "Escape") {
    selected.clear();
    render();
  } else {
    return;
  }
  event.preventDefault();
});

/* ---- Right-click menu ---- */

const menu = byId("row-menu");
const menuItems = [
  {label: "Open file", key: "Enter", run: () => openSelected("file"), when: single(isFinished), main: true},
  {label: "Open file location", run: () => openSelected("folder"), when: single(() => true)},
  null,
  {label: "Start / Resume", run: () => act("start"), when: some(job => ["paused", "failed", "queued"].includes(job.status))},
  {label: "Pause", run: () => act("pause"), when: some(job => ["downloading", "queued"].includes(job.status))},
  {label: "Redownload", run: () => act("redownload"), when: every(job => !isActive(job))},
  null,
  {label: "Copy download link", run: copyLinks, when: jobs => jobs.length > 0},
  {label: "Replace link…", run: replaceLink, when: single(job => ["paused", "failed"].includes(job.status) && job.kind !== "media")},
  null,
  {label: "Remove from list…", key: "Delete", run: () => act("remove"), when: every(job => !isActive(job))},
  {label: "Move file to Trash…", run: () => act("trash"), when: every(isFinished), danger: true},
  null,
  {label: "Properties", run: showProperties, when: single(() => true)},
];
for (const item of menuItems) {
  if (!item) {
    menu.append(document.createElement("hr"));
    continue;
  }
  item.button = document.createElement("button");
  item.button.type = "button";
  item.button.tabIndex = -1;
  item.button.setAttribute("role", "menuitem");
  item.button.classList.toggle("main", Boolean(item.main));
  item.button.classList.toggle("danger", Boolean(item.danger));
  const label = document.createElement("span");
  label.textContent = item.label;
  item.button.append(label);
  if (item.key) {
    const key = document.createElement("kbd");
    key.textContent = item.key;
    item.button.append(key);
  }
  item.button.addEventListener("click", () => {
    closeMenu();
    setTimeout(item.run, 40);  // Let the menu disappear before a question opens.
  });
  menu.append(item.button);
}

/* Downloads keep moving while the menu is open, so its items follow their state. */
function updateMenu() {
  if (menu.hidden) return;
  const jobs = selectedJobs();
  if (!jobs.length) {
    closeMenu();
    return;
  }
  for (const item of menuItems) if (item) item.button.disabled = !item.when(jobs);
  byId("menu-count").hidden = jobs.length < 2;
  byId("menu-count").textContent = `${jobs.length} downloads selected`;
}

function openMenu(x, y) {
  menu.hidden = false;
  updateMenu();
  const box = menu.getBoundingClientRect();
  menu.style.left = `${Math.max(6, Math.min(x, window.innerWidth - box.width - 6))}px`;
  menu.style.top = `${Math.max(6, Math.min(y, window.innerHeight - box.height - 6))}px`;
  menu.focus({preventScroll: true});
}

function closeMenu() {
  if (menu.hidden) return;
  const inside = menu.contains(document.activeElement);
  menu.hidden = true;
  if (inside) rowNodes.get(currentId)?.row.focus({preventScroll: true});
}

byId("rows").addEventListener("contextmenu", event => {
  const id = rowId(event);
  if (!id) return;
  event.preventDefault();
  if (selected.has(id)) currentId = id;  // Right-click inside a selection keeps all of it.
  else selectOnly(id);
  render();
  const box = rowNodes.get(id).row.getBoundingClientRect();
  const fromKeyboard = event.button !== 2;
  openMenu(fromKeyboard ? box.left + 48 : event.clientX, fromKeyboard ? box.bottom : event.clientY);
});
menu.addEventListener("contextmenu", event => event.preventDefault());
menu.addEventListener("keydown", event => {
  const buttons = [...menu.querySelectorAll("button:not(:disabled)")];
  const index = buttons.indexOf(document.activeElement);
  if (event.key === "ArrowDown") buttons[(index + 1) % buttons.length].focus();
  else if (event.key === "ArrowUp") buttons[index <= 0 ? buttons.length - 1 : index - 1].focus();
  else if (event.key === "Home") buttons[0].focus();
  else if (event.key === "End") buttons[buttons.length - 1].focus();
  else if (event.key === "Escape" || event.key === "Tab") closeMenu();
  else return;
  event.preventDefault();
});
document.addEventListener("pointerdown", event => {
  if (!menu.contains(event.target)) closeMenu();
}, true);
document.addEventListener("scroll", event => {
  if (event.target !== menu) closeMenu();
}, true);
window.addEventListener("resize", closeMenu);
window.addEventListener("blur", closeMenu);

reload();
setInterval(reload, 1000);
