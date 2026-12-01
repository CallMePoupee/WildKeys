"""Global hotkeys and random line paste (runs in worker process only)."""

from __future__ import annotations

import random
import queue
import sys
import threading
import time
from typing import Callable

import pyperclip
from pynput.keyboard import Controller, GlobalHotKeys, Key
from pynput import keyboard, mouse

from storage import Store, append_insertion_alert, append_paste_event, format_paste_line, hotkey_status_text, write_status

StatusCallback = Callable[[str], None]


def _foreground_window() -> int | None:
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        return user32.GetForegroundWindow() or None
    except Exception:
        return None


def _win_send_text(text: str) -> str:
    """Send Unicode keystrokes without touching any clipboard format."""
    try:
        import ctypes
        from ctypes import wintypes

        class KeyboardInput(ctypes.Structure):
            _fields_ = [("vk", wintypes.WORD), ("scan", wintypes.WORD),
                        ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                        ("extra", ctypes.c_size_t)]

        class MouseInput(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                        ("data", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]

        class HardwareInput(ctypes.Structure):
            _fields_ = [("message", wintypes.DWORD), ("param_l", wintypes.WORD),
                        ("param_h", wintypes.WORD)]

        class InputUnion(ctypes.Union):
            _fields_ = [("ki", KeyboardInput), ("mi", MouseInput), ("hi", HardwareInput)]

        class Input(ctypes.Structure):
            _anonymous_ = ("value",)
            _fields_ = [("type", wintypes.DWORD), ("value", InputUnion)]

        user32 = ctypes.windll.user32
        user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(Input), ctypes.c_int]
        user32.SendInput.restype = wintypes.UINT
        events = []
        for vk in (0x11, 0x12, 0x10, 0x5B, 0x5C):
            events.append(Input(type=1, ki=KeyboardInput(vk, 0, 0x0002, 0, 0)))
        encoded = text.encode("utf-16-le", errors="surrogatepass")
        for i in range(0, len(encoded), 2):
            unit = int.from_bytes(encoded[i:i + 2], "little")
            events.append(Input(type=1, ki=KeyboardInput(0, unit, 0x0004, 0, 0)))
            events.append(Input(type=1, ki=KeyboardInput(0, unit, 0x0004 | 0x0002, 0, 0)))
        inputs = (Input * len(events))(*events)
        sent = user32.SendInput(len(events), inputs, ctypes.sizeof(Input))
        return "complete" if sent == len(events) else ("partial" if sent > 5 else "failed")
    except Exception:
        return "failed"


def _clipboard_sequence() -> int | None:
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        return int(ctypes.windll.user32.GetClipboardSequenceNumber())
    except Exception:
        return None


def _win_send_ctrl_v() -> bool:
    """Send Ctrl+V via Win32 keybd_event (more reliable than pynput into many apps)."""
    try:
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        KEYEVENTF_KEYUP = 0x0002
        VK_CONTROL = 0x11
        VK_V = 0x56
        # Ensure modifiers from the hotkey chord are released first
        for vk in (0x11, 0x12, 0x10):  # Ctrl, Alt, Shift
            user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
        time.sleep(0.02)
        user32.keybd_event(VK_CONTROL, 0, 0, 0)
        user32.keybd_event(VK_V, 0, 0, 0)
        user32.keybd_event(VK_V, 0, KEYEVENTF_KEYUP, 0)
        user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)
        return True
    except Exception:
        return False


def _is_wildkeys_foreground(ui_pid: int) -> bool:
    """True when the WildKeys window is focused (in-app testing)."""
    if sys.platform != "win32" or not ui_pid:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        pid = ctypes.c_ulong()
        if not user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)):
            return False
        return pid.value == ui_pid
    except Exception:
        return False


class HotkeyEngine:
    """Listens for configured global shortcuts and pastes a random line."""

    def __init__(
        self,
        store: Store,
        on_status: StatusCallback | None = None,
        ui_pid: int = 0,
    ) -> None:
        self.store = store
        self.on_status = on_status
        self._ui_pid = ui_pid
        self._controller = Controller()
        self._listener: GlobalHotKeys | None = None
        self._lock = threading.Lock()
        self._queue: queue.Queue = queue.Queue()
        self._queue_thread: threading.Thread | None = None
        self._focus_generation = 0
        self._focus_keyboard = None
        self._focus_mouse = None
        self._pressed_mods: set[str] = set()
        self._binding_generation = 0
        self._running = False
        self._bindings_sig: tuple[tuple[str, str], ...] = ()
        self._clipboard_lock = threading.Lock()
        self._clipboard_generation = 0
        self._clipboard_original: str | None = None
        self._clipboard_text: str | None = None
        self._clipboard_sequence: int | None = None

    def _signature(self, bindings: dict[str, dict[str, str]]) -> tuple[tuple[str, str], ...]:
        return tuple(sorted((sid, data.get("binding") or "") for sid, data in bindings.items()))

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            self._queue = queue.Queue()
            self._running = True
            self._queue_thread = threading.Thread(target=self._run_queue, args=(self._queue,), daemon=True)
            self._queue_thread.start()
            self._focus_keyboard = keyboard.Listener(on_press=self._on_focus_key, on_release=self._on_focus_release)
            self._focus_mouse = mouse.Listener(on_click=self._on_focus_click)
            self._focus_keyboard.start()
            self._focus_mouse.start()
            bindings = self.store.get_bindings()
            self._binding_generation += 1
            generation = self._binding_generation
            mapping = {
                data["binding"]: self._make_handler(shortcut_id, generation)
                for shortcut_id, data in bindings.items()
            }
            self._bindings_sig = self._signature(bindings)
            if mapping:
                self._listener = GlobalHotKeys(mapping)
                self._listener.daemon = True
                self._listener.start()
            else:
                self._listener = None
            shortcuts = [data["shortcut"] for data in bindings.values()]
            self._notify(hotkey_status_text(shortcuts))

    def refresh_bindings(self) -> None:
        with self._lock:
            if not self._running:
                return
            bindings = self.store.get_bindings()
            sig = self._signature(bindings)
            if sig == self._bindings_sig:
                return
            old = self._listener
            generation = self._binding_generation + 1
            mapping = {
                data["binding"]: self._make_handler(shortcut_id, generation)
                for shortcut_id, data in bindings.items()
            }
            listener = None
            if mapping:
                listener = GlobalHotKeys(mapping)
                listener.daemon = True
                listener.start()
            self._listener = listener
            self._bindings_sig = sig
            self._binding_generation = generation
        if old is not None:
            try:
                old.stop()
            except Exception:
                pass
        shortcuts = [data["shortcut"] for data in bindings.values()]
        self._notify(hotkey_status_text(shortcuts))

    def stop(self) -> None:
        with self._lock:
            listener = self._listener
            self._listener = None
            self._running = False
            self._binding_generation += 1
            self._queue.put(None)
            focus_keyboard, focus_mouse = self._focus_keyboard, self._focus_mouse
            self._focus_keyboard = self._focus_mouse = None
            self._bindings_sig = ()
        if listener is not None:
            try:
                listener.stop()
            except Exception:
                pass
        for focus_listener in (focus_keyboard, focus_mouse):
            if focus_listener is not None:
                focus_listener.stop()
        self._notify("Hotkeys paused")

    def is_running(self) -> bool:
        return self._running

    @staticmethod
    def _modifier(key) -> str | None:
        for name, keys in (("ctrl", (Key.ctrl, Key.ctrl_l, Key.ctrl_r)),
                           ("alt", (Key.alt, Key.alt_l, Key.alt_r)),
                           ("shift", (Key.shift, Key.shift_l, Key.shift_r)),
                           ("cmd", (Key.cmd, Key.cmd_l, Key.cmd_r))):
            if key in keys:
                return name
        return None

    def _on_focus_key(self, key) -> None:
        mod = self._modifier(key)
        if mod:
            self._pressed_mods.add(mod)
        elif key == Key.tab:
            self._focus_generation += 1

    def _on_focus_release(self, key) -> None:
        mod = self._modifier(key)
        if mod:
            self._pressed_mods.discard(mod)

    def _on_focus_click(self, _x, _y, _button, pressed) -> None:
        if pressed:
            self._focus_generation += 1

    def _make_handler(self, key: str, generation: int | None = None) -> Callable[[], None]:
        def handler() -> None:
            if generation is not None and generation != self._binding_generation:
                return
            self._queue.put((key, _foreground_window(), self._focus_generation, time.time()))

        return handler

    def _run_queue(self, work: queue.Queue) -> None:
        while True:
            entry = work.get()
            if entry is None:
                return
            if not self._running or work is not self._queue:
                continue
            try:
                self._fire(*entry)
            except Exception as exc:
                self._notify(f"Hotkey error: {exc}")
            # Allow the UI to consume in-app events before the next one.
            time.sleep(0.25)

    def _fire(self, key: str, target: int | None = None, focus_generation: int | None = None, triggered_at: float | None = None) -> None:
        if sys.platform == "win32" and target is None:
            self._notify("Shortcut ignored · target window unavailable")
            return
        if (target is not None and _foreground_window() != target) or (focus_generation is not None and focus_generation != self._focus_generation):
            self._notify("Shortcut ignored · target window changed")
            return
        self.store.reload_if_changed()
        shortcut = self.store.get_key_shortcut(key)

        if shortcut.lower().endswith("+tab"):
            self._notify(f"{shortcut} · Tab shortcuts cannot be inserted safely; choose another key")
            return

        if not self.store.is_enabled():
            self._notify(f"{shortcut} ignored · app paused")
            return

        if not self.store.is_key_enabled(key):
            self._notify(f"{shortcut} ignored · shortcut off")
            return

        lines = [ln for ln in self.store.get_lines(key) if ln.strip()]
        if not lines:
            self._notify(f"{shortcut} · empty list")
            return

        text = format_paste_line(random.choice(lines))
        preview = text if len(text) <= 48 else text[:45] + "…"
        if _is_wildkeys_foreground(self._ui_pid):
            append_paste_event(text, key, triggered_at or time.time())
            self._notify(
                f"{shortcut} → {preview}",
                extra={"paste": text, "paste_ts": triggered_at or time.time(), "paste_key": key},
            )
        else:
            time.sleep(0.25)
            if (target is not None and _foreground_window() != target) or (focus_generation is not None and focus_generation != self._focus_generation):
                self._notify("Shortcut ignored · target window changed")
                return
            result = self._paste_text(text)
            if result == "complete":
                self._notify(f"{shortcut} → {preview}")
            elif result == "partial":
                self._notify(f"{shortcut} · insertion incomplete; check the target text")
            else:
                self._notify(f"{shortcut} · insertion failed")

    def _paste_text(self, text: str) -> str:
        """Insert text without using the Windows clipboard."""
        if sys.platform == "win32":
            return _win_send_text(text)
        try:
            with self._clipboard_lock:
                try:
                    current = pyperclip.paste()
                except Exception:
                    current = None
                sequence = _clipboard_sequence()
                still_ours = (self._clipboard_text is not None and current == self._clipboard_text
                              and (sequence is None or sequence == self._clipboard_sequence))
                if not still_ours:
                    self._clipboard_original = current
                pyperclip.copy(text)
                self._clipboard_generation += 1
                generation = self._clipboard_generation
                self._clipboard_text = text
                self._clipboard_sequence = _clipboard_sequence()
            time.sleep(0.06)

            if sys.platform == "win32":
                ok = _win_send_ctrl_v()
            else:
                ok = False

            if not ok:
                # Fallback: pynput
                try:
                    kb = self._controller
                    for k in (Key.ctrl, Key.alt, Key.shift):
                        try:
                            kb.release(k)
                        except Exception:
                            pass
                    time.sleep(0.02)
                    kb.press(Key.ctrl)
                    kb.press("v")
                    kb.release("v")
                    kb.release(Key.ctrl)
                    ok = True
                except Exception:
                    ok = False

            def restore() -> None:
                time.sleep(0.9)
                with self._clipboard_lock:
                    if generation != self._clipboard_generation:
                        return
                    try:
                        sequence = _clipboard_sequence()
                        if (self._clipboard_original is not None
                                and pyperclip.paste() == self._clipboard_text
                                and (sequence is None or sequence == self._clipboard_sequence)):
                            pyperclip.copy(self._clipboard_original)
                    except Exception:
                        pass
                    finally:
                        self._clipboard_text = None
                        self._clipboard_original = None
                        self._clipboard_sequence = None

            threading.Thread(target=restore, daemon=True).start()
            return "complete" if ok else "failed"
        except Exception:
            return "failed"

    def _notify(self, message: str, extra: dict | None = None) -> None:
        if "insertion failed" in message or "insertion incomplete" in message:
            try:
                append_insertion_alert(message)
            except Exception:
                pass
        write_status(message, extra=extra)
        if self.on_status:
            try:
                self.on_status(message)
            except Exception:
                pass
