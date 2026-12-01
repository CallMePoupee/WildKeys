"""
WildKeys — UI process (no keyboard hooks here).
Hotkeys run in a separate worker.py process.
Close (X) hides to tray; minimize uses the taskbar as usual.
"""

from __future__ import annotations

import atexit
import json
import os
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

import webview

from paths import data_dir, install_dir, is_frozen, resource_dir
from storage import (
    HOTKEY_STATUS,
    Store,
    StoreError,
    _strict_json,
    clear_paste_events,
    take_paste_events,
    pending_insertion_alerts,
    acknowledge_insertion_alert,
    format_paste_line,
    hotkey_status_text,
    read_status,
    write_status,
)

APP_DIR = install_dir()
UI_PATH = resource_dir() / "ui" / "index.html"
# Window taskbar, tray, and (when frozen) process icon source
ICON_PATH = resource_dir() / "ui" / "logo.ico"
WORKER_PATH = APP_DIR / "worker.py"
STOP_PATH = data_dir() / "worker.stop"
SHOW_PATH = data_dir() / "show.request"


def _listen_for_show_requests(stop: threading.Event, show) -> None:
    while not stop.wait(0.25):
        try:
            SHOW_PATH.unlink()
        except (FileNotFoundError, OSError):
            continue
        show()


class Api:
    """
    JS bridge.

    IMPORTANT: only public *methods* may live without a leading underscore.
    pywebview walks public attributes and will try to expose nested objects
    like Store / Window / Tray — that breaks API injection ("bridge not ready").
    """

    def __init__(self) -> None:
        self._store = Store()
        clear_paste_events()
        self._paste_lock = threading.Lock()
        self._worker: subprocess.Popen | None = None
        self._worker_lock = threading.Lock()
        self._worker_shutdown = False
        self._worker_starting = False
        self._last_ui_status = "Ready"
        self._window: webview.Window | None = None
        self._tray: object | None = None
        self._maximized = False

    # ── window chrome (frameless custom title bar) ─────────
    def window_minimize(self) -> dict:
        if self._window is not None:
            try:
                self._window.minimize()
            except Exception:
                pass
        return {"ok": True}

    def window_toggle_maximize(self) -> dict:
        if self._window is None:
            return {"maximized": self._maximized}
        try:
            if self._maximized:
                self._window.restore()
                self._maximized = False
            else:
                self._window.maximize()
                self._maximized = True
        except Exception:
            pass
        return {"maximized": self._maximized}

    def window_close(self) -> dict:
        """Close (X) → tray, same as native close behavior."""
        tray = self._tray
        if tray is not None:
            try:
                if not tray.hide_to_tray():  # type: ignore[attr-defined]
                    return {"ok": False, "message": "The notification icon could not start. WildKeys is still open."}
            except Exception as exc:
                return {"ok": False, "message": f"Could not hide WildKeys: {exc}"}
        elif self._window is not None:
            return {"ok": False, "message": "The notification icon is not ready. WildKeys is still open."}
        return {"ok": True}

    def window_is_maximized(self) -> dict:
        return {"maximized": self._maximized}

    def window_drag_start(self) -> dict:
        """Snapshot window position for custom title-bar dragging."""
        if self._window is None:
            return {"x": 0, "y": 0, "maximized": self._maximized}
        try:
            if self._maximized:
                try:
                    self._window.restore()
                except Exception:
                    pass
                self._maximized = False
            return {
                "x": int(self._window.x or 0),
                "y": int(self._window.y or 0),
                "maximized": self._maximized,
            }
        except Exception:
            return {"x": 0, "y": 0, "maximized": self._maximized}

    def window_drag_move(self, x: int, y: int) -> dict:
        if self._window is None:
            return {"ok": False}
        try:
            self._window.move(int(x), int(y))
            return {"ok": True}
        except Exception:
            return {"ok": False}

    def boot(self) -> dict:
        """Called once from JS when bridge is ready — keep this fast."""
        if self._store.is_enabled():
            self._last_ui_status = self._current_hotkey_status()
            self._ensure_worker_async()
        else:
            self._last_ui_status = "Hotkeys paused"
            write_status(self._last_ui_status)
        return self.get_state()

    def ping(self) -> dict:
        """Tiny health check used by the UI to confirm the bridge is live."""
        return {"ok": True, "ts": time.time()}

    def shutdown(self) -> None:
        self._stop_worker()

    def get_state(self) -> dict:
        """Deck metadata only (no full line payloads) for a fast bridge."""
        self._store.reload_if_changed()
        snap = self._store.snapshot()
        status = read_status()
        message = status.get("message") or self._last_ui_status
        pages = self._store.list_pages()
        active_page_id = self._store.get_active_page_id()
        active_page_index = 0
        for i, p in enumerate(pages):
            if p.get("id") == active_page_id:
                active_page_index = i
                break
        cards = []
        for c in self._store.get_cards(active_page_id):
            cards.append(
                {
                    "key": c.get("id") or "",
                    "shortcut": c.get("shortcut") or "",
                    "label": c.get("label") or "Untitled",
                    "count": int(c.get("count") or 0),
                    "enabled": bool(c.get("enabled", True)),
                    "placeholder": bool(c.get("placeholder", False)),
                }
            )
        return {
            "enabled": snap["enabled"],
            "whatsNewSeen": snap.get("whats_new_seen", ""),
            "status": message,
            "statusTs": status.get("ts") or 0,
            "revision": self._store.revision(),
            "hotkeysRunning": self._worker_alive(),
            "hotkeysStarting": self._worker_starting,
            "pages": pages,
            "activePageId": active_page_id,
            "activePageIndex": active_page_index,
            "pageCount": len(pages),
            "cards": cards,
        }

    def dismiss_whats_new(self, version: str) -> None:
        self._store.set_whats_new_seen(str(version))

    def get_key(self, key: str) -> dict:
        """Full list body for one shortcut (lazy-loaded by the editor)."""
        key = str(key or "").strip()
        item = self._store.get_shortcut(key)
        if not item:
            return {
                "ok": False,
                "key": "",
                "label": "",
                "shortcut": "",
                "lines": [],
                "count": 0,
                "enabled": False,
            }
        lines = list(item.get("lines") or [])
        return {
            "ok": True,
            "key": key,
            "shortcut": item.get("shortcut") or "",
            "label": item.get("label") or "Untitled",
            "lines": lines,
            "count": len(lines),
            "enabled": bool(item.get("enabled", True)),
        }

    def poll(self) -> dict:
        status = read_status()
        try:
            rev = self._store.path.stat().st_mtime
        except OSError:
            rev = 0
        enabled = True
        try:
            enabled = self._store.is_enabled()
        except Exception:
            pass
        pastes = []
        alerts = []
        with self._paste_lock:
            try:
                pastes = take_paste_events()
                alerts = pending_insertion_alerts()
            except Exception:
                pass
        return {
            "status": status.get("message") or self._last_ui_status,
            "statusTs": status.get("ts") or 0,
            "revision": rev,
            "enabled": enabled,
            "hotkeysRunning": self._worker_alive(),
            "hotkeysStarting": self._worker_starting,
            "paste": status.get("paste") or "",
            "pasteTs": status.get("paste_ts") or 0,
            "pasteKey": status.get("paste_key") or "",
            "pastes": pastes,
            "alerts": alerts,
        }

    def acknowledge_alert(self, alert_id: int) -> None:
        acknowledge_insertion_alert(int(alert_id))

    def quit_app(self) -> None:
        if self._tray is not None:
            self._tray.quit_now()

    def set_enabled(self, enabled: bool) -> dict:
        self._store.set_enabled(bool(enabled))
        if enabled:
            self._last_ui_status = self._current_hotkey_status()
            self._ensure_worker_async()
        else:
            self._last_ui_status = "Hotkeys paused"
        write_status(self._last_ui_status)
        return self.get_state()

    def save_key(self, key: str, label: str, text: str, shortcut: str | None = None) -> dict:
        key = str(key or "").strip()
        if not str(label or "").strip():
            state = self.get_state()
            state["ok"] = False
            state["message"] = "Please enter a list name before saving."
            return state
        lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        try:
            self._store.update_key(key, label=label, lines=lines, shortcut=shortcut)
        except ValueError as exc:
            state = self.get_state()
            state["ok"] = False
            state["message"] = str(exc)
            return state
        self._last_ui_status = f"Saved · {self._store.get_key_shortcut(key)}"
        write_status(self._last_ui_status)
        state = self.get_state()
        detail = self.get_key(key)
        state["activeKey"] = detail
        state["ok"] = True
        return state

    def validate_shortcut(self, key: str, shortcut: str) -> dict:
        key = str(key or "").strip()
        shortcut = str(shortcut or "").strip()
        ok, code, message = self._store.validate_shortcut(shortcut, current_id=key)
        if ok and message.lower().endswith("+tab"):
            return {"ok": False, "code": "invalid", "message": "Tab changes focus in other apps. Choose a different key."}
        return {
            "ok": bool(ok),
            "code": code,
            "message": message,
        }

    def set_key_enabled(self, key: str, enabled: bool) -> dict:
        try:
            self._store.set_key_enabled(key, bool(enabled))
        except ValueError as exc:
            self._last_ui_status = str(exc)
            write_status(self._last_ui_status)
            state = self.get_state()
            state["ok"] = False
            state["message"] = str(exc)
            return state
        state_word = "on" if enabled else "off"
        self._last_ui_status = f"{self._store.get_key_shortcut(key)} · {state_word}"
        write_status(self._last_ui_status)
        state = self.get_state()
        state["ok"] = True
        return state

    def pick_preview(self, key: str) -> dict:
        self._store.reload_if_changed()
        lines = self._store.get_lines(key)
        if not lines:
            return {"ok": False, "text": "", "message": "List is empty"}
        text = random.choice(lines)
        return {"ok": True, "text": text, "message": "Preview pick"}

    def fire_hotkey(self, key: str) -> dict:
        key = str(key or "").strip()
        self._store.reload_if_changed()
        item = self._store.get_shortcut(key)
        if not item:
            return {"ok": False, "text": "", "message": "Unknown key"}
        if not self._store.is_enabled():
            return {"ok": False, "text": "", "message": "App paused (Armed off)"}
        if not self._store.is_key_enabled(key):
            return {"ok": False, "text": "", "message": "Shortcut disabled"}
        lines = [ln for ln in self._store.get_lines(key) if ln.strip()]
        if not lines:
            return {"ok": False, "text": "", "message": "Empty list"}
        text = format_paste_line(random.choice(lines))
        return {"ok": True, "text": text, "message": self._store.get_key_shortcut(key)}

    def set_active_page(self, page_id: str) -> dict:
        self._store.set_active_page(str(page_id or "").strip())
        return self.get_state()

    def move_shortcut(self, shortcut_id: str, target_id: str, after: bool = False) -> dict:
        self._store.move_shortcut(str(shortcut_id), str(target_id), bool(after))
        return self.get_state()

    def create_page(self, title: str = "") -> dict:
        self._store.create_page(title)
        state = self.get_state()
        state["ok"] = True
        return state

    def create_shortcut(self, page_id: str = "") -> dict:
        try:
            item = self._store.create_shortcut(str(page_id or "").strip() or None)
        except ValueError as exc:
            state = self.get_state()
            state["ok"] = False
            state["message"] = str(exc)
            return state
        state = self.get_state()
        state["activeKey"] = self.get_key(item["id"])
        state["ok"] = True
        return state

    def delete_shortcut(self, shortcut_id: str) -> dict:
        self._store.delete_shortcut(str(shortcut_id or "").strip())
        state = self.get_state()
        state["ok"] = True
        return state

    def export_shortcuts(self) -> dict:
        try:
            if self._window is None:
                raise ValueError("The application window is unavailable.")
            selected = self._window.create_file_dialog(webview.FileDialog.SAVE, save_filename="WildKeys-Shortcuts.json", file_types=("JSON files (*.json)",))
            if not selected:
                return {"ok": True, "cancelled": True}
            path = Path(selected if isinstance(selected, str) else selected[0])
            if path.resolve() == self._store.path.resolve():
                raise ValueError("Choose a different file from WildKeys' application data.")
            data = self._store.export_shortcuts()
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            return {"ok": True, "message": f"Exported {len(data['shortcuts'])} shortcuts."}
        except (OSError, ValueError, StoreError) as exc:
            return {"ok": False, "message": str(exc)}

    def import_shortcuts(self) -> dict:
        try:
            if self._window is None:
                raise ValueError("The application window is unavailable.")
            selected = self._window.create_file_dialog(webview.FileDialog.OPEN, file_types=("JSON files (*.json)",))
            if not selected:
                return {"ok": True, "cancelled": True}
            path = Path(selected if isinstance(selected, str) else selected[0])
            data = _strict_json(path.read_text(encoding="utf-8-sig"))
            added, skipped = self._store.import_shortcuts(data)
            state = self.get_state()
            state.update({"ok": True, "message": f"Imported {added} shortcuts." + (f" Skipped {skipped} with existing key combinations." if skipped else "")})
            return state
        except (OSError, ValueError, StoreError, UnicodeError) as exc:
            return {"ok": False, "message": str(exc)}

    def _current_hotkey_status(self) -> str:
        try:
            bindings = self._store.get_bindings()
            shortcuts = [item["shortcut"] for item in bindings.values()]
            return hotkey_status_text(shortcuts)
        except Exception:
            return HOTKEY_STATUS

    def _worker_alive(self) -> bool:
        return self._worker is not None and self._worker.poll() is None

    def _ensure_worker_async(self) -> None:
        if self._worker_alive() or self._worker_starting or self._worker_shutdown:
            return
        self._worker_starting = True
        def start_worker() -> None:
            try:
                self._ensure_worker()
            finally:
                self._worker_starting = False
        threading.Thread(target=start_worker, daemon=True).start()

    def _ensure_worker(self) -> None:
        with self._worker_lock:
            if self._worker_shutdown:
                return
            self._start_worker_locked()

    def _start_worker_locked(self) -> None:
        if self._worker_alive():
            return
        try:
            if STOP_PATH.exists():
                STOP_PATH.unlink()
        except OSError:
            pass

        creationflags = 0
        if sys.platform == "win32":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        try:
            if is_frozen():
                # Same packaged exe, worker entry via --worker
                cmd = [sys.executable, "--worker", "--ui-pid", str(os.getpid())]
            else:
                cmd = [sys.executable, str(WORKER_PATH), "--ui-pid", str(os.getpid())]
            self._worker = subprocess.Popen(
                cmd,
                cwd=str(APP_DIR),
                creationflags=creationflags,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            write_status(self._current_hotkey_status())
        except Exception as exc:
            self._worker = None
            write_status(f"Could not start worker: {exc}")

    def _stop_worker(self) -> None:
        with self._worker_lock:
            self._worker_shutdown = True
            self._stop_worker_locked()

    def _stop_worker_locked(self) -> None:
        try:
            STOP_PATH.parent.mkdir(parents=True, exist_ok=True)
            STOP_PATH.write_text("1", encoding="utf-8")
        except OSError:
            pass

        proc = self._worker
        self._worker = None
        if proc is None:
            return
        try:
            proc.wait(timeout=0.8)
        except Exception:
            try:
                proc.terminate()
            except Exception:
                pass
            try:
                proc.wait(timeout=0.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        try:
            if STOP_PATH.exists():
                STOP_PATH.unlink()
        except OSError:
            pass


class TrayController:
    """System tray: close-to-tray, restore, real quit."""

    def __init__(self, window: webview.Window, api: Api) -> None:
        self.window = window
        self.api = api
        self._icon = None
        self._thread: threading.Thread | None = None
        self._allow_close = False
        self._started = False
        self._start_lock = threading.Lock()

    def start(self) -> None:
        with self._start_lock:
            self._start_locked()

    def _start_locked(self) -> None:
        if self._started:
            return
        if self._thread is not None and self._thread.is_alive():
            return
        try:
            import pystray
            from PIL import Image
        except ImportError:
            return

        try:
            if ICON_PATH.exists():
                image = Image.open(ICON_PATH).convert("RGBA")
                image = image.resize((64, 64), Image.Resampling.LANCZOS)
            else:
                image = Image.new("RGBA", (64, 64), (196, 120, 90, 255))
        except Exception:
            image = Image.new("RGBA", (64, 64), (196, 120, 90, 255))

        menu = pystray.Menu(
            pystray.MenuItem("Open WildKeys", self._on_show, default=True),
            pystray.MenuItem("Quit", self._on_quit),
        )
        self._icon = pystray.Icon("WildKeys", image, "WildKeys", menu)

        ready = threading.Event()
        def setup_icon(icon) -> None:
            icon.visible = True
            self._started = True
            ready.set()

        def run_icon() -> None:
            assert self._icon is not None
            try:
                self._icon.run(setup=setup_icon)
            finally:
                self._started = False

        self._thread = threading.Thread(target=run_icon, daemon=True)
        self._thread.start()
        self._started = ready.wait(2) and self._thread.is_alive()

    def stop(self) -> None:
        if self._icon is not None:
            try:
                self._icon.stop()
            except Exception:
                pass
            self._icon = None
        self._started = False

    def hide_to_tray(self) -> bool:
        if not self._started:
            self.start()
        if not self._started:
            return False
        try:
            self.window.hide()
            return True
        except Exception:
            return False

    def show_window(self) -> None:
        try:
            self.window.show()
        except Exception:
            pass
        try:
            self.window.restore()
        except Exception:
            pass
        try:
            self.window.on_top = True
            self.window.on_top = False
        except Exception:
            pass

    def _on_show(self, _icon=None, _item=None) -> None:
        try:
            self.show_window()
        except Exception:
            pass

    def _on_quit(self, _icon=None, _item=None) -> None:
        self.show_window()
        try:
            self.window.evaluate_js("window.dispatchEvent(new Event('wildkeys-quit-request'))")
        except Exception:
            pass

    def quit_now(self) -> None:
        self._allow_close = True
        self.stop()
        self.api.shutdown()
        try:
            self.window.destroy()
        except Exception:
            try:
                self.window.destroy()
            except Exception:
                pass
            import os

            os._exit(0)

    def handle_closing(self) -> bool:
        if self._allow_close:
            self.stop()
            self.api.shutdown()
            return True
        if not self._started:
            self.start()
        if not self._started:
            return False
        self.hide_to_tray()
        return False


def main() -> int:
    if not UI_PATH.exists():
        print(f"UI missing: {UI_PATH}", file=sys.stderr)
        return 1

    try:
        if STOP_PATH.exists():
            STOP_PATH.unlink()
    except OSError:
        pass

    try:
        api = Api()
    except StoreError as exc:
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, str(exc), "WildKeys — data error", 0x10)
        else:
            print(str(exc), file=sys.stderr)
        return 1
    atexit.register(api.shutdown)

    window = webview.create_window(
        title="WildKeys",
        url=UI_PATH.as_uri(),
        js_api=api,
        width=1200,
        height=720,
        min_size=(860, 600),
        background_color="#E6DED2",
        text_select=True,
        frameless=True,
        easy_drag=False,
    )

    tray = TrayController(window, api)
    stop_show_listener = threading.Event()

    # Private attrs only — pywebview must not walk these when building JS API
    api._window = window
    api._tray = tray

    def on_closing() -> bool:
        return tray.handle_closing()

    window.events.closing += on_closing

    def on_loaded() -> None:
        threading.Thread(target=_listen_for_show_requests, args=(stop_show_listener, tray.show_window), daemon=True).start()
        def _tray_later() -> None:
            time.sleep(0.4)
            try:
                tray.start()
            except Exception:
                pass

        threading.Thread(target=_tray_later, daemon=True).start()
        if api._store.is_enabled():
            api._ensure_worker_async()

    window.events.loaded += on_loaded

    start_kwargs: dict = {"debug": False}
    if ICON_PATH.exists():
        start_kwargs["icon"] = str(ICON_PATH)

    try:
        webview.start(gui="edgechromium", **start_kwargs)
    except Exception:
        webview.start(**start_kwargs)

    stop_show_listener.set()
    tray.stop()
    api.shutdown()
    return 0


if __name__ == "__main__":
    # Packaged builds re-launch this exe with --worker for the hotkey process.
    if "--worker" in sys.argv:
        from single_instance import claim as _claim
        from worker import main as worker_main

        if not _claim("worker"):
            raise SystemExit(0)
        raise SystemExit(worker_main())

    from single_instance import claim as _claim

    if not _claim("ui"):
        try:
            SHOW_PATH.write_text("show", encoding="utf-8")
        except OSError:
            pass
        raise SystemExit(0)
    raise SystemExit(main())
