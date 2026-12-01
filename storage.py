"""Persistent storage for pages and user-defined hotkey shortcut lists."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from copy import deepcopy
from contextlib import closing
from pathlib import Path
from typing import Any

from paths import data_dir

DATA_PATH = data_dir() / "lists.json"
STATUS_PATH = data_dir() / "status.json"
PASTE_PATH = data_dir() / "paste-events.jsonl"
PASTE_DB = data_dir() / "paste-events.sqlite"


def _strict_json(text: str) -> Any:
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate JSON key: {key}")
            result[key] = value
        return result
    return json.loads(text, object_pairs_hook=unique_pairs)


def _paste_connection() -> sqlite3.Connection:
    db = sqlite3.connect(PASTE_DB, timeout=5)
    db.execute("PRAGMA secure_delete=ON")
    db.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, text TEXT, key TEXT, ts REAL)")
    db.execute("CREATE TABLE IF NOT EXISTS alerts (id INTEGER PRIMARY KEY AUTOINCREMENT, message TEXT NOT NULL)")
    return db


def clear_paste_events() -> None:
    with closing(_paste_connection()) as db, db:
        db.execute("DELETE FROM events")
    if PASTE_PATH.exists():
        PASTE_PATH.write_text("", encoding="utf-8")


def append_paste_event(text: str, key: str, timestamp: float) -> None:
    with closing(_paste_connection()) as db, db:
        db.execute("INSERT INTO events (text, key, ts) VALUES (?, ?, ?)", (text, key, timestamp))


def take_paste_events() -> list[dict[str, Any]]:
    with closing(_paste_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute("SELECT text, key, ts FROM events ORDER BY id").fetchall()
        db.execute("DELETE FROM events")
    return [{"text": text, "key": key, "ts": ts} for text, key, ts in rows]


def append_insertion_alert(message: str) -> None:
    with closing(_paste_connection()) as db, db:
        db.execute("INSERT INTO alerts (message) VALUES (?)", (message,))


def pending_insertion_alerts() -> list[dict[str, Any]]:
    with closing(_paste_connection()) as db:
        rows = db.execute("SELECT id, message FROM alerts ORDER BY id").fetchall()
    return [{"id": row[0], "message": row[1]} for row in rows]


def acknowledge_insertion_alert(alert_id: int) -> None:
    with closing(_paste_connection()) as db, db:
        db.execute("DELETE FROM alerts WHERE id = ?", (alert_id,))

# Legacy fixed keys kept only for migration from older data files.
KEYS = list("qwrtyuidgk")
LEGACY_KEY_MAP = {"e": "d", "o": "g", "p": "k"}

HOTKEY_STATUS = "Hotkeys armed"
PAGE_SIZE = 10

DEFAULT_SHORTCUTS = {k: f"Ctrl+Alt+{k.upper()}" for k in KEYS}

_MOD_ALIASES = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "alt": "alt",
    "option": "alt",
    "shift": "shift",
    "cmd": "cmd",
    "command": "cmd",
    "meta": "cmd",
    "win": "cmd",
    "windows": "cmd",
    "super": "cmd",
}

_MOD_DISPLAY = {
    "ctrl": "Ctrl",
    "alt": "Alt",
    "shift": "Shift",
    "cmd": "Win",
}

_MOD_ORDER = ("ctrl", "alt", "shift", "cmd")

_BASE_ALIASES = {
    "esc": "escape",
    "return": "enter",
    "pgup": "page_up",
    "pageup": "page_up",
    "pgdn": "page_down",
    "pagedown": "page_down",
    "ins": "insert",
    "del": "delete",
    "spacebar": "space",
    "back": "backspace",
}

_SPECIAL_BASES = {
    "space": ("Space", "<space>"),
    "tab": ("Tab", "<tab>"),
    "enter": ("Enter", "<enter>"),
    "escape": ("Esc", "<esc>"),
    "backspace": ("Backspace", "<backspace>"),
    "delete": ("Delete", "<delete>"),
    "insert": ("Insert", "<insert>"),
    "home": ("Home", "<home>"),
    "end": ("End", "<end>"),
    "page_up": ("PgUp", "<page_up>"),
    "page_down": ("PgDn", "<page_down>"),
    "up": ("Up", "<up>"),
    "down": ("Down", "<down>"),
    "left": ("Left", "<left>"),
    "right": ("Right", "<right>"),
}

DEFAULT_LABELS = {
    "q": "Shot type",
    "w": "Camera angle",
    "r": "Lighting",
    "t": "Pose",
    "y": "Background",
    "u": "Art style",
    "i": "Hair",
    "d": "Expression",
    "g": "Wardrobe",
    "k": "Details",
}

DEFAULT_LINES: dict[str, list[str]] = {
    "q": [
        "extreme close-up portrait, eyes and lips filling the frame",
        "tight headshot from collarbones up, centered face",
        "classic portrait head-and-shoulders crop",
    ],
    "w": [
        "eye-level camera, natural neutral perspective",
        "slightly low angle looking up, subtle hero feel",
        "slightly high angle looking down, soft intimate feel",
    ],
    "r": [
        "soft window light from camera left, gentle falloff",
        "Rembrandt lighting with a triangular cheek highlight",
        "butterfly / paramount beauty lighting from above front",
    ],
    "t": [
        "facing camera square, shoulders relaxed",
        "chin slightly down, eyes up toward lens",
        "chin slightly up, confident open posture",
    ],
    "y": [
        "seamless light gray studio backdrop",
        "blurred city bokeh lights at night",
        "misty forest path fading into depth",
    ],
    "u": [
        "photorealistic DSLR portrait, natural skin texture",
        "cinematic still, anamorphic lens character, filmic color",
        "fine-art oil painting portrait, visible brushwork",
    ],
    "i": [
        "long wavy hair cascading over shoulders",
        "straight sleek shoulder-length hair",
        "short textured pixie cut",
    ],
    "d": [
        "soft closed-mouth smile, warm eyes",
        "neutral calm expression, relaxed face",
        "subtle smirk, confident micro-expression",
    ],
    "g": [
        "simple black turtleneck, minimalist elegance",
        "crisp white button-up shirt, collar open",
        "tailored charcoal blazer over a tee",
    ],
    "k": [
        "natural freckles across the nose and cheeks",
        "thin metal-frame glasses",
        "shallow depth of field, creamy bokeh",
    ],
}


def format_paste_line(text: str) -> str:
    cleaned = str(text).rstrip("\r\n").rstrip()
    if cleaned.endswith(","):
        return cleaned + " "
    return cleaned + ", "


def parse_shortcut(shortcut: str) -> tuple[str, str]:
    raw = str(shortcut or "").strip()
    if not raw:
        raise ValueError("Shortcut cannot be empty")

    tokens = [t.strip() for t in raw.split("+") if t.strip()]
    if not tokens:
        raise ValueError("Shortcut cannot be empty")

    mods: set[str] = set()
    base_token: str | None = None

    for token in tokens:
        low = token.lower()
        mod = _MOD_ALIASES.get(low)
        if mod is not None:
            mods.add(mod)
            continue
        if base_token is not None:
            raise ValueError("Use exactly one main key in the shortcut")
        base_token = low

    if base_token is None:
        raise ValueError("Shortcut must include a main key")
    if not mods:
        raise ValueError("Shortcut must include at least one modifier key")

    base_token = _BASE_ALIASES.get(base_token, base_token)

    if len(base_token) == 1 and base_token.isalnum():
        display_key = base_token.upper()
        binding_key = base_token.lower()
    elif base_token.startswith("f") and base_token[1:].isdigit():
        idx = int(base_token[1:])
        if idx < 1 or idx > 24:
            raise ValueError("Function keys must be between F1 and F24")
        display_key = f"F{idx}"
        binding_key = f"<f{idx}>"
    elif base_token in _SPECIAL_BASES:
        display_key, binding_key = _SPECIAL_BASES[base_token]
    else:
        raise ValueError(f"Unsupported key in shortcut: {base_token}")

    ordered_mods = [m for m in _MOD_ORDER if m in mods]
    display = "+".join([_MOD_DISPLAY[m] for m in ordered_mods] + [display_key])
    binding = "+".join([f"<{m}>" for m in ordered_mods] + [binding_key])
    return display, binding


def shortcut_binding(shortcut: str) -> str:
    return parse_shortcut(shortcut)[1]


def hotkey_status_text(shortcuts: list[str] | None = None) -> str:
    if not shortcuts:
        return HOTKEY_STATUS
    shown = shortcuts[:6]
    suffix = "" if len(shortcuts) <= 6 else " …"
    return f"Hotkeys armed · {' · '.join(shown)}{suffix}"


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def _candidate_shortcuts() -> list[str]:
    bases: list[str] = []
    bases.extend([k.upper() for k in KEYS])
    bases.extend([str(n) for n in range(1, 10)])
    bases.append("0")
    bases.extend([chr(c) for c in range(ord("A"), ord("Z") + 1)])
    bases.extend([f"F{i}" for i in range(1, 25)])

    mod_sets = [
        ("Ctrl", "Alt"),
        ("Ctrl", "Shift"),
        ("Alt", "Shift"),
        ("Ctrl", "Alt", "Shift"),
        ("Ctrl", "Cmd"),
    ]

    out: list[str] = []
    seen: set[str] = set()
    for mods in mod_sets:
        for base in bases:
            sc = "+".join([*mods, base])
            if sc in seen:
                continue
            seen.add(sc)
            out.append(sc)
    return out


def _default_shortcuts() -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    page_id = _new_id("page")
    items: dict[str, dict[str, Any]] = {}
    ordered: list[dict[str, Any]] = []
    for idx, k in enumerate(KEYS):
        sid = _new_id("sc")
        label = DEFAULT_LABELS.get(k, k.upper())
        shortcut = DEFAULT_SHORTCUTS.get(k, f"Ctrl+Alt+{k.upper()}")
        items[sid] = {
            "id": sid,
            "label": label,
            "lines": list(DEFAULT_LINES.get(k) or []),
            "enabled": True,
            "shortcut": parse_shortcut(shortcut)[0],
            "placeholder": False,
            "page_id": page_id,
            "order": idx,
        }
        ordered.append({"id": sid})
    pages = [{"id": page_id, "title": "Page 1", "shortcut_ids": [x["id"] for x in ordered]}]
    return pages, items


def _blank_state() -> dict[str, Any]:
    pages, items = _default_shortcuts()
    return {
        "enabled": True,
        "whats_new_seen": "",
        "active_page_id": pages[0]["id"],
        "pages": pages,
        "shortcuts": items,
    }


def write_status(message: str, extra: dict[str, Any] | None = None) -> None:
    payload: dict[str, Any] = {"message": message, "ts": __import__("time").time()}
    if extra:
        payload.update(extra)
    try:
        STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATUS_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(STATUS_PATH)
    except OSError:
        pass


def read_status() -> dict[str, Any]:
    try:
        if STATUS_PATH.exists():
            return json.loads(STATUS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        pass
    return {"message": "Ready", "ts": 0}


class StoreError(Exception):
    """Data could not be read safely; the existing file must be preserved."""


class Store:
    def __init__(self, path: Path = DATA_PATH) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._data = _blank_state()
        self._committed = deepcopy(self._data)
        self._mtime: float = 0.0
        self.load()

    def load(self) -> None:
        with self._lock:
            try:
                contents = self.path.read_text(encoding="utf-8")
            except FileNotFoundError as exc:
                if self._mtime:
                    raise StoreError(f"WildKeys data is missing at {self.path}. No replacement file was created.") from exc
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self._data = _blank_state()
                self._enforce_layout()
                self._write()
                self._mtime = self._file_mtime()
                return
            except (OSError, UnicodeError) as exc:
                raise StoreError(f"Could not read WildKeys data at {self.path}. The file has not been overwritten.\n\n{exc}") from exc
            try:
                raw = _strict_json(contents)
                if not isinstance(raw, dict):
                    raise ValueError("Expected a JSON object")
                self._data = self._normalize(raw)
                self._enforce_layout()
                self._mtime = self._file_mtime()
                self._committed = deepcopy(self._data)
            except (ValueError, TypeError, OSError, AttributeError, KeyError, OverflowError) as exc:
                raise StoreError(f"Could not read WildKeys data at {self.path}. The file has not been overwritten.\n\n{exc}") from exc

    def _is_used_slot(self, item: dict[str, Any]) -> bool:
        return not bool(item.get("placeholder", False))

    def _new_placeholder_slot(self) -> dict[str, Any]:
        sid = _new_id("sc")
        return {
            "id": sid,
            "label": "",
            "lines": [],
            "enabled": False,
            "shortcut": "",
            "placeholder": True,
            "page_id": "",
            "order": 0,
        }

    def _enforce_layout(self) -> None:
        pages = list(self._data.get("pages") or [])
        shortcuts: dict[str, dict[str, Any]] = self._data.setdefault("shortcuts", {})

        ordered_ids: list[str] = []
        seen: set[str] = set()
        for page in pages:
            for sid in page.get("shortcut_ids") or []:
                sid_s = str(sid)
                if sid_s in shortcuts and sid_s not in seen:
                    ordered_ids.append(sid_s)
                    seen.add(sid_s)
        for sid in list(shortcuts.keys()):
            sid_s = str(sid)
            if sid_s not in seen:
                ordered_ids.append(sid_s)
                seen.add(sid_s)

        for sid in ordered_ids:
            item = shortcuts.get(sid)
            if not item:
                continue
            item["placeholder"] = bool(item.get("placeholder", False))

        last_used = -1
        for idx, sid in enumerate(ordered_ids):
            item = shortcuts.get(sid) or {}
            if self._is_used_slot(item):
                last_used = idx

        needed_slots = max(1, last_used + 2)
        pages_needed = max(1, (needed_slots + PAGE_SIZE - 1) // PAGE_SIZE)
        target_slots = pages_needed * PAGE_SIZE

        while len(ordered_ids) < target_slots:
            ph = self._new_placeholder_slot()
            sid = ph["id"]
            shortcuts[sid] = ph
            ordered_ids.append(sid)

        while len(ordered_ids) > target_slots:
            sid = ordered_ids[-1]
            item = shortcuts.get(sid) or {}
            if self._is_used_slot(item):
                break
            ordered_ids.pop()
            shortcuts.pop(sid, None)

        while len(ordered_ids) % PAGE_SIZE != 0:
            ph = self._new_placeholder_slot()
            sid = ph["id"]
            shortcuts[sid] = ph
            ordered_ids.append(sid)

        old_page_meta = [(str(p.get("id") or ""), str(p.get("title") or "").strip()) for p in pages]
        rebuilt_pages: list[dict[str, Any]] = []
        for i in range(0, len(ordered_ids), PAGE_SIZE):
            page_idx = i // PAGE_SIZE
            prev_id = old_page_meta[page_idx][0] if page_idx < len(old_page_meta) else ""
            prev_title = old_page_meta[page_idx][1] if page_idx < len(old_page_meta) else ""
            pid = prev_id or _new_id("page")
            title = prev_title or f"Page {page_idx + 1}"
            chunk = ordered_ids[i : i + PAGE_SIZE]
            for pos, sid in enumerate(chunk):
                item = shortcuts.get(sid)
                if not item:
                    continue
                item["page_id"] = pid
                item["order"] = pos
            rebuilt_pages.append({"id": pid, "title": title, "shortcut_ids": chunk})

        if not rebuilt_pages:
            pid = _new_id("page")
            rebuilt_pages = [{"id": pid, "title": "Page 1", "shortcut_ids": []}]

        self._data["pages"] = rebuilt_pages
        active = str(self._data.get("active_page_id") or "")
        valid_page_ids = {p["id"] for p in rebuilt_pages}
        if active not in valid_page_ids:
            self._data["active_page_id"] = rebuilt_pages[0]["id"]

    def _next_free_shortcut(self, current_id: str = "") -> str:
        used: set[str] = set()
        for sid, item in self._data.get("shortcuts", {}).items():
            if current_id and sid == current_id:
                continue
            display = str(item.get("shortcut") or "").strip()
            if not display:
                continue
            try:
                used.add(shortcut_binding(display))
            except ValueError:
                continue
        for cand in _candidate_shortcuts():
            try:
                disp, bind = parse_shortcut(cand)
            except ValueError:
                continue
            if bind not in used:
                return disp
        raise ValueError("No free shortcut combinations left")

    def reload_if_changed(self) -> bool:
        mtime = self._file_mtime()
        if mtime <= 0:
            return False
        with self._lock:
            if mtime == self._mtime:
                return False
        self.load()
        return True

    def _file_mtime(self) -> float:
        try:
            return self.path.stat().st_mtime
        except OSError:
            return 0.0

    def revision(self) -> float:
        return self._file_mtime()

    def _normalize(self, raw: dict[str, Any]) -> dict[str, Any]:
        self._validate_data(raw)
        if "pages" not in raw or "shortcuts" not in raw:
            return self._migrate_from_legacy(raw)

        base = _blank_state()
        base["enabled"] = bool(raw.get("enabled", True))
        base["whats_new_seen"] = str(raw.get("whats_new_seen") or "")

        pages_raw = raw.get("pages") or []
        shortcuts_raw = raw.get("shortcuts") or {}
        if isinstance(shortcuts_raw, list):
            shortcuts_raw = {str(x.get("id")): x for x in shortcuts_raw if isinstance(x, dict)}

        used_bindings: set[str] = set()
        shortcuts: dict[str, dict[str, Any]] = {}

        for sid, item in (shortcuts_raw.items() if isinstance(shortcuts_raw, dict) else []):
            if not isinstance(item, dict):
                continue
            sid = str(item.get("id") or sid or _new_id("sc"))
            label = str(item.get("label") or "Untitled").strip() or "Untitled"
            lines: list[str] = []
            raw_lines = item.get("lines") or []
            if isinstance(raw_lines, list):
                for line in raw_lines:
                    text = str(line).rstrip("\r\n")
                    if text.strip():
                        lines.append(text)
            enabled = bool(item.get("enabled", True))
            try:
                shortcut_display, binding = parse_shortcut(str(item.get("shortcut") or ""))
                if binding in used_bindings:
                    raise ValueError("duplicate")
            except ValueError:
                shortcut_display = ""
                binding = ""
            if shortcut_display:
                used_bindings.add(binding)
            shortcuts[sid] = {
                "id": sid,
                "label": label,
                "lines": lines,
                "enabled": enabled,
                "shortcut": shortcut_display,
                "placeholder": bool(item.get("placeholder", False)),
                "page_id": str(item.get("page_id") or ""),
                "order": int(item.get("order") or 0),
            }

        pages: list[dict[str, Any]] = []
        for i, page in enumerate(pages_raw if isinstance(pages_raw, list) else []):
            if not isinstance(page, dict):
                continue
            pid = str(page.get("id") or _new_id("page"))
            title = str(page.get("title") or f"Page {i+1}").strip() or f"Page {i+1}"
            ids = [str(x) for x in (page.get("shortcut_ids") or [])]
            valid_ids = [sid for sid in ids if sid in shortcuts]
            for pos, sid in enumerate(valid_ids):
                shortcuts[sid]["page_id"] = pid
                shortcuts[sid]["order"] = pos
            pages.append({"id": pid, "title": title, "shortcut_ids": valid_ids})

        # Put orphans into first page.
        if not pages:
            pages = [{"id": _new_id("page"), "title": "Page 1", "shortcut_ids": []}]
        first_page_id = pages[0]["id"]
        for sid, item in shortcuts.items():
            if not item.get("shortcut") and not bool(item.get("placeholder", False)):
                # give unique fallback shortcut
                for k in KEYS:
                    cand = DEFAULT_SHORTCUTS[k]
                    try:
                        disp, bind = parse_shortcut(cand)
                    except ValueError:
                        continue
                    if bind not in used_bindings:
                        item["shortcut"] = disp
                        used_bindings.add(bind)
                        break
                if not item.get("shortcut"):
                    item["shortcut"] = "Ctrl+Alt+F24"
            pid = str(item.get("page_id") or "")
            if pid not in {p["id"] for p in pages}:
                item["page_id"] = first_page_id
                pages[0]["shortcut_ids"].append(sid)

        active_page = str(raw.get("active_page_id") or pages[0]["id"])
        if active_page not in {p["id"] for p in pages}:
            active_page = pages[0]["id"]

        base["pages"] = pages
        base["shortcuts"] = shortcuts
        base["active_page_id"] = active_page

        snap_raw = raw.get("armed_snapshot")
        if isinstance(snap_raw, dict):
            base["armed_snapshot"] = {
                sid: bool(snap_raw.get(sid, True)) for sid in shortcuts
            }
        return base

    @staticmethod
    def _validate_data(raw: dict[str, Any]) -> None:
        def validate_bool(container: dict[str, Any], key: str) -> None:
            if key in container and not isinstance(container[key], bool):
                raise ValueError(f"{key} must be true or false")

        def validate_item(item: Any) -> None:
            if not isinstance(item, dict):
                raise ValueError("Invalid shortcut entry")
            validate_bool(item, "enabled")
            validate_bool(item, "placeholder")
            if "lines" in item:
                lines = item["lines"]
                if not isinstance(lines, list) or any(not isinstance(line, str) for line in lines):
                    raise ValueError("A shortcut's lines must be a list of text strings")
                if item.get("placeholder", False) and lines:
                    raise ValueError("A supposedly empty slot contains lines")

        validate_bool(raw, "enabled")
        if "armed_snapshot" in raw:
            snapshot = raw["armed_snapshot"]
            if not isinstance(snapshot, dict) or any(not isinstance(value, bool) for value in snapshot.values()):
                raise ValueError("Invalid paused shortcut data")
        if "pages" not in raw and "shortcuts" not in raw:
            keys = raw.get("keys")
            if not isinstance(keys, dict):
                raise ValueError("Invalid legacy shortcut data")
            for item in keys.values():
                validate_item(item)
            return
        pages = raw.get("pages")
        shortcuts = raw.get("shortcuts")
        if not isinstance(pages, list) or not isinstance(shortcuts, (dict, list)):
            raise ValueError("Invalid pages or shortcuts data")
        for page in pages:
            if not isinstance(page, dict) or not isinstance(page.get("shortcut_ids", []), list):
                raise ValueError("Invalid page data")
        entries = shortcuts.items() if isinstance(shortcuts, dict) else enumerate(shortcuts)
        seen_ids: set[str] = set()
        for key, item in entries:
            validate_item(item)
            if isinstance(shortcuts, list) and not item.get("id"):
                raise ValueError("A shortcut is missing its ID")
            sid = str(item.get("id") or key)
            if sid in seen_ids:
                raise ValueError("Duplicate shortcut ID")
            seen_ids.add(sid)
        if "armed_snapshot" in raw and not isinstance(raw["armed_snapshot"], dict):
            raise ValueError("Invalid paused shortcut data")

    def _migrate_from_legacy(self, raw: dict[str, Any]) -> dict[str, Any]:
        data = _blank_state()
        data["enabled"] = bool(raw.get("enabled", True))

        keys_raw = raw.get("keys") or {}
        for old, new in LEGACY_KEY_MAP.items():
            if old in keys_raw and new not in keys_raw:
                keys_raw[new] = keys_raw[old]

        page = data["pages"][0]
        ids = list(page["shortcut_ids"])
        by_legacy = {k: ids[i] for i, k in enumerate(KEYS) if i < len(ids)}

        used: set[str] = set()
        for k in KEYS:
            sid = by_legacy[k]
            item = keys_raw.get(k) or {}
            label = str(item.get("label") or DEFAULT_LABELS.get(k, k.upper())).strip() or k.upper()
            lines_raw = item.get("lines") or []
            lines = [str(x).rstrip("\r\n") for x in lines_raw if str(x).strip()]
            enabled = bool(item.get("enabled", True))
            preferred = str(item.get("shortcut") or DEFAULT_SHORTCUTS[k])
            try:
                display, binding = parse_shortcut(preferred)
                if binding in used:
                    raise ValueError("duplicate")
            except ValueError:
                display, binding = parse_shortcut(DEFAULT_SHORTCUTS[k])
            used.add(binding)
            data["shortcuts"][sid].update(
                {
                    "label": label,
                    "lines": lines,
                    "enabled": enabled,
                    "shortcut": display,
                    "placeholder": False,
                    "order": KEYS.index(k),
                }
            )

        legacy_snap = raw.get("armed_snapshot")
        if isinstance(legacy_snap, dict):
            out: dict[str, bool] = {}
            for k in KEYS:
                sid = by_legacy[k]
                out[sid] = bool(legacy_snap.get(k, True))
            data["armed_snapshot"] = out
        return data

    def _write(self) -> None:
        try:
            self._write_data()
        except Exception:
            self._data = deepcopy(self._committed)
            raise
        self._committed = deepcopy(self._data)

    def _write_data(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self._mtime:
            try:
                current_mtime = self.path.stat().st_mtime
                raw = _strict_json(self.path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("Expected a JSON object")
                self._validate_data(raw)
                if current_mtime != self._mtime:
                    raise ValueError("The data file changed since it was loaded")
            except (ValueError, OSError, UnicodeError) as exc:
                raise StoreError(f"Could not safely save WildKeys data at {self.path}. The existing file has not been overwritten.\n\n{exc}") from exc
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(self.path)
        self._mtime = self._file_mtime()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return deepcopy(self._data)

    def export_shortcuts(self) -> dict[str, Any]:
        with self._lock:
            self.reload_if_changed()
            snapshot = self._data.get("armed_snapshot", {})
            entries = []
            for page in self._data.get("pages", []):
                for sid in page.get("shortcut_ids", []):
                    item = self._data["shortcuts"].get(sid)
                    if not item or item.get("placeholder", False):
                        continue
                    entries.append({
                        "label": item["label"], "shortcut": item["shortcut"],
                        "lines": list(item.get("lines") or []),
                        "enabled": bool(snapshot.get(sid, item.get("enabled", True))),
                    })
            return {"format": "wildkeys-shortcuts", "version": 1, "shortcuts": entries}

    def import_shortcuts(self, raw: Any) -> tuple[int, int]:
        if not isinstance(raw, dict) or raw.get("format") != "wildkeys-shortcuts" or raw.get("version") != 1 or not isinstance(raw.get("shortcuts"), list):
            raise ValueError("This is not a valid WildKeys shortcuts export.")
        entries = []
        for entry in raw["shortcuts"]:
            if not isinstance(entry, dict) or not isinstance(entry.get("label"), str) or not entry["label"].strip() or not isinstance(entry.get("shortcut"), str) or not isinstance(entry.get("lines"), list) or any(not isinstance(line, str) for line in entry["lines"]) or not isinstance(entry.get("enabled"), bool):
                raise ValueError("The export contains an invalid shortcut. No shortcuts were imported.")
            display, binding = parse_shortcut(entry["shortcut"])
            entries.append((entry, display, binding))
        with self._lock:
            self.reload_if_changed()
            used = {shortcut_binding(item["shortcut"]) for item in self._data["shortcuts"].values() if not item.get("placeholder", False) and item.get("shortcut")}
            additions = []
            skipped = 0
            for entry, display, binding in entries:
                if binding in used:
                    skipped += 1
                    continue
                used.add(binding)
                additions.append((entry, display))
            if not additions:
                return 0, skipped
            pages = self._data["pages"]
            slots = [sid for page in pages for sid in page["shortcut_ids"] if self._data["shortcuts"][sid].get("placeholder", False)]
            for entry, display in additions:
                sid = slots.pop(0) if slots else _new_id("sc")
                if sid not in self._data["shortcuts"]:
                    pages[-1]["shortcut_ids"].append(sid)
                enabled = entry["enabled"]
                self._data["shortcuts"][sid] = {"id": sid, "label": entry["label"].strip(), "shortcut": display, "lines": list(entry["lines"]), "enabled": enabled if self._data.get("enabled", True) else False, "placeholder": False, "page_id": "", "order": 0}
                if not self._data.get("enabled", True):
                    self._data.setdefault("armed_snapshot", {})[sid] = enabled
            self._enforce_layout()
            self._write()
            return len(additions), skipped

    def is_enabled(self) -> bool:
        with self._lock:
            return bool(self._data.get("enabled", True))

    def set_whats_new_seen(self, version: str) -> None:
        with self._lock:
            self.reload_if_changed()
            self._data["whats_new_seen"] = version
            self._write()

    def set_enabled(self, enabled: bool) -> dict[str, Any]:
        enabled = bool(enabled)
        with self._lock:
            currently = bool(self._data.get("enabled", True))
            ids = list(self._data.get("shortcuts", {}).keys())
            if not enabled and currently:
                self._data["armed_snapshot"] = {
                    sid: bool(self._data["shortcuts"][sid].get("enabled", True)) for sid in ids
                }
                for sid in ids:
                    self._data["shortcuts"][sid]["enabled"] = False
            elif enabled and not currently:
                snap = self._data.get("armed_snapshot")
                if isinstance(snap, dict):
                    for sid in ids:
                        self._data["shortcuts"][sid]["enabled"] = bool(snap.get(sid, True))
                self._data.pop("armed_snapshot", None)
            self._data["enabled"] = enabled
            self._write()
            return deepcopy(self._data)

    def list_pages(self) -> list[dict[str, Any]]:
        with self._lock:
            pages = []
            for p in self._data.get("pages", []):
                used_count = 0
                for sid in p.get("shortcut_ids", []):
                    item = self._data.get("shortcuts", {}).get(sid) or {}
                    if not bool(item.get("placeholder", False)):
                        used_count += 1
                pages.append(
                    {
                        "id": p["id"],
                        "title": p["title"],
                        "count": len(p.get("shortcut_ids", [])),
                        "used": used_count,
                    }
                )
            return pages

    def get_active_page_id(self) -> str:
        with self._lock:
            return str(self._data.get("active_page_id") or self._data["pages"][0]["id"])

    def set_active_page(self, page_id: str) -> None:
        with self._lock:
            ids = {p["id"] for p in self._data.get("pages", [])}
            if page_id in ids:
                self._data["active_page_id"] = page_id
                self._write()

    def move_shortcut(self, shortcut_id: str, target_id: str, after: bool = False) -> None:
        with self._lock:
            pages = self._data.get("pages", [])
            ids = [sid for page in pages for sid in page.get("shortcut_ids", [])]
            source = self._data.get("shortcuts", {}).get(shortcut_id)
            if not source or source.get("placeholder") or shortcut_id not in ids or target_id not in ids:
                raise ValueError("The shortcut or destination is no longer available")
            if shortcut_id == target_id:
                return
            ids.remove(shortcut_id)
            index = ids.index(target_id) + (1 if after else 0)
            ids.insert(index, shortcut_id)
            for offset, page in enumerate(pages):
                page["shortcut_ids"] = ids[offset * PAGE_SIZE:(offset + 1) * PAGE_SIZE]
            self._enforce_layout()
            self._write()

    def create_page(self, title: str | None = None) -> dict[str, Any]:
        with self._lock:
            page_no = len(self._data.get("pages", [])) + 1
            for _ in range(PAGE_SIZE):
                ph = self._new_placeholder_slot()
                self._data["shortcuts"][ph["id"]] = ph
            self._enforce_layout()
            pages = self._data.get("pages", [])
            if pages:
                last = pages[-1]
                last["title"] = str(title or "").strip() or f"Page {page_no}"
                self._data["active_page_id"] = last["id"]
            self._write()
            return deepcopy(self._data["pages"][-1])

    def get_cards(self, page_id: str) -> list[dict[str, Any]]:
        with self._lock:
            page = next((p for p in self._data.get("pages", []) if p["id"] == page_id), None)
            if not page:
                return []
            cards: list[dict[str, Any]] = []
            for sid in page.get("shortcut_ids", []):
                item = self._data["shortcuts"].get(sid)
                if not item:
                    continue
                lines = item.get("lines") or []
                cards.append(
                    {
                        "id": sid,
                        "shortcut": str(item.get("shortcut") or ""),
                        "label": str(item.get("label") or "Untitled"),
                        "count": len(lines),
                        "enabled": bool(item.get("enabled", True)),
                        "placeholder": bool(item.get("placeholder", False)),
                    }
                )
            return cards

    def create_shortcut(self, page_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            # Legacy endpoint kept for compatibility; slots are now auto-managed.
            pid = page_id or self.get_active_page_id()
            page = next((p for p in self._data.get("pages", []) if p["id"] == pid), None)
            if not page:
                raise ValueError("Unknown page")
            first = page.get("shortcut_ids", [""])[0]
            item = self._data.get("shortcuts", {}).get(first)
            if not item:
                raise ValueError("Unknown slot")
            self._write()
            return deepcopy(item)

    def delete_shortcut(self, shortcut_id: str) -> None:
        with self._lock:
            item = self._data.get("shortcuts", {}).get(shortcut_id)
            if not item:
                return
            if item.get("placeholder", False):
                return
            for page in self._data.get("pages", []):
                page["shortcut_ids"] = [sid for sid in page.get("shortcut_ids", []) if sid != shortcut_id]
            self._data["shortcuts"].pop(shortcut_id, None)
            self._data.get("armed_snapshot", {}).pop(shortcut_id, None)
            self._enforce_layout()
            self._write()

    def get_shortcut(self, shortcut_id: str) -> dict[str, Any] | None:
        with self._lock:
            item = self._data.get("shortcuts", {}).get(shortcut_id)
            if not item:
                return None
            out = deepcopy(item)
            out["count"] = len(out.get("lines") or [])
            return out

    def get_lines(self, shortcut_id: str) -> list[str]:
        with self._lock:
            item = self._data.get("shortcuts", {}).get(shortcut_id)
            if not item:
                return []
            return list(item.get("lines") or [])

    def is_key_enabled(self, shortcut_id: str) -> bool:
        with self._lock:
            item = self._data.get("shortcuts", {}).get(shortcut_id) or {}
            return bool(item.get("enabled", True))

    def set_key_enabled(self, shortcut_id: str, enabled: bool) -> dict[str, Any]:
        with self._lock:
            if shortcut_id not in self._data.get("shortcuts", {}):
                raise ValueError("Unknown shortcut")
            if enabled and not bool(self._data.get("enabled", True)):
                raise ValueError("Turn Armed on before enabling a shortcut")
            self._data["shortcuts"][shortcut_id]["enabled"] = bool(enabled)
            self._write()
            return deepcopy(self._data)

    def get_key_shortcut(self, shortcut_id: str) -> str:
        with self._lock:
            item = self._data.get("shortcuts", {}).get(shortcut_id)
            if not item:
                raise ValueError("Unknown shortcut")
            return str(item.get("shortcut") or "")

    def get_bindings(self) -> dict[str, dict[str, str]]:
        out: dict[str, dict[str, str]] = {}
        with self._lock:
            for sid, item in self._data.get("shortcuts", {}).items():
                if bool(item.get("placeholder", False)):
                    continue
                disp = str(item.get("shortcut") or "")
                if not disp:
                    continue
                out[sid] = {"shortcut": disp, "binding": shortcut_binding(disp)}
        return out

    def validate_shortcut(self, shortcut: str, current_id: str = "") -> tuple[bool, str, str]:
        try:
            display, binding = parse_shortcut(shortcut)
        except ValueError as exc:
            return False, "invalid", str(exc)

        with self._lock:
            for sid, item in self._data.get("shortcuts", {}).items():
                if current_id and sid == current_id:
                    continue
                if bool(item.get("placeholder", False)):
                    continue
                other_display = str(item.get("shortcut") or "").strip()
                if not other_display:
                    continue
                try:
                    if shortcut_binding(other_display) == binding:
                        return False, "duplicate", "This shortcut has already been assigned."
                except ValueError:
                    continue
        return True, "ok", display

    def update_key(
        self,
        shortcut_id: str,
        *,
        label: str | None = None,
        lines: list[str] | None = None,
        enabled: bool | None = None,
        shortcut: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            item = self._data.get("shortcuts", {}).get(shortcut_id)
            if not item:
                raise ValueError("Unknown shortcut")
            item = deepcopy(item)
            if label is not None:
                cleaned = str(label).strip()
                if not cleaned:
                    raise ValueError("List name cannot be empty")
                item["label"] = cleaned
            if lines is not None:
                item["lines"] = [str(line).rstrip("\r\n") for line in lines if str(line).strip()]
            if enabled is not None:
                item["enabled"] = bool(enabled)
            if shortcut is not None:
                wanted = str(shortcut or "").strip()
                if wanted:
                    display, binding = parse_shortcut(wanted)
                else:
                    display = self._next_free_shortcut(current_id=shortcut_id)
                    binding = shortcut_binding(display)
                for other_id, other_item in self._data.get("shortcuts", {}).items():
                    if other_id == shortcut_id:
                        continue
                    other_display = str(other_item.get("shortcut") or "")
                    if other_display and shortcut_binding(other_display) == binding:
                        raise ValueError(
                            f"Shortcut already used by {other_display} ({other_item.get('label')})"
                        )
                item["shortcut"] = display
            if not str(item.get("shortcut") or "").strip():
                item["shortcut"] = self._next_free_shortcut(current_id=shortcut_id)
            if item.get("placeholder", False):
                desired_enabled = True if enabled is None else bool(enabled)
                if not self._data.get("enabled", True):
                    self._data.setdefault("armed_snapshot", {})[shortcut_id] = desired_enabled
                    item["enabled"] = False
                else:
                    item["enabled"] = desired_enabled
            item["placeholder"] = False
            self._data["shortcuts"][shortcut_id] = item
            self._enforce_layout()
            self._write()
            return deepcopy(self._data)

