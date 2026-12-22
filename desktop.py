"""GTK window for the local Rah interface."""

import contextlib
import hashlib
import json
import os
import signal
import threading

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gdk, Gio, GLib, Gtk, WebKit2


APP_ID = "org.rahdownloadmanager.Rah"
APP_NAME = "Rah Download Manager"
APP_ICON = "rah-download-manager"
FALLBACK_ICON = "folder-download"
SOURCE_ICON = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", "icon.svg")


def use_app_icon():
    """Use the installed theme icon, or the bundled SVG when running from source."""
    global APP_ICON
    theme = Gtk.IconTheme.get_default()
    if theme is not None and theme.has_icon(APP_ICON):
        Gtk.Window.set_default_icon_name(APP_ICON)
        return
    try:
        Gtk.Window.set_default_icon_from_file(SOURCE_ICON)
    except GLib.Error:
        APP_ICON = FALLBACK_ICON
        Gtk.Window.set_default_icon_name(APP_ICON)


def show_error(message, detail, parent=None):
    dialog = Gtk.MessageDialog(
        transient_for=parent, modal=True, message_type=Gtk.MessageType.ERROR,
        buttons=Gtk.ButtonsType.CLOSE, text=message,
    )
    dialog.format_secondary_text(detail)
    dialog.run()
    dialog.destroy()


def keep_navigation_local(_view, decision, kind, address):
    if kind == WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
        request = decision.get_navigation_action().get_request()
        if request.get_uri() == address:
            return False
    elif kind != WebKit2.PolicyDecisionType.NEW_WINDOW_ACTION:
        return False
    decision.ignore()
    return True


def run_script(view, code):
    if hasattr(view, "evaluate_javascript"):
        view.evaluate_javascript(code, -1, None, None, None, None, None)
    else:
        view.run_javascript(code, None, None, None)


def watch_clipboard(window, view, manager):
    """Offer copied download links, like IDM's clipboard monitoring."""
    from rah import is_download_link

    clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
    seen = {"text": None}

    def received(_clipboard, text, offer):
        text = (text or "").strip()
        if text == seen["text"]:
            return
        seen["text"] = text
        if offer and manager.settings.get("clipboard", True) and is_download_link(text):
            window.present()
            run_script(view, f"window.rahOffer && window.rahOffer({json.dumps(text)})")

    clipboard.request_text(received, False)  # Ignore whatever was copied before Rah started.
    clipboard.connect("owner-change", lambda board, _event: board.request_text(received, True))

    def copy(text):
        """Called from the web server thread. Rah must not offer a link that it copied itself."""
        def put():
            seen["text"] = text.strip()
            clipboard.set_text(text, -1)
            clipboard.store()
            return GLib.SOURCE_REMOVE

        GLib.idle_add(put)

    manager.clipboard_writer = copy


def active_jobs(manager):
    pending = {"queued", "downloading", "pausing"}
    jobs = manager.snapshot()["jobs"]
    return [job for job in jobs if job["status"] in pending]


def confirm_quit(window, manager):
    """Ask before quitting while downloads are active or scheduled. True means quit."""
    if not active_jobs(manager):
        return True
    window.present()
    dialog = Gtk.MessageDialog(
        transient_for=window, modal=True, message_type=Gtk.MessageType.QUESTION,
        buttons=Gtk.ButtonsType.NONE, text="Quit Rah Download Manager?",
    )
    dialog.format_secondary_text(
        "Active and scheduled downloads will wait until you reopen Rah. "
        "Close the window instead to keep downloading."
    )
    dialog.add_button("Keep Rah running", Gtk.ResponseType.CANCEL)
    dialog.add_button("Quit Rah", Gtk.ResponseType.ACCEPT)
    dialog.set_default_response(Gtk.ResponseType.CANCEL)
    response = dialog.run()
    dialog.destroy()
    return response == Gtk.ResponseType.ACCEPT


class Tray:
    """Rah's icon in the system tray: Cinnamon's XApp icon, then AppIndicator, then the classic tray."""

    def __init__(self, icon, toggle, show, quit):
        self.kind = None
        self.icon = None
        menu = Gtk.Menu()
        for label, callback in (("Open Rah", show), (None, None), ("Quit Rah", quit)):
            item = Gtk.SeparatorMenuItem() if label is None else Gtk.MenuItem(label=label)
            if callback:
                item.connect("activate", lambda _item, run=callback: run())
            menu.append(item)
        menu.show_all()
        self.menu = menu
        with contextlib.suppress(ValueError, ImportError, AttributeError, GLib.Error):
            gi.require_version("XApp", "1.0")
            from gi.repository import XApp

            self.icon = XApp.StatusIcon()
            self.icon.set_name("rah-download-manager")
            self.icon.set_icon_name(icon)
            self.icon.set_secondary_menu(menu)
            self.icon.connect("activate", lambda *_: toggle())
            self.icon.set_visible(True)
            self.kind = "xapp"
            self.monitors = XApp.StatusIcon.any_monitors
            return
        with contextlib.suppress(ValueError, ImportError, AttributeError, GLib.Error):
            gi.require_version("AyatanaAppIndicator3", "0.1")
            from gi.repository import AyatanaAppIndicator3 as indicator

            self.icon = indicator.Indicator.new("rah-download-manager", icon, indicator.IndicatorCategory.APPLICATION_STATUS)
            self.icon.set_status(indicator.IndicatorStatus.ACTIVE)
            self.icon.set_menu(menu)
            self.kind = "indicator"
            return
        with contextlib.suppress(AttributeError, GLib.Error):
            self.icon = Gtk.StatusIcon.new_from_icon_name(icon) if not os.path.isabs(icon) else Gtk.StatusIcon.new_from_file(icon)
            self.icon.connect("activate", lambda *_: toggle())
            self.icon.connect("popup-menu", lambda _icon, button, time: menu.popup(None, None, None, None, button, time))
            self.kind = "status"

    def available(self):
        """True when the user can see the icon, so hiding the window is safe."""
        if self.kind == "xapp":
            return bool(self.monitors())  # A Cinnamon, MATE or Xfce tray is showing XApp icons.
        if self.kind == "indicator":
            return True
        if self.kind == "status":
            return self.icon.is_embedded()
        return False

    def set_tooltip(self, text):
        if self.kind in {"xapp", "status"}:
            self.icon.set_tooltip_text(text)
        elif self.kind == "indicator":
            self.icon.set_title(text)


def run_desktop(session, profile_key, start_hidden=False):
    GLib.set_prgname("rah-download-manager")
    GLib.set_application_name(APP_NAME)
    if not Gtk.init_check()[0]:
        raise OSError("Could not open a graphical display. Use --no-browser to run from a terminal.")
    use_app_icon()

    app_id = APP_ID
    if profile_key is not None:
        profile_id = hashlib.sha256(os.fsencode(profile_key)).hexdigest()[:24]
        app_id = f"{APP_ID}.p{profile_id}"
    app = Gtk.Application(application_id=app_id)
    failed = False
    state = {"window": None, "manager": None, "tray": None, "told": False}

    def show_window():
        if state["window"] is not None:
            state["window"].deiconify()
            state["window"].present()

    def toggle_window():
        window = state["window"]
        if window is None:
            return
        if window.get_visible() and window.is_active():
            put_away(window)
        else:
            show_window()

    def put_away(window):
        """Closing the window keeps Rah running: minimized in the panel, or hidden in the tray."""
        mode = state["manager"].settings.get("on_close", "minimize")
        tray = state["tray"]
        if mode == "tray" and tray is not None and tray.available():
            window.hide()
            if not state["told"]:
                state["told"] = True
                notice = Gio.Notification.new("Rah is still running")
                notice.set_body("Downloads continue. Click Rah's icon in the tray to open it again.")
                app.send_notification("hidden", notice)
        else:
            window.iconify()

    def quit_app():
        window, manager = state["window"], state["manager"]
        if window is None or confirm_quit(window, manager):
            app.quit()

    def on_delete(window, _event):
        if state["manager"].settings.get("on_close", "minimize") == "quit":
            if confirm_quit(window, state["manager"]):
                app.quit()
            return True
        put_away(window)
        return True

    def update_tooltip():
        if state["tray"] is not None and state["manager"] is not None:
            jobs = state["manager"].snapshot()["jobs"]
            running = sum(job["status"] == "downloading" for job in jobs)
            waiting = sum(job["status"] == "queued" for job in jobs)
            speed = sum(job["speed"] for job in jobs)
            text = APP_NAME if not running and not waiting else (
                f"Rah: {running} downloading, {waiting} waiting · {speed / 1048576:.1f} MiB/s"
            )
            state["tray"].set_tooltip(text)
        return GLib.SOURCE_CONTINUE

    with contextlib.ExitStack() as resources:
        def activate(application):
            nonlocal failed
            if state["window"] is not None:
                show_window()  # Opening Rah again brings the running window back.
                return

            try:
                manager, server, address = resources.enter_context(session)
                threading.Thread(target=server.serve_forever, name="rah-ui", daemon=True).start()
                resources.callback(server.shutdown)
            except (OSError, ValueError) as error:
                failed = True
                show_error("Rah could not start", str(error))
                application.quit()
                return

            window = Gtk.ApplicationWindow(application=application, title=APP_NAME)
            window.set_default_size(1280, 760)
            window.connect("delete-event", on_delete)
            state.update(window=window, manager=manager)

            def pick_folder(current):
                """Called from the web server thread: ask GTK, on its own thread, for a folder."""
                answer = {}
                done = threading.Event()

                def ask():
                    try:
                        dialog = Gtk.FileChooserNative.new(
                            "Choose where Rah saves downloads", window, Gtk.FileChooserAction.SELECT_FOLDER, "_Choose", "_Cancel",
                        )
                        if os.path.isdir(current):
                            dialog.set_current_folder(current)
                        if dialog.run() == Gtk.ResponseType.ACCEPT:
                            answer["folder"] = dialog.get_filename() or ""
                        dialog.destroy()
                    finally:
                        done.set()
                    return GLib.SOURCE_REMOVE

                GLib.idle_add(ask)
                done.wait()
                return answer.get("folder", "")

            manager.folder_picker = pick_folder
            theme = Gtk.IconTheme.get_default()
            icon = APP_ICON if theme is not None and theme.has_icon(APP_ICON) else SOURCE_ICON
            state["tray"] = Tray(icon, toggle_window, show_window, quit_app)
            update_tooltip()
            resources.callback(GLib.source_remove, GLib.timeout_add_seconds(2, update_tooltip))

            view = WebKit2.WebView.new_with_context(WebKit2.WebContext.new_ephemeral())
            view.connect("decide-policy", keep_navigation_local, address)
            window.add(view)
            view.load_uri(address)
            watch_clipboard(window, view, manager)
            view.show()
            if start_hidden:
                # Started at login: stay out of the way until the tray icon settles.
                window.realize()
                GLib.timeout_add(1500, lambda: put_away(window) or GLib.SOURCE_REMOVE)
                window.show()
                window.iconify()
            else:
                window.show_all()

        def quit_from_signal():
            app.quit()
            return GLib.SOURCE_CONTINUE

        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_: quit_app())
        app.add_action(quit_action)
        app.set_accels_for_action("app.quit", ["<Primary>q"])
        app.connect("activate", activate)

        for signum in (signal.SIGINT, signal.SIGTERM):
            source = GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signum, quit_from_signal)
            resources.callback(GLib.source_remove, source)

        result = app.run([])
    return 1 if failed else result
