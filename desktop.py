"""GTK window for the local Rah interface."""

import contextlib
import hashlib
import json
import os
import signal
import threading

import gi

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


def confirm_close(window, _event, manager):
    pending = {"queued", "downloading", "pausing"}
    if not any(job["status"] in pending for job in manager.snapshot()["jobs"]):
        return False

    dialog = Gtk.MessageDialog(
        transient_for=window, modal=True, message_type=Gtk.MessageType.QUESTION,
        buttons=Gtk.ButtonsType.NONE, text="Quit Rah Download Manager?",
    )
    dialog.format_secondary_text(
        "Active and scheduled downloads will wait until you reopen Rah. "
        "Minimize the window to keep downloading."
    )
    dialog.add_button("Keep Rah open", Gtk.ResponseType.CANCEL)
    dialog.add_button("Quit Rah", Gtk.ResponseType.ACCEPT)
    dialog.set_default_response(Gtk.ResponseType.CANCEL)
    response = dialog.run()
    dialog.destroy()
    return response != Gtk.ResponseType.ACCEPT


def run_desktop(session, profile_key):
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

    with contextlib.ExitStack() as resources:
        def activate(application):
            nonlocal failed
            window = application.get_active_window()
            if window is not None:
                window.present()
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
            window.set_default_size(1100, 700)
            window.connect("delete-event", confirm_close, manager)

            view = WebKit2.WebView.new_with_context(WebKit2.WebContext.new_ephemeral())
            view.connect("decide-policy", keep_navigation_local, address)
            window.add(view)
            window.show_all()
            view.load_uri(address)
            watch_clipboard(window, view, manager)

        def quit_from_signal():
            app.quit()
            return GLib.SOURCE_CONTINUE

        def request_quit(*_):
            window = app.get_active_window()
            if window is not None:
                window.close()

        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", request_quit)
        app.add_action(quit_action)
        app.set_accels_for_action("app.quit", ["<Primary>q"])
        app.connect("activate", activate)

        for signum in (signal.SIGINT, signal.SIGTERM):
            source = GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signum, quit_from_signal)
            resources.callback(GLib.source_remove, source)

        result = app.run([])
    return 1 if failed else result
