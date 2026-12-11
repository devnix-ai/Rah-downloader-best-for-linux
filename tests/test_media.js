"use strict";
const assert = require("node:assert/strict");
const {classifyMedia} = require("../extension/media.js");

assert.deepEqual(classifyMedia("https://video.example/clip.MP4?token=secret#start"), {
  url: "https://video.example/clip.MP4?token=secret", kind: "Video",
});
assert.equal(classifyMedia("https://video.example/stream.m3u8").kind, "HLS");
assert.equal(classifyMedia("https://video.example/play", "application/dash+xml; charset=utf-8").kind, "DASH");
assert.equal(classifyMedia("https://video.example/watch.mp4", "video/mp4").kind, "Video");
assert.equal(classifyMedia("https://video.example/chunk.m4s", "video/mp4"), null);
assert.equal(classifyMedia("https://video.example/chunk", "video/mp2t"), null);
assert.equal(classifyMedia("blob:https://video.example/id", "video/mp4"), null);
assert.equal(classifyMedia("https://video.example/page", "text/html"), null);
assert.equal(classifyMedia("https://person:token@video.example/video.mp4"), null);
console.log("Direct video, HLS, DASH and non-media classification passed.");
