"use strict";
/* Rah background: takes over browser downloads, adds context menus and finds media on pages. */

if (typeof importScripts === "function") importScripts("common.js", "media.js");

const menus = api.contextMenus || api.menus;
const found = new Map();       // tabId -> [{url, kind}] media seen in network requests
const passThrough = new Set(); // downloads Rah gave back to the browser
const posted = new Map();      // URL -> time of a form submission (POST) that may turn into a download
const scratch = api.storage.session || api.storage.local;

async function skipping() {
  const {skipUntil = 0} = await scratch.get("skipUntil");
  return Date.now() < skipUntil;
}

/* ---- Taking over downloads, like IDM's browser integration ---------------------------------- */

async function shouldCapture(item, name) {
  const settings = await getSettings();
  const url = item.finalUrl || item.url;
  if (!settings.capture || passThrough.has(item.id) || await skipping()) return false;
  if (item.byExtensionId || item.incognito || !isWebUrl(url)) return false;
  // A download that answers a form submission cannot be fetched again with a plain request.
  if ([item.url, url].some(address => Date.now() - (posted.get(address) || 0) < 120000)) return false;
  if (hostExcluded(url, settings) || (item.referrer && hostExcluded(item.referrer, settings))) return false;
  const total = item.totalBytes > 0 ? item.totalBytes : item.fileSize > 0 ? item.fileSize : 0;
  if (total && settings.minSize > 0 && total < settings.minSize * 1024) return false;
  const types = typeList(settings);
  const extension = extensionOf(name) || extensionOf(nameFromUrl(url));
  if (extension) return types.has(extension);
  return /^(video|audio)\//.test(item.mime || "");
}

async function takeOver(item, name) {
  const url = item.finalUrl || item.url;
  await api.downloads.cancel(item.id).catch(() => {});
  try {
    await sendLinks([await describeDownload(url, item.referrer, name)], {show: true});
    await api.downloads.erase({id: item.id}).catch(() => {});
    flash("✓", "#2b9a72");
  } catch (error) {
    // Rah could not take it: let the browser download the file after all.
    passThrough.add(item.id);
    await api.downloads.erase({id: item.id}).catch(() => {});
    const restarted = await api.downloads.download({url, filename: name || undefined, saveAs: false}).catch(() => null);
    if (restarted !== null) passThrough.add(restarted);
    flash("!", "#c0503f");
    notify("Rah could not take this download", `${error.message} The browser is downloading it instead.`);
  }
}

if (api.downloads.onDeterminingFilename) {
  // Chrome and Chromium: the file name from Content-Disposition is known here.
  api.downloads.onDeterminingFilename.addListener((item, suggest) => {
    const name = fileName(item.filename);
    shouldCapture(item, name).then(capture => {
      if (!capture) {
        suggest();
        return;
      }
      takeOver(item, name).finally(() => suggest());
    }, () => suggest());
    return true;
  });
} else {
  // Firefox: the name is final when the download is created.
  api.downloads.onCreated.addListener(async item => {
    const name = fileName(item.filename);
    if (!await shouldCapture(item, name)) return;
    await api.downloads.pause(item.id).catch(() => {});
    await takeOver(item, name);
  });
}

/* ---- Context menus --------------------------------------------------------------------------- */

async function createMenus() {
  try {
    await menus.removeAll();
  } catch {}
  for (const item of [
    {id: "rah-link", title: "Download with Rah", contexts: ["link"]},
    {id: "rah-media", title: "Download this video with Rah", contexts: ["video", "audio"]},
    {id: "rah-page-video", title: "Download video from this page…", contexts: ["page", "frame"]},
    {id: "rah-all", title: "Download all links with Rah…", contexts: ["page", "selection"]},
  ]) {
    menus.create(item, () => void api.runtime.lastError);
  }
}

if (api.runtime.onInstalled) api.runtime.onInstalled.addListener(createMenus);
if (api.runtime.onStartup) api.runtime.onStartup.addListener(createMenus);
if (!globalThis.ServiceWorkerGlobalScope) createMenus();

menus.onClicked.addListener(async (info, tab) => {
  const page = info.frameUrl || info.pageUrl || tab?.url || "";
  try {
    if (info.menuItemId === "rah-link") {
      if (!isWebUrl(info.linkUrl)) throw Error("Rah downloads HTTP and HTTPS links.");
      await sendLinks([await describeDownload(info.linkUrl, page, nameFromUrl(info.linkUrl))], {show: true});
      flash("✓", "#2b9a72");
    } else if (info.menuItemId === "rah-media" || info.menuItemId === "rah-page-video") {
      const source = isWebUrl(info.srcUrl) ? info.srcUrl : "";
      await openWindow("chooser.html", {page, src: source, title: tab?.title || ""});
    } else if (info.menuItemId === "rah-all") {
      await collectLinks(tab, Boolean(info.selectionText));
    }
  } catch (error) {
    notify("Rah", error.message);
  }
});

async function collectLinks(tab, selectionOnly) {
  if (!tab?.id) return;
  let links = [];
  try {
    links = await api.tabs.sendMessage(tab.id, {type: "collect-links", selectionOnly}, {frameId: 0});
  } catch {
    throw Error("Reload the page, then try again.");
  }
  const key = `links:${Date.now()}`;
  const media = (await mediaFor(tab.id)).map(item => ({url: item.url, text: item.kind}));
  const storage = api.storage.session || api.storage.local;
  await storage.set({[key]: {page: tab.url, title: tab.title, links: [...(links || []), ...media]}});
  await openWindow("links.html", {key}, {width: 760, height: 640});
}

/* ---- Media found in network requests (shown in the popup, like IDM's video panel) ----------- */

const session = api.storage.session;

async function mediaFor(tabId) {
  if (found.has(tabId)) return found.get(tabId);
  if (!session) return [];
  const items = (await session.get(`media:${tabId}`))[`media:${tabId}`] || [];
  found.set(tabId, items);
  return items;
}

async function rememberMedia(tabId, item) {
  const items = await mediaFor(tabId);
  if (items.some(entry => entry.url === item.url)) return;
  const next = [...items.slice(-29), item];
  found.set(tabId, next);
  if (session) await session.set({[`media:${tabId}`]: next}).catch(() => {});
  api.action?.setBadgeText?.({tabId, text: String(next.length)}) ?? api.browserAction?.setBadgeText?.({tabId, text: String(next.length)});
}

async function forgetMedia(tabId) {
  found.delete(tabId);
  if (session) await session.remove(`media:${tabId}`).catch(() => {});
}

function noticeMedia(details) {
  if (details.tabId < 0 || details.statusCode < 200 || details.statusCode >= 300) return;
  const type = details.responseHeaders?.find(header => header.name.toLowerCase() === "content-type")?.value;
  const media = classifyMedia(details.url, type);
  if (media && media.url.length <= 4096) rememberMedia(details.tabId, media).catch(() => {});
}

// Everything a <video> or <audio> element loads, and playlists that players fetch with scripts.
// Matching playlists by address keeps the extension asleep during ordinary page traffic.
api.webRequest.onHeadersReceived.addListener(noticeMedia, {urls: ["http://*/*", "https://*/*"], types: ["media"]}, ["responseHeaders"]);
api.webRequest.onHeadersReceived.addListener(noticeMedia, {
  urls: ["*://*/*.m3u8*", "*://*/*.mpd*"],
  types: ["xmlhttprequest", "other"],
}, ["responseHeaders"]);

api.webRequest.onBeforeRequest.addListener(details => {
  if (details.method !== "POST") return;
  posted.set(details.url, Date.now());
  if (posted.size > 200) posted.delete(posted.keys().next().value);
}, {urls: ["http://*/*", "https://*/*"], types: ["main_frame", "sub_frame"]});

api.tabs.onRemoved.addListener(tabId => forgetMedia(tabId));
api.tabs.onUpdated.addListener((tabId, change) => {
  if (change.status === "loading" && change.url) forgetMedia(tabId);
});

/* ---- Messages from the popup, pages and the video button ------------------------------------- */

api.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== api.runtime.id) return false;
  const work = (async () => {
    if (message?.type === "open-chooser") {
      const page = isWebUrl(message.page) ? message.page : sender.tab?.url;
      await openWindow("chooser.html", {page, src: isWebUrl(message.src) ? message.src : "", title: message.title || sender.tab?.title || ""});
      return {ok: true};
    }
    if (message?.type === "media-list") return {items: await mediaFor(message.tabId)};
    if (message?.type === "collect-links") {
      const [tab] = await api.tabs.query({active: true, currentWindow: true});
      await collectLinks(tab, false);
      return {ok: true};
    }
    if (message?.type === "skip-next") {
      await scratch.set({skipUntil: Date.now() + 60 * 1000});
      return {ok: true};
    }
    return {error: "Unknown request."};
  })();
  work.then(reply, error => reply({error: error.message}));
  return true;
});

/* ---- Small feedback helpers ----------------------------------------------------------------- */

function flash(text, color) {
  const action = api.action || api.browserAction;
  action.setBadgeBackgroundColor({color}).catch?.(() => {});
  action.setBadgeText({text});
  setTimeout(() => action.setBadgeText({text: ""}), 2500);
}

function notify(title, message) {
  if (!api.notifications) return;
  api.notifications.create({type: "basic", iconUrl: api.runtime.getURL("icons/icon-128.png"), title, message}).catch?.(() => {});
}
