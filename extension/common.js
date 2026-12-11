"use strict";
/* Shared helpers for the Rah extension in Chrome, Chromium and Firefox. */

var api = globalThis.browser || globalThis.chrome;
var RAH_HOST = "org.rahdownloadmanager.host";

var DEFAULT_SETTINGS = {
  capture: true,
  overlay: true,
  minSize: 0,
  exclude: "",
  types: "zip rar 7z tar gz bz2 xz tgz iso img dmg deb rpm appimage flatpak snap exe msi apk " +
    "mp4 mkv webm avi mov m4v flv wmv mpg mpeg 3gp ts mp3 m4a flac wav ogg opus aac wma " +
    "pdf epub djvu doc docx xls xlsx ppt pptx odt ods torrent bin",
};

async function getSettings() {
  const stored = await api.storage.local.get("settings");
  return {...DEFAULT_SETTINGS, ...(stored.settings || {})};
}

async function saveSettings(values) {
  const settings = {...await getSettings(), ...values};
  await api.storage.local.set({settings});
  return settings;
}

function isWebUrl(value) {
  try {
    const url = new URL(value);
    return (url.protocol === "http:" || url.protocol === "https:") && !url.username && !url.password;
  } catch {
    return false;
  }
}

function fileName(value) {
  const name = String(value || "").split(/[\\/]/).pop() || "";
  return name.split("?")[0].split("#")[0];
}

function nameFromUrl(value) {
  try {
    return decodeURIComponent(fileName(new URL(value).pathname));
  } catch {
    return "";
  }
}

function extensionOf(name) {
  const match = /\.([a-z0-9]{1,10})$/i.exec(name || "");
  return match ? match[1].toLowerCase() : "";
}

function typeList(settings) {
  return new Set(String(settings.types || "").toLowerCase().split(/[\s,;.]+/).filter(Boolean));
}

function hostExcluded(url, settings) {
  let host;
  try {
    host = new URL(url).hostname.toLowerCase();
  } catch {
    return true;
  }
  return String(settings.exclude || "").toLowerCase().split(/[\s,;]+/).filter(Boolean)
    .some(rule => host === rule.replace(/^\*\./, "") || host.endsWith("." + rule.replace(/^\*\./, "")));
}

async function cookieRecords(url) {
  if (!api.cookies || !isWebUrl(url)) return [];
  try {
    return (await api.cookies.getAll({url})).slice(0, 300).map(cookie => ({
      domain: cookie.domain, path: cookie.path, name: cookie.name, value: cookie.value,
      secure: cookie.secure, hostOnly: cookie.hostOnly, expires: cookie.expirationDate || 0,
    }));
  } catch {
    return [];
  }
}

async function cookieHeader(url) {
  return (await cookieRecords(url)).map(cookie => `${cookie.name}=${cookie.value}`).join("; ");
}

/* A download as Rah needs it: the link plus the browser's referrer, cookies and user agent. */
async function describeDownload(url, referrer = "", filename = "") {
  return {
    url, filename, referrer: isWebUrl(referrer) ? referrer : "",
    cookie: await cookieHeader(url), user_agent: navigator.userAgent,
  };
}

async function rah(action, payload, options = {}) {
  let reply;
  try {
    reply = await api.runtime.sendNativeMessage(RAH_HOST, {action, payload, ...options});
  } catch (error) {
    throw Error("Rah Download Manager is not installed, or its browser helper is missing. Reinstall the Rah package.");
  }
  if (!reply) throw Error("Rah did not answer.");
  if (reply.error) throw Error(reply.error);
  return reply;
}

async function sendLinks(items, options = {}) {
  return rah("add", {items}, options);
}

async function probeMedia(url, referrer = "") {
  const payload = {url, referrer: isWebUrl(referrer) ? referrer : "", user_agent: navigator.userAgent,
    cookies: await cookieRecords(url)};
  return (await rah("probe", payload)).media;
}

async function sendMedia(media, option, referrer = "") {
  return rah("media", {
    url: media.url, title: media.title, format: option.format, audio: option.audio || "",
    label: `${option.label} ${option.detail}`.replace("Audio only ", ""),
    referrer: isWebUrl(referrer) ? referrer : "", user_agent: navigator.userAgent,
    cookies: await cookieRecords(media.url),
  });
}

function humanSize(bytes) {
  if (!bytes) return "";
  const exponent = Math.min(4, Math.floor(Math.log(bytes) / Math.log(1024)));
  return `${(bytes / 1024 ** exponent).toFixed(exponent ? 1 : 0)} ${["B", "KB", "MB", "GB", "TB"][exponent]}`;
}

function openWindow(page, params, size = {width: 560, height: 640}) {
  const query = new URLSearchParams(params).toString();
  return api.windows.create({url: api.runtime.getURL(`${page}?${query}`), type: "popup", ...size});
}

if (typeof module !== "undefined") {
  module.exports = {DEFAULT_SETTINGS, isWebUrl, fileName, nameFromUrl, extensionOf, typeList, hostExcluded};
}
