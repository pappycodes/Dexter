# actions/app_registry.py
"""Dynamic .desktop application indexer and fuzzy launcher for CachyOS/Linux."""

from __future__ import annotations

import configparser
import difflib
import os
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

_FIELD_CODE_RE = re.compile(r"\s*%[fFuUdDnNickvm]")

_SEARCH_DIRS = [
    Path.home() / ".local" / "share" / "applications",
    Path("/usr/share/applications"),
    Path("/usr/local/share/applications"),
    Path("/var/lib/flatpak/exports/share/applications"),
    Path.home() / ".local" / "share" / "flatpak" / "exports" / "share" / "applications",
]

# Human-friendly aliases -> preferred search terms or desktop IDs
_HUMAN_ALIASES: Dict[str, List[str]] = {
    "vs code": ["visual studio code", "code", "com.microsoft.VSCode"],
    "vscode": ["visual studio code", "code", "com.microsoft.VSCode"],
    "code": ["visual studio code", "code", "com.microsoft.VSCode"],
    "visual studio": ["visual studio code", "code"],
    "browser": ["brave", "firefox", "chromium", "google chrome"],
    "terminal": ["alacritty", "foot", "kitty", "konsole", "wezterm"],
    "files": ["dolphin", "nautilus", "thunar", "pcmanfm"],
    "file manager": ["dolphin", "nautilus", "thunar", "pcmanfm"],
    "settings": ["ryoku-hub", "systemsettings", "gnome-control-center"],
    "system settings": ["ryoku-hub", "systemsettings", "gnome-control-center"],
    "bluetooth": ["blueman-manager", "blueberry", "overskride"],
    "wi-fi": ["nm-connection-editor", "nmtui"],
    "wifi": ["nm-connection-editor", "nmtui"],
    "audio": ["pwvucontrol", "pavucontrol", "easyeffects"],
    "sound": ["pwvucontrol", "pavucontrol", "easyeffects"],
    "editor": ["nvim", "neovim", "visual studio code", "kate"],
    "music": ["spotify", "elisa", "rhythmbox"],
}


@dataclass
class DesktopApp:
    desktop_id: str
    name: str
    generic_name: str
    keywords: List[str]
    exec_raw: str
    exec_cmd: List[str]
    terminal: bool = False
    path: Path = field(default_factory=Path)

    @property
    def searchable_tokens(self) -> List[str]:
        tokens = [self.name.lower(), self.desktop_id.lower()]
        if self.generic_name:
            tokens.append(self.generic_name.lower())
        tokens.extend(k.lower() for k in self.keywords if k)
        if self.exec_cmd:
            tokens.append(Path(self.exec_cmd[0]).name.lower())
        return tokens


def _clean_exec(exec_line: str) -> List[str]:
    cleaned = _FIELD_CODE_RE.sub("", exec_line).strip()
    try:
        return shlex.split(cleaned)
    except ValueError:
        return cleaned.split()


class AppRegistry:
    """Indexes .desktop files and resolves fuzzy app names to launch commands."""

    def __init__(self) -> None:
        self._apps: Dict[str, DesktopApp] = {}
        self.refresh()

    def refresh(self) -> int:
        """Re-scan all .desktop directories and rebuild the index."""
        apps: Dict[str, DesktopApp] = {}
        for directory in _SEARCH_DIRS:
            if not directory.is_dir():
                continue
            for desktop_file in sorted(directory.glob("*.desktop")):
                app = self._parse_desktop_file(desktop_file)
                if app is not None:
                    # User-local entries override system entries if same ID
                    if app.desktop_id not in apps or str(directory).startswith(str(Path.home())):
                        apps[app.desktop_id] = app
        self._apps = apps
        return len(self._apps)

    @staticmethod
    def _parse_desktop_file(path: Path) -> Optional[DesktopApp]:
        cp = configparser.ConfigParser(interpolation=None, strict=False)
        try:
            cp.read(path, encoding="utf-8")
        except Exception:
            return None

        if "Desktop Entry" not in cp:
            return None
        entry = cp["Desktop Entry"]
        if entry.get("Type", "Application") != "Application":
            return None
        if entry.get("NoDisplay", "false").lower() == "true":
            return None
        if entry.get("Hidden", "false").lower() == "true":
            return None

        name = entry.get("Name", "").strip()
        exec_raw = entry.get("Exec", "").strip()
        if not name or not exec_raw:
            return None

        exec_cmd = _clean_exec(exec_raw)
        if not exec_cmd:
            return None

        generic_name = entry.get("GenericName", "").strip()
        kw_raw = entry.get("Keywords", "")
        keywords = [k.strip() for k in kw_raw.split(";") if k.strip()]
        terminal = entry.get("Terminal", "false").lower() == "true"
        desktop_id = path.stem

        return DesktopApp(
            desktop_id=desktop_id,
            name=name,
            generic_name=generic_name,
            keywords=keywords,
            exec_raw=exec_raw,
            exec_cmd=exec_cmd,
            terminal=terminal,
            path=path,
        )

    @property
    def apps(self) -> List[DesktopApp]:
        return list(self._apps.values())

    def resolve(self, query: str) -> Optional[DesktopApp]:
        """Resolve a human query to the best matching DesktopApp."""
        q = query.strip().lower()
        if not q:
            return None

        # 1. Exact desktop_id or exact Name match
        for app in self._apps.values():
            if app.desktop_id.lower() == q or app.name.lower() == q:
                return app

        # 2. Check human aliases
        if q in _HUMAN_ALIASES:
            for candidate in _HUMAN_ALIASES[q]:
                match = self._best_match(candidate)
                if match is not None:
                    return match

        # 3. Direct fuzzy/substring match
        return self._best_match(q)

    def _best_match(self, q: str) -> Optional[DesktopApp]:
        best_app: Optional[DesktopApp] = None
        best_score = 0.0

        for app in self._apps.values():
            for token in app.searchable_tokens:
                if q == token:
                    return app
                if q in token or token in q:
                    score = 0.85 + (0.1 * (len(q) / max(len(token), 1)))
                else:
                    score = difflib.SequenceMatcher(None, q, token).ratio()
                if score > best_score:
                    best_score = score
                    best_app = app

        return best_app if best_score >= 0.62 else None

    def launch(self, query: str) -> dict:
        """Resolve and launch an application detached from Dexter."""
        app = self.resolve(query)
        if app is None:
            # Fallback: if query is a direct binary in PATH
            binary = shutil.which(query.strip())
            if binary:
                subprocess.Popen(
                    [binary],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return {"ok": True, "app": query, "exec": [binary], "source": "PATH"}
            return {"ok": False, "error": f"No installed application matched '{query}'."}

        cmd = list(app.exec_cmd)
        if app.terminal:
            term = shutil.which("alacritty") or shutil.which("foot") or shutil.which("kitty")
            if term:
                cmd = [term, "-e"] + cmd

        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env=os.environ.copy(),
            )
            return {
                "ok": True,
                "app": app.name,
                "desktop_id": app.desktop_id,
                "exec": cmd,
                "pid": proc.pid,
                "source": str(app.path),
            }
        except Exception as exc:
            return {"ok": False, "app": app.name, "error": str(exc)}


_REGISTRY: Optional[AppRegistry] = None


def get_app_registry() -> AppRegistry:
    global _REGISTRY
    if _REGISTRY is None:
        _REGISTRY = AppRegistry()
    return _REGISTRY
