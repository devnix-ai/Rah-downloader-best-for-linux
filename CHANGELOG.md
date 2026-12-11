# Changelog

## 0.2.0

- Launch Rah in its own resizable desktop window from the Linux applications menu or with `rah-download-manager` on a graphical desktop.
- Minimize the window to keep transfers running. Rah asks before quitting if downloads are active or scheduled and saves the queue for the next launch.
- Upgrade from the 0.1 Debian package using the same download queue and settings.
- Run `rah-download-manager --browser` to use your default browser or `rah-download-manager --no-browser` to print the local address.
- Build the Debian installer from the repository with `sh packaging/build-deb.sh`.
