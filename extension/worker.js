"use strict";
importScripts("media.js");

const hosts = {origins: ["http://*/*", "https://*/*"]};
const monitorKey = tabId => `tab:${tabId}`;
const pending = new Map();

function inTab(tabId, operation) {
  const task = (pending.get(tabId) || Promise.resolve()).catch(() => {}).then(operation);
  pending.set(tabId, task);
  task.finally(() => {
    if (pending.get(tabId) === task) pending.delete(tabId);
  }).catch(() => {});
  return task;
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== chrome.runtime.id || !Number.isInteger(message?.tabId)) return false;
  const {tabId, action} = message;
  const key = monitorKey(tabId);
  inTab(tabId, async () => {
    if (action === "start") {
      if (!await chrome.permissions.contains(hosts)) throw Error("Permission to watch media requests is required.");
      await chrome.storage.session.set({[key]: {until: Date.now() + 10 * 60 * 1000, items: []}});
    } else if (action === "stop") {
      await chrome.storage.session.remove(key);
    }
    const data = (await chrome.storage.session.get(key))[key];
    return {watching: Boolean(data && data.until > Date.now()), items: data?.items || []};
  }).then(reply, error => reply({error: error.message}));
  return true;
});

chrome.webRequest.onHeadersReceived.addListener(details => {
  if (details.tabId < 0 || details.statusCode < 200 || details.statusCode >= 300) return;
  const contentType = details.responseHeaders?.find(header => header.name.toLowerCase() === "content-type")?.value;
  const media = classifyMedia(details.url, contentType);
  if (!media || media.url.length > 4096) return;
  inTab(details.tabId, async () => {
    const key = monitorKey(details.tabId);
    const data = (await chrome.storage.session.get(key))[key];
    if (!data || Date.now() > data.until || data.items.some(item => item.url === media.url)) return;
    data.items = [...data.items.slice(-39), media];
    await chrome.storage.session.set({[key]: data});
  }).catch(() => {});
}, {urls: ["http://*/*", "https://*/*"]}, ["responseHeaders"]);

function resetTab(tabId) {
  return inTab(tabId, () => chrome.storage.session.remove(monitorKey(tabId))).catch(() => {});
}

chrome.tabs.onRemoved.addListener(resetTab);
chrome.tabs.onUpdated.addListener((tabId, change) => {
  if (change.url) resetTab(tabId);
});
