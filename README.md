# Rah Download Manager

Rah is a free download manager for Linux with a standalone desktop window. The download engine uses Python's standard library. Chrome and Chromium users can load the companion extension to discover video links on pages they choose.

## Install on Linux Mint

Download `rah-download-manager_0.2.0-1_all.deb` from the project's **Releases** page. Open it with the package installer, or run this command from the folder containing the package.

```bash
sudo apt install ./rah-download-manager_0.2.0-1_all.deb
```

Open **Rah Download Manager** from the applications menu or run `rah-download-manager` on your desktop. Minimize the window to keep downloads running. If you quit, the app saves the queue and picks it up when you reopen Rah. Scheduled jobs run while the app is open. If an earlier version is still running, close it before opening the desktop app.

Rah saves files to `~/Downloads/Rah` and stores its queue and settings under `${XDG_STATE_HOME:-~/.local/state}/rah` by default. Upgrades use the existing queue and settings.

## Run from source or in a browser

For the desktop window, install `python3-gi`, `gir1.2-gtk-3.0`, and `gir1.2-webkit2-4.1` and run `/usr/bin/python3 rah.py --desktop` from the project folder. Use `--browser` to open the interface in your default browser. Use `--no-browser` to print the local URL and open it manually. In browser mode, keep the terminal process running while transfers are active and press **Ctrl+C** to stop Rah. To choose another destination, supply `--directory`.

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

1. Visit `chrome://extensions` in your normal browser. Enable **Developer mode**, choose **Load unpacked**, and select `/usr/share/rah-download-manager/extension` for the installed package or this project's `extension` folder when running from source.
2. Open the page with a video you can download and click **Rah Video Links** in the toolbar. Play the video and use **Rescan page** if needed.
3. For links that appear only in network requests, click **Watch requests**, allow Chrome's optional host access, and start or reload the player. Reopen the popup to see direct video URLs and identified HLS or DASH manifests. Network collection is scoped to the chosen tab for up to 10 minutes and keeps its results in browser session storage. Only the URL and the type are collected. A full page navigation or closing the tab can clear the results.
4. Copy a direct video link and paste it into Rah. The extension discovers and copies HLS (`.m3u8`) and DASH (`.mpd`) manifest URLs. This release's download engine saves HTTP files and does not assemble manifest streams into a playable video.

Download material you have permission to save. The extension does not obtain credentials, bypass DRM, or expose links from other tabs in the popup for the current tab.

## Release scope

Rah 0.2 supports batch links, persistent HTTP(S) downloads, schedules, configurable parallelism, limiting, categorized views, link replacement and video link discovery. The desktop window uses GTK and an embedded WebKit view. The local UI binds to loopback and checks the origin and a per-launch token before it accepts changes.

## Build and test

From the repository root, run the download engine and extension checks.

```bash
python3 -m unittest discover -s tests -v
node tests/test_media.js
```

The Python checks use a local HTTP server to exercise byte ranges, restarting a download with matching partial data, batch downloads, scheduling, checksum failure, and local API request validation. Node.js is needed only for the extension's classifier test.

Install `dpkg-deb` to build the Debian package from the repository root.

```bash
sh packaging/build-deb.sh
```

The build writes `rah-download-manager_0.2.0-1_all.deb` to the project folder. Pass an output directory to write it elsewhere.

## GitHub releases

Publish the source files in the repository. Create a GitHub Release tagged `v0.2.0` from the corresponding commit, use the [changelog](CHANGELOG.md) for the release notes, and attach `rah-download-manager_0.2.0-1_all.deb` as a release asset.

Rah is available under the [MIT License](LICENSE).

## راهنمای سریع فارسی

بعد از نصب بستهٔ `.deb`، **مدیریت دانلود راه** را از منوی برنامه‌ها باز کن. در **Add links** هر لینک را در یک خط وارد کن. فایل‌ها در `~/Downloads/Rah` ذخیره می‌شوند. برای ادامهٔ دانلود در حین کار با برنامه‌های دیگر، پنجرهٔ راه را کوچک کن. برای تشخیص لینک ویدیو، پوشهٔ `/usr/share/rah-download-manager/extension` را از **Load unpacked** در `chrome://extensions` اضافه کن.
