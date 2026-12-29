# Rah Download Manager

Rah is a free download manager for Linux with a standalone desktop window, in the spirit of IDM. Extensions for Google Chrome, Chromium and Firefox hand browser downloads to Rah, and a **Download this video** button lets you choose a quality. The download engine uses Python's standard library; video pages go through yt-dlp and ffmpeg.

## Install on Linux Mint

Download `rah-download-manager_0.5.0-2_all.deb` from the project's **Releases** page. Open it with the package installer, or run this command from the folder containing the package.

```bash
sudo apt install ./rah-download-manager_0.5.0-2_all.deb
```

Open **Rah Download Manager** from the applications menu or run `rah-download-manager` on your desktop. Closing the window keeps Rah running, minimized in the panel or hidden in the system tray (choose in **Settings**); quit with **Ctrl+Q** or from the tray icon. **Start Rah when I log in** in Settings starts it minimized at login. If you quit, the app saves the queue and picks it up when you reopen Rah. Scheduled jobs run while the app is open. If an earlier version is still running, close it before opening the desktop app.

Rah saves files to `~/Downloads/Rah` (change the folder in **Settings**) and stores its queue and settings under `${XDG_STATE_HOME:-~/.local/state}/rah` by default. Upgrades use the existing queue and settings.

## Run from source or in a browser

For the desktop window, install `python3-gi`, `gir1.2-gtk-3.0`, and `gir1.2-webkit2-4.1` and run `/usr/bin/python3 rah.py --desktop` from the project folder. Use `--browser` to open the interface in your default browser. Use `--no-browser` to print the local URL and open it manually. In browser mode, keep the terminal process running while transfers are active and press **Ctrl+C** to stop Rah. To choose another destination, supply `--directory`.

```bash
python3 rah.py --directory "$HOME/Downloads/Cartoons" --no-browser
```

## Download files

- Open **Add links**, paste one HTTP or HTTPS link per line, and submit. Set a date and time to hold the download until then, or tick **Add without starting** to pause it. Scheduled jobs require Rah to be running.
- Set concurrent downloads, maximum connections per file and the combined speed limit under **Settings**. See **Fast downloads in pieces** below.
- Click a download to select it (Ctrl+click and Shift+click for several). Double-click opens a finished file. Right-click for **Open file**, **Open file location**, **Redownload**, **Copy download link**, **Move file to Trash…**, **Properties** and the other actions. **Redownload** keeps a finished file that is still there and numbers the new one.
- Select downloads to pause, resume, retry or remove them. Removal deletes the entry and its staged pieces. Finished files stay in the destination.
- **Fast downloads in pieces.** Like IDM, Rah splits a file into pieces, downloads them over several connections (8 by default, up to 32) and joins them when all are complete. A connection that finishes early takes half of the largest remaining piece. The progress bar shows every piece; **Properties** lists them. If a server refuses that many connections, Rah continues with fewer, and it retries dropped connections by itself. Pieces need a server that supports byte ranges; other servers get one normal connection, and those downloads start again after a pause.
- For an expired link, select a paused or failed download and choose **Replace link**. Rah reuses partial data when the same origin and path and a strong server validator confirm the same file. A new hostname, path or validator causes a fresh download. Playback links that rely on your signed-in session may require a new direct link from the site.
- Add an optional SHA-256 checksum for a single file. Rah verifies the checksum before publishing the finished file.

## Browser integration

Installing the package registers Rah with Google Chrome, Chromium and Firefox.

- **Chrome and Chromium** install the Rah extension automatically the next time they start. If you remove it, Chrome does not add it again; load `/usr/share/rah-download-manager/chrome/unpacked` from `chrome://extensions` (Developer mode → **Load unpacked**) to bring it back.
- **Firefox** only installs add-ons signed by Mozilla. Signing is free and private; follow [packaging/FIREFOX-SIGNING.md](packaging/FIREFOX-SIGNING.md) once per version, then rebuild the package. Firefox then installs the add-on on its next start.

What the extension does:

- **Takes over downloads.** Files you download in the browser go to Rah, with the browser's cookies, referrer and user agent so signed-in downloads keep working. Choose file types, a minimum size and sites to skip in the extension's settings. **Let the next download go to the browser** in the toolbar popup skips Rah for one minute. If Rah cannot take a download, the browser downloads it as usual.
- **Download this video.** Point at a video player and click the button, or right-click a page and choose **Download video from this page…**. Rah lists the qualities (1080p, 720p, …, audio only as MP3) with their sizes.
- **Right-click menus:** **Download with Rah** on links, **Download this video with Rah** on players, and **Download all links with Rah…**, which opens a list with type filters.
- **Media on this page.** The toolbar popup lists video files and HLS/DASH streams that the page loaded.

Rah starts by itself when the browser sends it something. Download material you have permission to save. Rah does not bypass DRM.

## Video downloads and the clipboard

Video downloads use [yt-dlp](https://github.com/yt-dlp/yt-dlp) to read video pages and ffmpeg to join video and audio or convert to MP3. Open **Settings** in Rah and choose **Install yt-dlp**; Rah downloads the official release, checks its SHA-256 and keeps it up to date in its profile folder. Install ffmpeg with `sudo apt install ffmpeg` if Settings reports it missing. Use **Download video** in Rah's window to paste a video page address directly.

When you copy a download link (for example a `.zip`, `.iso` or `.mp4` address), Rah offers to download it. Turn this off in **Settings**.

## Release scope

Rah 0.5 supports batch links, downloads in pieces over several connections, persistent HTTP(S) downloads, schedules, configurable parallelism, limiting, categorized views, link replacement, browser integration, video downloads with quality choice and clipboard monitoring. The desktop window uses GTK and an embedded WebKit view. The local UI binds to loopback and checks the origin and a per-launch token before it accepts changes.

## Build and test

From the repository root, run the download engine and extension checks.

```bash
python3 -m unittest discover -s tests -v
node tests/test_media.js
node tests/test_extension.js
```

The Python checks use a local HTTP server to exercise byte ranges, restarting a download with matching partial data, batch downloads, scheduling, checksum failure, local API request validation, browser cookies, video quality listing and the browser helper. Node.js is needed only for the extension tests.

Install `dpkg-deb` to build the Debian package from the repository root.

```bash
sh packaging/build-deb.sh
```

The build writes `rah-download-manager_0.5.0-2_all.deb` and `rah-firefox-0.5.0.zip` (for Mozilla signing) to the project folder. Pass an output directory to write them elsewhere.

`packaging/keys/chrome-extension.pem` signs the Chrome extension and fixes its ID. Keep a backup: with a different key the extension gets a new ID and the browser helper stops trusting it. Never publish it: anyone who has it can make an extension that Rah trusts. `.gitignore` keeps it out of the repository.

## GitHub releases

Publish the source files in the repository. Create a GitHub Release tagged `v0.5.0` from the corresponding commit, use the [changelog](CHANGELOG.md) for the release notes, and attach `rah-download-manager_0.5.0-2_all.deb` as a release asset.

Rah is available under the [MIT License](LICENSE).

## راهنمای سریع فارسی

بعد از نصب بستهٔ `.deb`، **مدیریت دانلود راه** را از منوی برنامه‌ها باز کن. در **Add links** هر لینک را در یک خط وارد کن. فایل‌ها به‌طور پیش‌فرض در `~/Downloads/Rah` ذخیره می‌شوند و پوشه را می‌شود در **Settings** عوض کرد. با بستن پنجره، راه در پنل یا tray می‌ماند و دانلودها ادامه پیدا می‌کنند. با کلیک روی عنوان هر ستون، فهرست بر اساس همان ستون مرتب می‌شود. کروم و کرومیوم افزونهٔ راه را بعد از نصب، در اجرای بعدی خودشان اضافه می‌کنند. برای فایرفاکس، افزونه باید یک بار توسط Mozilla امضا شود (راهنما: `packaging/FIREFOX-SIGNING.md`). فایل‌ها مثل IDM در چند قسمت هم‌زمان دانلود و در پایان به هم وصل می‌شوند؛ تعداد اتصال‌ها را در **Settings** (گزینهٔ Connections per file) تغییر بده. برای دانلود ویدیو، در **Settings** دکمهٔ **Install** را بزن (yt-dlp و Deno را نصب می‌کند).
