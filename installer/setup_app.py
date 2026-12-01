"""
WildKeys installer UI — extracts the packaged app and creates shortcuts.
Built as WildKeys-Setup.exe via build.bat.
"""

from __future__ import annotations

import os
import json
import base64
import shutil
import sys
import threading
import traceback
from pathlib import Path

import webview


def _payload_root() -> Path:
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    else:
        # Dev: installer/../dist/WildKeys
        base = Path(__file__).resolve().parent.parent / "dist" / "WildKeys"
        return base
    # Bundled as payload/*
    return base / "payload"


def default_install_dir() -> Path:
    local = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    return local / "Programs" / "WildKeys"


def start_menu_dir() -> Path:
    programs = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    return programs / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def desktop_dir() -> Path:
    return Path.home() / "Desktop"


def create_shortcut(lnk_path: Path, target: Path, workdir: Path, icon: Path, desc: str) -> None:
    try:
        import win32com.client  # type: ignore

        shell = win32com.client.Dispatch("WScript.Shell")
        shortcut = shell.CreateShortCut(str(lnk_path))
        shortcut.Targetpath = str(target)
        shortcut.WorkingDirectory = str(workdir)
        shortcut.IconLocation = str(icon)
        shortcut.Description = desc
        shortcut.save()
        if not lnk_path.is_file():
            raise OSError(f"Shortcut was not created: {lnk_path}")
        return
    except Exception:
        pass

    # Fallback: PowerShell COM via temp script (reliable quoting)
    import subprocess
    import tempfile

    script = (
        "$ErrorActionPreference = 'Stop'\n"
        f"$ws = New-Object -ComObject WScript.Shell\n"
        f"$s = $ws.CreateShortcut({_ps_quote(str(lnk_path))})\n"
        f"$s.TargetPath = {_ps_quote(str(target))}\n"
        f"$s.WorkingDirectory = {_ps_quote(str(workdir))}\n"
        f"$s.IconLocation = {_ps_quote(str(icon))}\n"
        f"$s.Description = {_ps_quote(desc)}\n"
        f"$s.Save()\n"
    )
    with tempfile.NamedTemporaryFile(
        "w", suffix=".ps1", delete=False, encoding="utf-8"
    ) as fh:
        fh.write(script)
        ps1 = fh.name
    try:
        subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                ps1,
            ],
            check=True,
            capture_output=True,
        )
        if not lnk_path.is_file():
            raise OSError(f"Shortcut was not created: {lnk_path}")
    finally:
        try:
            os.unlink(ps1)
        except OSError:
            pass


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def write_uninstall(install_dir: Path, payload: Path) -> None:
    manifest_path = install_dir / "WildKeys-install-files.json"
    files = {p.relative_to(payload).as_posix() for p in payload.rglob("*") if p.is_file()}
    if manifest_path.is_file():
        try:
            previous = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(previous, list):
                files.update(p for p in previous if isinstance(p, str) and p)
        except (OSError, ValueError):
            pass
    manifest_path.write_text(json.dumps(sorted(files), ensure_ascii=True), encoding="utf-8")
    script = install_dir / "Uninstall WildKeys.ps1"
    script.write_text(r'''$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath($PSScriptRoot).TrimEnd('\')
$prefix = $root + '\'
$manifest = Join-Path $root 'WildKeys-install-files.json'
$files = Get-Content -LiteralPath $manifest -Raw | ConvertFrom-Json
$directories = @{}
foreach ($relative in $files) {
    if ([IO.Path]::IsPathRooted($relative)) { throw 'Invalid installation manifest' }
    $path = [IO.Path]::GetFullPath((Join-Path $root $relative))
    if (-not $path.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) { throw 'Invalid installation manifest' }
    $parent = [IO.Path]::GetDirectoryName($path)
    while ($parent -and $parent -ne $root) {
        if (Test-Path -LiteralPath $parent) {
            if ((Get-Item -LiteralPath $parent -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Cannot uninstall through a linked folder' }
        }
        $directories[$parent] = $true
        $parent = [IO.Path]::GetDirectoryName($parent)
    }
    if (Test-Path -LiteralPath $path -PathType Leaf) { Remove-Item -LiteralPath $path -Force }
}
foreach ($dir in ($directories.Keys | Sort-Object Length -Descending)) {
    if ((Test-Path -LiteralPath $dir -PathType Container) -and -not (Get-ChildItem -LiteralPath $dir -Force | Select-Object -First 1)) {
        Remove-Item -LiteralPath $dir -Force
    }
}
Remove-Item -LiteralPath $manifest -Force
''', encoding="utf-8")
    uninst = install_dir / "Uninstall WildKeys.bat"
    uninst.write_text(
        "\r\n".join(
            [
                "@echo off",
                "setlocal",
                'echo Uninstalling WildKeys...',
                'taskkill /IM WildKeys.exe /F >nul 2>&1',
                'timeout /t 1 /nobreak >nul',
                'del /q "%APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\WildKeys.lnk" >nul 2>&1',
                'del /q "%USERPROFILE%\\Desktop\\WildKeys.lnk" >nul 2>&1',
                'powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Uninstall WildKeys.ps1"',
                'if errorlevel 1 (echo Uninstall failed. Remaining files were kept. & pause & exit /b 1)',
                'del /q "%~dp0Uninstall WildKeys.ps1"',
                "echo Done. Your lists in %%LOCALAPPDATA%%\\WildKeys were kept.",
                'echo Other files in the install folder were kept.',
                "pause",
                'del /q "%~f0"',
                "endlocal",
                "",
            ]
        ),
        encoding="utf-8",
    )


class InstallApi:
    def __init__(self) -> None:
        self._busy = False
        self._last_error = ""
        self._window = None

    def window_minimize(self) -> None:
        if self._window is not None:
            self._window.minimize()

    def window_drag_start(self) -> dict:
        if self._window is None:
            return {"x": 0, "y": 0}
        return {"x": int(self._window.x or 0), "y": int(self._window.y or 0)}

    def window_drag_move(self, x: int, y: int) -> None:
        if self._window is not None:
            self._window.move(int(x), int(y))

    def get_defaults(self) -> dict:
        d = default_install_dir()
        return {
            "installDir": str(d),
            "desktopShortcut": True,
            "startMenuShortcut": True,
            "launchAfter": True,
        }

    def browse_folder(self, current: str = "") -> dict:
        """Native folder picker; returns chosen path or empty if cancelled."""
        start = (current or "").strip()
        if not start or not Path(start).exists():
            start = str(default_install_dir().parent)
        try:
            if webview.windows:
                result = webview.windows[0].create_file_dialog(
                    webview.FOLDER_DIALOG,
                    directory=start,
                )
                if result and len(result) > 0:
                    chosen = Path(result[0])
                    # Install into a WildKeys subfolder when a parent is picked
                    if chosen.name.lower() != "wildkeys":
                        chosen = chosen / "WildKeys"
                    return {"ok": True, "path": str(chosen)}
                return {"ok": True, "path": ""}
        except Exception:
            pass
        # Fallback: tkinter
        try:
            import tkinter as tk
            from tkinter import filedialog

            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            path = filedialog.askdirectory(initialdir=start, title="Choose install folder")
            root.destroy()
            if path:
                chosen = Path(path)
                if chosen.name.lower() != "wildkeys":
                    chosen = chosen / "WildKeys"
                return {"ok": True, "path": str(chosen)}
            return {"ok": True, "path": ""}
        except Exception as exc:
            return {"ok": False, "path": "", "message": str(exc)}

    def install(self, install_dir: str, desktop: bool, start_menu: bool, launch: bool) -> dict:
        if self._busy:
            return {"ok": False, "message": "Install already running"}
        self._busy = True
        self._last_error = ""
        try:
            target = Path(install_dir.strip() or str(default_install_dir()))
            src = _payload_root()
            if not src.exists():
                raise FileNotFoundError(f"Installer payload missing:\n{src}")

            exe_src = src / "WildKeys.exe"
            if not exe_src.exists():
                raise FileNotFoundError(f"WildKeys.exe not in payload:\n{src}")

            if target.exists() and any(target.iterdir()):
                if not (target / "WildKeys.exe").is_file() or not (target / "Uninstall WildKeys.bat").is_file():
                    raise ValueError("Choose an empty folder or an existing WildKeys installation folder.")
            if target.resolve() == src.resolve():
                raise ValueError("The installation folder cannot be the installer payload folder.")
            target.mkdir(parents=True, exist_ok=True)

            # Update application files while preserving unrelated existing files.
            for item in src.iterdir():
                dest = target / item.name
                if item.is_dir():
                    shutil.copytree(item, dest, dirs_exist_ok=True)
                else:
                    shutil.copy2(item, dest)

            exe = target / "WildKeys.exe"
            icon = target / "_internal" / "ui" / "logo.ico"
            if not icon.exists():
                icon = target / "ui" / "logo.ico"
            if not icon.exists():
                icon = exe

            write_uninstall(target, src)
            warnings = []

            if start_menu:
                try:
                    sm = start_menu_dir()
                    sm.mkdir(parents=True, exist_ok=True)
                    create_shortcut(sm / "WildKeys.lnk", exe, target, icon, "WildKeys")
                except Exception as exc:
                    warnings.append(f"Start Menu shortcut could not be created: {exc}")

            if desktop:
                try:
                    create_shortcut(desktop_dir() / "WildKeys.lnk", exe, target, icon, "WildKeys")
                except Exception as exc:
                    warnings.append(f"Desktop shortcut could not be created: {exc}")

            if launch:
                try:
                    os.startfile(str(exe))  # type: ignore[attr-defined]
                except Exception as exc:
                    warnings.append(f"WildKeys could not be launched: {exc}")

            return {
                "ok": True,
                "message": f"Installed to:\n{target}" + ("\n\n" + "\n".join(warnings) if warnings else ""),
                "warnings": warnings,
                "installDir": str(target),
            }
        except Exception as exc:
            self._last_error = f"{exc}\n{traceback.format_exc()}"
            if getattr(exc, "winerror", None) == 32 or "winerror 32" in str(exc).lower():
                return {"ok": False, "message": "WildKeys couldn't update a file because it's currently in use. Please close WildKeys, including its system tray icon, and try installing again. If the problem continues, close any other program using the installation folder."}
            return {"ok": False, "message": str(exc)}
        finally:
            self._busy = False

    def quit(self) -> None:
        for w in webview.windows:
            try:
                w.destroy()
            except Exception:
                pass


INSTALL_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Install WildKeys</title>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Outfit:wght@400;500;600;700&display=swap" rel="stylesheet" />
  <style>
    :root {
      --bg: #e6ded2;
      --bg-deep: #d9d0c2;
      --surface: #f0e9df;
      --surface-2: #f7f1e8;
      --ink: #2f2a26;
      --ink-soft: #5c534c;
      --ink-mute: #8a7f74;
      --line: #3a332e;
      --shadow: rgba(196, 183, 166, 0.5);
      --accent: #c4785a;
      --ok: #5d8a6a;
      --danger: #b45a4e;
      --border: 2.5px solid var(--line);
      --font: "Outfit", "Segoe UI", system-ui, sans-serif;
      --ease: cubic-bezier(0.2, 0.8, 0.2, 1);
    }
    * { box-sizing: border-box; }
    html, body {
      margin: 0; height: 100%;
      font-family: var(--font);
      background: var(--bg);
      color: var(--ink);
      overflow: hidden;
      user-select: none;
      -webkit-font-smoothing: antialiased;
    }
    body {
      display: flex;
      flex-direction: column;
      background:
        radial-gradient(1200px 600px at 10% -10%, rgba(196, 120, 90, 0.12), transparent 55%),
        radial-gradient(900px 500px at 100% 0%, rgba(111, 143, 122, 0.10), transparent 50%),
        linear-gradient(165deg, #ebe3d7 0%, #e0d6c8 48%, #d9d0c2 100%);
    }
    button, input { font: inherit; color: inherit; }
    button {
      cursor: pointer;
      border: none;
      background: none;
    }
    .titlebar {
      display: flex; align-items: center; justify-content: space-between;
      height: 52px; flex: 0 0 52px; padding-left: 14px;
      background: rgba(240, 233, 223, 0.72);
      border-bottom: 2px solid rgba(58, 51, 46, 0.12);
    }
    .brand { display: flex; align-items: center; gap: 10px; min-width: 0; }
    .brand img { width: 36px; height: 36px; object-fit: contain; pointer-events: none; }
    .brand-text h1 { margin: 0; font-size: 1.15rem; line-height: 1; }
    .brand-text p { margin: 2px 0 0; color: rgba(58, 51, 46, 0.55); font-size: 0.72rem; font-weight: 500; }
    .win-controls { display: flex; align-items: center; gap: 8px; padding-right: 10px; }
    .win-control {
      width: 28px; height: 28px; padding: 0; display: grid; place-items: center;
      border: 2px solid var(--line); border-radius: 8px; background: var(--surface-2);
      box-shadow: 2px 2px 0 var(--shadow);
    }
    .win-control:hover { background: #ebe3d6; }
    .win-control svg { width: 10px; height: 10px; fill: none; stroke: currentColor; stroke-width: 2; }
    .shell {
      flex: 1;
      min-height: 0;
      display: flex;
      flex-direction: column;
      padding: 20px 22px 16px;
      overflow-y: auto;
    }
    h1 {
      margin: 0 0 4px;
      font-size: 1.35rem;
      font-weight: 700;
      letter-spacing: -0.03em;
      line-height: 1.1;
    }
    .by {
      margin: 0 0 14px;
      color: var(--ink-mute);
      font-size: 0.82rem;
      font-weight: 500;
    }
    .card {
      background: var(--surface);
      border: var(--border);
      box-shadow: 4px 4px 0 var(--shadow);
      border-radius: 14px;
      /* Equal inset above Install folder and below action buttons */
      padding: 16px;
      display: flex;
      flex-direction: column;
      gap: 14px;
      flex-shrink: 0;
    }
    label.field {
      display: flex;
      flex-direction: column;
      gap: 6px;
      font-size: 0.78rem;
      font-weight: 600;
      letter-spacing: -0.01em;
      color: var(--ink-soft);
    }
    .path-row {
      display: flex;
      gap: 8px;
      align-items: stretch;
    }
    .path-row input[type=text] {
      flex: 1;
      min-width: 0;
    }
    input[type=text] {
      font-weight: 500;
      padding: 10px 12px;
      border: var(--border);
      border-radius: 10px;
      background: var(--surface-2);
      color: var(--ink);
      outline: none;
      box-shadow: 2px 2px 0 var(--shadow);
    }
    input[type=text]:focus { border-color: var(--accent); }
    .checks {
      display: flex;
      flex-direction: column;
      gap: 10px;
      margin-top: 2px;
    }
    /* Option row: label + switch only (no pill card around the line) */
    .opt {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      user-select: none;
      cursor: pointer;
      padding: 2px 0;
    }
    .opt-label {
      font-size: 0.9rem;
      font-weight: 500;
      letter-spacing: -0.01em;
      color: var(--ink);
    }
    .opt input {
      position: absolute;
      opacity: 0;
      pointer-events: none;
    }
    /* Switch matches app track/thumb, sits outside any line card */
    .toggle-track {
      width: 42px;
      height: 24px;
      border-radius: 999px;
      border: 2px solid var(--line);
      background: var(--bg-deep);
      position: relative;
      flex-shrink: 0;
      box-shadow: 2px 2px 0 var(--shadow);
      transition: background 0.2s var(--ease), filter 0.15s var(--ease);
    }
    .opt:hover .toggle-track {
      filter: brightness(0.97);
    }
    .opt:active .toggle-track {
      filter: brightness(0.93);
    }
    .toggle-thumb {
      position: absolute;
      top: 2px;
      left: 2px;
      width: 16px;
      height: 16px;
      border-radius: 50%;
      background: var(--surface-2);
      border: 2px solid var(--line);
      transition: transform 0.2s var(--ease), background 0.2s var(--ease);
    }
    .opt input:checked + .toggle-track {
      background: #c9dccf;
    }
    .opt input:checked + .toggle-track .toggle-thumb {
      transform: translateX(18px);
      background: var(--ok);
      border-color: #3d5c46;
    }
    /* Always reserve room so "Installing…" / "Installed to…" fit without
       eating the card's bottom padding */
    .msg {
      display: block;
      min-height: 2.9em;
      font-size: 0.82rem;
      font-weight: 500;
      color: var(--ink-mute);
      white-space: pre-wrap;
      word-break: break-word;
      line-height: 1.35;
      margin-top: 4px;
    }
    .msg:empty { color: transparent; }
    .msg.err { color: var(--danger); }
    .msg.ok { color: var(--ok); }
    .actions {
      display: flex;
      justify-content: flex-end;
      gap: 10px;
      margin-top: 14px;
    }
    .btn {
      border: var(--border);
      border-radius: 10px;
      padding: 10px 16px;
      font-weight: 650;
      font-size: 0.84rem;
      letter-spacing: -0.01em;
      box-shadow: 3px 3px 0 var(--shadow);
      transition: background 0.15s var(--ease), filter 0.15s var(--ease);
      flex: 0 0 auto;
      width: fit-content;
      min-width: fit-content;
      max-width: none;
      white-space: nowrap;
      color: var(--ink);
    }
    .btn:hover:not(:disabled) {
      filter: brightness(0.97);
    }
    .btn:active:not(:disabled) {
      filter: brightness(0.93);
    }
    .btn:disabled {
      opacity: 0.45;
      cursor: default;
      box-shadow: 2px 2px 0 var(--shadow);
      filter: none;
    }
    .btn.ghost {
      background: var(--surface-2);
    }
    .btn.primary {
      background: #d4a08c;
      color: var(--ink);
      transition:
        background 0.15s var(--ease),
        filter 0.15s var(--ease);
    }
    .btn.primary:hover:not(:disabled) {
      background: #c9917a;
      filter: none;
    }
    .btn.browse {
      padding: 10px 14px;
      background: var(--surface-2);
    }
  </style>
</head>
<body>
  <header class="titlebar" id="titlebar">
    <div class="brand">
      <img src="__INSTALLER_LOGO__" alt="" draggable="false" />
      <div class="brand-text"><h1>Install WildKeys</h1><p>by Charlotte Chapdelaine</p></div>
    </div>
    <div class="win-controls" aria-label="Window controls">
      <button type="button" class="win-control" id="winMin" title="Minimize" aria-label="Minimize"><svg viewBox="0 0 10 10" aria-hidden="true"><path d="M1 5h8" /></svg></button>
      <button type="button" class="win-control" id="winClose" title="Close" aria-label="Close"><svg viewBox="0 0 10 10" aria-hidden="true"><path d="M1 1l8 8M9 1L1 9" /></svg></button>
    </div>
  </header>
  <div class="shell">
    <div class="card">
      <label class="field">
        Install folder
        <div class="path-row">
          <input type="text" id="dir" spellcheck="false" />
          <button type="button" class="btn browse" id="browse">Browse…</button>
        </div>
      </label>
      <div class="checks">
        <label class="opt">
          <span class="opt-label">Create a Start Menu shortcut</span>
          <input type="checkbox" id="startMenu" checked />
          <span class="toggle-track"><span class="toggle-thumb"></span></span>
        </label>
        <label class="opt">
          <span class="opt-label">Put a shortcut on the desktop</span>
          <input type="checkbox" id="desktop" checked />
          <span class="toggle-track"><span class="toggle-thumb"></span></span>
        </label>
        <label class="opt">
          <span class="opt-label">Launch WildKeys when it's finished installing</span>
          <input type="checkbox" id="launch" checked />
          <span class="toggle-track"><span class="toggle-thumb"></span></span>
        </label>
      </div>
      <div class="actions">
        <button type="button" class="btn ghost" id="cancel">Cancel</button>
        <button type="button" class="btn primary" id="install">Install</button>
      </div>
      <div class="msg" id="msg" aria-live="polite"></div>
    </div>
  </div>
  <script>
    const $ = (id) => document.getElementById(id);
    const msg = $("msg");
    const installBtn = $("install");
    const cancelBtn = $("cancel");

    function setMsg(text, mode) {
      msg.textContent = text || "";
      msg.className = "msg" + (mode && text ? " " + mode : "");
    }

    function setButtonLabel(btn, label) {
      // Clear any fixed size so the control can reflow to the new caption
      btn.style.width = "";
      btn.style.minWidth = "";
      btn.textContent = label;
      // Force layout so WebView2 measures the new text
      void btn.offsetWidth;
      btn.style.width = "fit-content";
      btn.style.minWidth = "fit-content";
    }

    async function api(method, ...args) {
      for (let i = 0; i < 80; i++) {
        const a = window.pywebview && window.pywebview.api;
        if (a && typeof a[method] === "function") return a[method](...args);
        await new Promise((r) => setTimeout(r, 50));
      }
      throw new Error("Installer bridge not ready");
    }

    async function boot() {
      try {
        const d = await api("get_defaults");
        $("dir").value = d.installDir || "";
        $("desktop").checked = !!d.desktopShortcut;
        $("startMenu").checked = !!d.startMenuShortcut;
        $("launch").checked = !!d.launchAfter;
      } catch (e) {
        setMsg(String(e.message || e), "err");
      }
    }

    $("browse").onclick = async () => {
      try {
        const res = await api("browse_folder", $("dir").value);
        if (res && res.path) {
          $("dir").value = res.path;
        } else if (res && res.ok === false && res.message) {
          setMsg(res.message, "err");
        }
      } catch (e) {
        setMsg(String(e.message || e), "err");
      }
    };

    $("cancel").onclick = () => { api("quit").catch(() => window.close()); };
    $("winClose").onclick = $("cancel").onclick;
    $("winMin").onclick = () => { api("window_minimize").catch(() => {}); };
    let drag = null, dragSequence = 0, moving = false, pendingMove = null;
    const bar = $("titlebar");
    bar.addEventListener("pointerdown", async (e) => {
      if (e.button !== 0 || e.target.closest("button")) return;
      const sequence = ++dragSequence;
      const x = e.screenX, y = e.screenY, pointerId = e.pointerId;
      try {
        const pos = await api("window_drag_start");
        if (sequence !== dragSequence) return;
        drag = {x, y, pointerId, startX: pos.x, startY: pos.y};
      } catch (_) { drag = null; }
    });
    async function flushMove() {
      if (moving || !pendingMove) return;
      moving = true;
      const move = pendingMove;
      pendingMove = null;
      try { await api("window_drag_move", move.x, move.y); } catch (_) {} finally {
        moving = false;
        if (drag && pendingMove) flushMove();
      }
    }
    bar.addEventListener("pointermove", (e) => {
      if (!drag || e.pointerId !== drag.pointerId || !(e.buttons & 1)) return;
      pendingMove = {x: drag.startX + e.screenX - drag.x, y: drag.startY + e.screenY - drag.y};
      flushMove();
    });
    function stopDrag() { dragSequence++; drag = null; pendingMove = null; }
    window.addEventListener("pointerup", stopDrag);
    window.addEventListener("pointercancel", stopDrag);
    window.addEventListener("blur", stopDrag);
    $("install").onclick = async () => {
      installBtn.disabled = true;
      setMsg("Installing…");
      try {
        const res = await api(
          "install",
          $("dir").value,
          $("desktop").checked,
          $("startMenu").checked,
          $("launch").checked
        );
        if (res && res.ok) {
          setMsg(res.message || "Installed.", res.warnings?.length ? "err" : "ok");
          setButtonLabel(installBtn, "Installed");
          setButtonLabel(cancelBtn, "Close");
          installBtn.disabled = true;
        } else {
          setMsg((res && res.message) || "Install failed", "err");
          installBtn.disabled = false;
        }
      } catch (e) {
        setMsg(String(e.message || e), "err");
        installBtn.disabled = false;
      }
    };

    window.addEventListener("pywebviewready", boot);
    boot();
  </script>
</body>
</html>
"""


def main() -> int:
    api = InstallApi()
    # Write HTML next to runtime for file:// load reliability
    if getattr(sys, "frozen", False):
        html_path = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "install.html"
    else:
        html_path = Path(__file__).with_name("install.html")
    icon = None
    for candidate in (
        _payload_root() / "_internal" / "ui" / "logo.ico",
        _payload_root() / "ui" / "logo.ico",
        Path(__file__).resolve().parent.parent / "ui" / "logo.ico",
    ):
        if candidate.exists():
            icon = str(candidate)
            break

    logo_data = "data:image/x-icon;base64," + base64.b64encode(Path(icon).read_bytes()).decode("ascii") if icon else ""
    html_path.write_text(INSTALL_HTML.replace("__INSTALLER_LOGO__", logo_data), encoding="utf-8")

    api._window = webview.create_window(
        "Install WildKeys",
        url=html_path.as_uri(),
        js_api=api,
        width=520,
        height=500,
        resizable=False,
        background_color="#E6DED2",
        text_select=False,
        frameless=True,
        easy_drag=False,
    )
    kwargs = {"gui": "edgechromium", "debug": False}
    if icon:
        kwargs["icon"] = icon
    try:
        webview.start(**kwargs)
    except Exception:
        webview.start(debug=False, icon=icon) if icon else webview.start(debug=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
