# Rah Download Manager

Rah is a free download manager for Linux. It runs locally and opens its interface in your browser. The core uses Python's standard library. Chrome and Chromium users can load the companion extension to discover video links on pages they choose.

## Run on Linux Mint

You need Python 3.10 or later. Extract the project and run this command from the folder containing `rah.py`.

```bash
python3 rah.py
```

By default Rah saves files to `~/Downloads/Rah` and stores its queue under `${XDG_STATE_HOME:-~/.local/state}/rah`. Keep the terminal process running while transfers are active. Closing the browser tab leaves the process running. Use **Ctrl+C** in the terminal to stop Rah. If the browser does not open, use the local address printed in the terminal.

Choose a different destination or run without opening a browser:

```bash
python3 rah.py --directory "$HOME/Downloads/Cartoons" --no-browser
```

## Download files

- Open **Add links**, paste one HTTP or HTTPS link per line, and submit. Set a date and time to hold the download until then, or tick **Add without starting** to pause it. Scheduled jobs require Rah to be running.
- Set concurrent downloads, maximum connections per file and the combined speed limit under **Settings**. Files large enough to split use multiple connections only when the server supports byte ranges and provides a strong ETag. Rah starts a new single transfer for servers that lack these facilities.
- Select downloads to pause, resume, retry or remove them. Removal deletes the entry and its staged pieces. Finished files stay in the destination.
- For an expired link, select a paused or failed download and choose **Replace link**. Rah reuses partial data when the same origin and path and a strong server validator confirm the same file. A new hostname, path or validator causes a fresh download. Playback links that rely on your signed-in session may require a new direct link from the site.
- Add an optional SHA-256 checksum for a single file. Rah verifies the checksum before publishing the finished file.

## Find video links in Chrome or Chromium

1. Visit `chrome://extensions` in your normal browser. Enable **Developer mode**, choose **Load unpacked**, and select this project's `extension` folder.
2. Open the page with a video you can download and click **Rah Video Links** in the toolbar. Play the video and use **Rescan page** if needed.
3. For links that appear only in network requests, click **Watch requests**, allow Chrome's optional host access, and start or reload the player. Reopen the popup to see direct video URLs and identified HLS or DASH manifests. Network collection is scoped to the chosen tab for up to 10 minutes and keeps its results in browser session storage. Only the URL and the type are collected. A full page navigation or closing the tab can clear the results.
4. Copy a direct video link and paste it into Rah. The extension discovers and copies HLS (`.m3u8`) and DASH (`.mpd`) manifest URLs. This release's download engine saves HTTP files and does not assemble manifest streams into a playable video.

Download material you have permission to save. The extension does not obtain credentials, bypass DRM, or expose links from other tabs in the popup for the current tab.

## Release scope

Rah 0.1 supports batch links, persistent HTTP(S) downloads, schedules, configurable parallelism, limiting, categorized views, link replacement and video link discovery. Browser download handoff, Firefox packaging, HLS/DASH conversion, torrents, a recursive site grabber, and a native desktop installer are future work. There is no hosted server. The local UI binds to loopback and checks the origin and a per-launch token before it accepts changes.

## Checks

From the repository root:

```bash
python3 -m unittest discover -s tests -v
node tests/test_media.js
```

The Python checks use a local HTTP server to exercise byte ranges, restarting a download with matching partial data, batch downloads, scheduling, checksum failure, and local API request validation. Node.js is needed only for the extension's classifier test.

## Publish this project on GitHub

Create an empty public repository named `rah-download-manager` in your account, then run these commands from the extracted project. Replace `YOUR-GITHUB-USERNAME` with your own username.

```bash
git init -b main
git add .
git commit -m "Release Rah Download Manager 0.1.0"
git remote add origin https://github.com/YOUR-GITHUB-USERNAME/rah-download-manager.git
git push -u origin main
```

Rah is available under the [MIT License](LICENSE).

## راهنمای سریع فارسی

داخل پوشهٔ پروژه دستور `python3 rah.py` را اجرا کن. پنل در مرورگر خودت باز می‌شود و فایل‌ها در `Downloads/Rah` ذخیره می‌شوند. در **Add links** هر لینک را در یک خط بگذار. برای تشخیص لینک ویدیو، پوشهٔ `extension` را از **Load unpacked** در `chrome://extensions` اضافه کن. برای انتشار عمومی هم دستورهای بخش **Publish this project on GitHub** را از پوشهٔ پروژه اجرا کن.
