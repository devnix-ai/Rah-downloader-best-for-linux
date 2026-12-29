# Changelog

## 0.5.0

- Faster downloads in pieces, like IDM: up to 32 connections per file (it was 8), 8 by default. If you still had the old default of 4, Rah changes it to 8 once.
- A connection that finishes early takes over half of the largest remaining piece, so all connections stay busy until the end.
- Works with many more servers: a strong ETag is no longer needed. Without one, Rah compares the end of each saved piece with the server's copy before it continues.
- A dropped connection no longer stops the download. Rah retries that piece alone, and uses fewer connections when a server refuses so many.
- Links that redirect are followed once, so all pieces come from the same server.
- Joining the pieces needs free space for one extra piece instead of a second copy of the file, and continues after an interruption.
- The progress bar shows each piece filling up. **Properties** lists the pieces and what each one is doing.
- The speed column shows the last few seconds instead of the average since the start.
- HLS and DASH videos download several fragments at once when no speed limit is set.
- Unfinished downloads from 0.4 continue where they stopped.
- Fixed: reopening Rah right after quitting could say that it was already running.

### Package 0.5.0-2

- Security: the Chrome extension has a new signing key and a new ID, because the old key was published in the repository by mistake. Rah no longer accepts the old extension. Chrome installs the new one the next time it starts; if the old one is still listed in `chrome://extensions`, remove it. The extension's settings start from their defaults.

## 0.4.5

- Click anywhere on a download to select it. Ctrl+click adds or removes one, Shift+click selects a range, and the arrow keys, Ctrl+A and Esc work too. Double-click opens a finished file.
- Right-click a download for **Open file**, **Open file location** (with the file selected in the file manager), **Start / Resume**, **Pause**, **Redownload**, **Copy download link**, **Replace link…**, **Remove from list…**, **Move file to Trash…** and **Properties**. With several downloads selected, the menu acts on all of them.
- **Redownload** starts the same entry again from the beginning. A finished file that is still in the folder is kept, and the new one gets a number: `report (1).pdf`.
- The list shows the name the file really has on disk, including that number.
- Rows no longer change height while the speed changes.

## 0.4.4

- Resize any column: drag the line at the right edge of its heading, or focus it and use the arrow keys. Double-click the line to go back to the standard layout.
- Rah now keeps the sort order and column widths in its own settings, so they survive restarts in the desktop window too (0.4.3 forgot the sort order after a restart).

## 0.4.3

- New **Added**, **Last tried** and **Finished** columns. Hover a date to see it in full.
- Click any column heading to sort by it; click again to reverse. The list starts with the newest downloads first, and Rah remembers your choice.
- Choose the save folder in **Settings**, by typing a path or with **Choose…**. New downloads go there; downloads that already started finish in their own folder. `--directory` still overrides it for one session.
- Fixed: an error in Settings disappeared after a second.

## 0.4.2

- Closing the window keeps Rah running. Choose in Settings: minimized in the panel (default), hidden in the system tray, or quit.
- Rah's icon in the system tray (Cinnamon, MATE, Xfce, and AppIndicator desktops): click to show or hide the window; right-click for **Open Rah** and **Quit Rah**. The tooltip shows active downloads and speed.
- **Start Rah when I log in** in Settings starts Rah minimized at login, so scheduled downloads run. It appears in the desktop's Startup Applications too.
- Opening Rah from the menu while it runs brings the existing window back. Quit with Ctrl+Q or from the tray; Rah asks first if downloads are active.

## 0.4.1

- YouTube works again with current yt-dlp: **Install** in Settings now also installs Deno, the JavaScript runtime yt-dlp needs for YouTube, and checks its SHA-256. Settings shows its status.
- Within the quality you pick, Rah prefers H.264 video and AAC audio so files play everywhere.
- HLS (`.m3u8`) and DASH (`.mpd`) links you add, copy or send from the browser become video downloads instead of saving the playlist text.
- Downloads that answer a form submission stay in the browser, because they cannot be requested again.
- **Download all links** works with many links on sites with large cookies.
- **Let the next download go to the browser** keeps working when Chrome puts the extension to sleep.
- The extension no longer wakes up for ordinary page traffic; it watches only media and playlist requests.
- The browser helper does not open a second window when Rah runs in a web browser tab, and finds Rah even when the browser starts it with a short PATH.

## 0.4.0

- Browser integration for Google Chrome, Chromium and Firefox. Downloads you start in the browser go to Rah, with the browser's cookies and referrer so signed-in downloads work. Choose file types, a minimum size and sites to skip in the extension's settings, or let the next download go to the browser.
- A **Download this video** button appears on video players. Pick a quality (1080p, 720p, …) or audio only as MP3, IDM-style. Rah uses yt-dlp and ffmpeg and installs and updates its own copy of yt-dlp from Settings.
- Right-click menus: **Download with Rah**, **Download this video with Rah**, **Download video from this page…** and **Download all links with Rah…** with filters by file type.
- The extension's toolbar button lists video and HLS/DASH streams found on the page.
- New **Download video** window inside Rah for pasting a video page address.
- Clipboard monitoring: copy a download link and Rah offers to download it. Turn it off in Settings.
- Chrome and Chromium install the extension automatically. Firefox does so once the add-on is signed by Mozilla (see `packaging/FIREFOX-SIGNING.md`).

## 0.3.0

- New Rah app icon in the applications menu, panel, window switcher and the app's own header.
- The menu entry shows up right after installing, without logging out, and can be pinned to the panel or added to the desktop.
- Right-click the menu entry and choose **Open in Web Browser** to use your browser instead of the app window.
- Search the menu for "download" or «دانلود» to find Rah.

## 0.2.0

- Launch Rah in its own resizable desktop window from the Linux applications menu or with `rah-download-manager` on a graphical desktop.
- Minimize the window to keep transfers running. Rah asks before quitting if downloads are active or scheduled and saves the queue for the next launch.
- Upgrade from the 0.1 Debian package using the same download queue and settings.
- Run `rah-download-manager --browser` to use your default browser or `rah-download-manager --no-browser` to print the local address.
- Build the Debian installer from the repository with `sh packaging/build-deb.sh`.
