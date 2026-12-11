"use strict";

function classifyMedia(address, contentType = "") {
  let url;
  try {
    url = new URL(address);
  } catch {
    return null;
  }
  if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) return null;
  url.hash = "";
  const type = contentType.split(";")[0].trim().toLowerCase();
  const path = url.pathname.toLowerCase();
  if (/\.(m4s|ts|cmfv|cmfa)$/.test(path) || type === "video/mp2t") return null;
  let kind;
  if (path.endsWith(".m3u8") || ["application/vnd.apple.mpegurl", "application/x-mpegurl", "audio/mpegurl", "audio/x-mpegurl"].includes(type)) {
    kind = "HLS";
  } else if (path.endsWith(".mpd") || type === "application/dash+xml") {
    kind = "DASH";
  } else if (/\.(mp4|m4v|webm|mov|ogv|mkv|avi|mpeg|mpg)$/.test(path) || type.startsWith("video/")) {
    kind = "Video";
  }
  return kind ? {url: url.href, kind} : null;
}

if (typeof module !== "undefined") module.exports = {classifyMedia};
