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
let state = {jobs: [], settings: {}, destination: ""};
let visible = [];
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
  return {row, checkbox, name, detail, status, bar, amount, speed};
}

function renderRow(node, job) {
  node.checkbox.checked = selected.has(job.id);
  node.checkbox.setAttribute("aria-label", `Select ${job.name}`);
  node.name.textContent = job.name;
  node.name.title = job.path || job.name;
  const future = job.status === "queued" && job.scheduled > Date.now() / 1000;
  node.detail.textContent = job.error || (future
    ? `Starts ${new Date(job.scheduled * 1000).toLocaleString()}`
    : `${job.category} · ${job.host}`);
  node.detail.title = node.detail.textContent;
  node.status.textContent = future ? "Scheduled" : states[job.status];
  node.status.dataset.state = job.status;
  node.bar.max = job.total || 1;
  node.bar.setAttribute("aria-label", `Progress for ${job.name}`);
  if (job.status === "downloading" && !job.total) node.bar.removeAttribute("value");
  else node.bar.value = job.status === "complete" ? node.bar.max : job.done;
  node.amount.textContent = job.total ? `${humanSize(job.done)} / ${humanSize(job.total)}` : humanSize(job.done);
  node.speed.textContent = job.speed ? `${humanSize(job.speed)}/s` : "—";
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
  const ids = new Set(visible.map(job => job.id));
  for (const [id, node] of rowNodes) {
    if (!ids.has(id)) {
      node.row.remove();
      rowNodes.delete(id);
      selected.delete(id);
    }
  }
  for (const job of visible) {
    if (!rowNodes.has(job.id)) {
      const node = newRow(job);
      rowNodes.set(job.id, node);
      byId("rows").append(node.row);
    }
    renderRow(rowNodes.get(job.id), job);
  }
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
  updateControls();
}

async function reload() {
  if (pollBusy) return;
  pollBusy = true;
  try {
    state = await request("/api/state");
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
  show("", dialog.querySelector(".notice"));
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
    show(error.message, form.querySelector(".notice"));
  } finally {
    submitButton.disabled = false;
  }
}

byId("add-button").addEventListener("click", () => openDialog("add-dialog"));
byId("settings-button").addEventListener("click", () => {
  for (const key of ["parallel", "connections", "rate"]) byId(key).value = state.settings[key] ?? "";
  openDialog("settings-dialog");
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
  rate: byId("rate").valueAsNumber,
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
