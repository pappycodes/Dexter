# actions/linux_system.py
"""Native CachyOS / Hyprland / Wayland OS-level system control for Dexter."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from actions.app_registry import get_app_registry


def _run(cmd: List[str], timeout: int = 10, input_text: Optional[str] = None) -> Dict[str, Any]:
    try:
        res = subprocess.run(
            cmd,
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return {
            "ok": res.returncode == 0,
            "code": res.returncode,
            "stdout": (res.stdout or "").strip(),
            "stderr": (res.stderr or "").strip(),
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "code": -1, "stdout": "", "stderr": f"Timed out after {timeout}s"}
    except Exception as exc:
        return {"ok": False, "code": -1, "stdout": "", "stderr": str(exc)}


# ── 1. Process & Window Management (Hyprland) ────────────────────────────────

def _hypr_clients() -> List[Dict[str, Any]]:
    if not shutil.which("hyprctl"):
        return []
    res = _run(["hyprctl", "-j", "clients"], timeout=5)
    if not res["ok"] or not res["stdout"]:
        return []
    try:
        return json.loads(res["stdout"])
    except json.JSONDecodeError:
        return []


def _match_pids_for_app(app_name: str) -> List[int]:
    q = app_name.strip().lower()
    terms = {q}
    resolved = get_app_registry().resolve(app_name)
    if resolved:
        terms.add(resolved.name.lower())
        terms.add(resolved.desktop_id.lower())
        if resolved.exec_cmd:
            terms.add(Path(resolved.exec_cmd[0]).name.lower())

    pids: List[int] = []
    for client in _hypr_clients():
        cls = str(client.get("class", "")).lower()
        title = str(client.get("title", "")).lower()
        pid = client.get("pid")
        if pid and any(t in cls or t in title for t in terms):
            if pid not in pids:
                pids.append(int(pid))
    return pids


def list_running_apps() -> Dict[str, Any]:
    """List currently open user windows on Hyprland."""
    clients = _hypr_clients()
    windows = [
        {
            "app": c.get("class") or c.get("initialClass") or "unknown",
            "title": c.get("title", ""),
            "pid": c.get("pid"),
            "workspace": (c.get("workspace") or {}).get("name", ""),
        }
        for c in clients
        if c.get("mapped", True)
    ]
    return {"ok": True, "count": len(windows), "windows": windows}


def focus_app(app_name: str) -> Dict[str, Any]:
    """Focus a running application window on Hyprland."""
    if not shutil.which("hyprctl"):
        return {"ok": False, "error": "hyprctl not available"}
    pids = _match_pids_for_app(app_name)
    if not pids:
        return {"ok": False, "error": f"No running window matched '{app_name}'."}
    res = _run(["hyprctl", "dispatch", "focuswindow", f"pid:{pids[0]}"])
    return {"ok": res["ok"], "app": app_name, "pid": pids[0], "detail": res["stdout"] or res["stderr"]}


def close_app(app_name: str, force: bool = False) -> Dict[str, Any]:
    """Close a running application gracefully (or force-kill with SIGKILL)."""
    pids = _match_pids_for_app(app_name)
    if not pids:
        return {"ok": False, "error": f"No running window matched '{app_name}'."}

    closed: List[int] = []
    for pid in pids:
        if force:
            try:
                os.kill(pid, signal.SIGKILL)
                closed.append(pid)
            except ProcessLookupError:
                pass
        else:
            if shutil.which("hyprctl"):
                _run(["hyprctl", "dispatch", "closewindow", f"pid:{pid}"])
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            closed.append(pid)

    return {"ok": True, "app": app_name, "pids": closed, "forced": force}


# ── 2. Core Power & Session Controls ─────────────────────────────────────────

_DESTRUCTIVE_POWER = {"shutdown", "reboot", "restart", "logout"}


def system_power(action: str, confirm: bool = False, dry_run: bool = False) -> Dict[str, Any]:
    """Execute or dry-run core power & session actions."""
    act = action.strip().lower()
    if act in _DESTRUCTIVE_POWER and not confirm and not dry_run:
        return {
            "ok": False,
            "requires_confirmation": True,
            "action": act,
            "message": f"Power action '{act}' requires confirm=True to prevent accidental data loss.",
        }

    cmd_map: Dict[str, List[str]] = {
        "shutdown": ["systemctl", "poweroff"],
        "reboot": ["systemctl", "reboot"],
        "restart": ["systemctl", "reboot"],
        "suspend": ["systemctl", "suspend"],
        "sleep": ["systemctl", "suspend"],
        "hibernate": ["systemctl", "hibernate"],
        "lock": ["loginctl", "lock-session"],
        "logout": ["hyprctl", "dispatch", "exit"] if shutil.which("hyprctl") else ["loginctl", "terminate-user", os.environ.get("USER", "")],
    }

    cmd = cmd_map.get(act)
    if not cmd:
        return {"ok": False, "error": f"Unsupported power action: '{action}'."}

    if dry_run:
        return {"ok": True, "dry_run": True, "action": act, "command": cmd}

    res = _run(cmd, timeout=10)
    return {"ok": res["ok"], "action": act, "command": cmd, "detail": res["stdout"] or res["stderr"]}


# ── 3. Hardware, Media, Clipboard, Screenshot & Settings ─────────────────────

_SETTINGS_PANELS: Dict[str, List[str]] = {
    "system": ["ryoku-hub", "systemsettings", "gnome-control-center"],
    "display": ["ryoku-hub", "nwg-displays", "wdisplays"],
    "sound": ["pwvucontrol", "pavucontrol", "easyeffects"],
    "audio": ["pwvucontrol", "pavucontrol", "easyeffects"],
    "network": ["nm-connection-editor"],
    "wifi": ["nm-connection-editor"],
    "bluetooth": ["blueman-manager", "blueberry", "overskride"],
}


def system_control(
    category: str,
    action: str,
    value: Optional[str] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Control audio, display/brightness, screenshot, wifi, bluetooth, media, clipboard, or settings."""
    cat = category.strip().lower()
    act = action.strip().lower()

    if cat == "audio":
        if act == "get_volume":
            return _run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"])
        if act == "set_volume" and value is not None:
            pct = max(0, min(150, int(str(value).rstrip("%"))))
            return _run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{pct}%"])
        if act == "mute":
            return _run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1"])
        if act == "unmute":
            return _run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"])
        if act == "toggle_mute":
            return _run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"])

    elif cat == "display":
        if act == "get_brightness":
            return _run(["brightnessctl", "-m"])
        if act == "set_brightness" and value is not None:
            pct = max(1, min(100, int(str(value).rstrip("%"))))
            return _run(["brightnessctl", "set", f"{pct}%"])
        if act == "screenshot":
            out_dir = Path.home() / "Pictures" / "Screenshots"
            out_dir.mkdir(parents=True, exist_ok=True)
            out_file = out_dir / f"dexter_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
            if dry_run:
                return {"ok": True, "dry_run": True, "command": ["grim", str(out_file)]}
            res = _run(["grim", str(out_file)], timeout=10)
            res["path"] = str(out_file)
            return res

    elif cat == "wifi":
        if act == "status":
            return _run(["nmcli", "radio", "wifi"])
        if act == "on":
            return _run(["nmcli", "radio", "wifi", "on"])
        if act == "off":
            return _run(["nmcli", "radio", "wifi", "off"])

    elif cat == "bluetooth":
        if act == "status":
            return _run(["bluetoothctl", "show"])
        if act == "on":
            return _run(["bluetoothctl", "power", "on"])
        if act == "off":
            return _run(["bluetoothctl", "power", "off"])
        if act == "connect" and value:
            return _run(["bluetoothctl", "connect", value], timeout=15)

    elif cat == "media":
        if act in {"play", "pause", "play-pause", "next", "previous", "status"}:
            return _run(["playerctl", act])

    elif cat == "clipboard":
        if act == "get":
            return _run(["wl-paste", "--no-newline"])
        if act == "set" and value is not None:
            return _run(["wl-copy"], input_text=value)

    elif cat == "settings":
        candidates = _SETTINGS_PANELS.get(act, _SETTINGS_PANELS["system"])
        for bin_name in candidates:
            path = shutil.which(bin_name)
            if path:
                if dry_run:
                    return {"ok": True, "dry_run": True, "panel": act, "command": [path]}
                subprocess.Popen(
                    [path],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return {"ok": True, "panel": act, "launched": path}
        return {"ok": False, "error": f"No settings panel binary found for '{act}'."}

    return {"ok": False, "error": f"Unsupported control: category='{category}', action='{action}'."}


# ── 4. Safe System Query ─────────────────────────────────────────────────────

def system_query(query_type: str) -> Dict[str, Any]:
    """Structured read-only system queries (battery, disk, memory, updates, desktop)."""
    qt = query_type.strip().lower()
    if qt == "disk":
        return _run(["df", "-h", "/"])
    if qt == "memory":
        return _run(["free", "-h"])
    if qt == "battery":
        bat_paths = sorted(Path("/sys/class/power_supply").glob("BAT*"))
        if not bat_paths:
            return {"ok": True, "battery": "No battery detected (desktop/AC)."}
        bat = bat_paths[0]
        cap = (bat / "capacity").read_text().strip() if (bat / "capacity").exists() else "?"
        status = (bat / "status").read_text().strip() if (bat / "status").exists() else "?"
        return {"ok": True, "capacity_percent": cap, "status": status}
    if qt == "updates":
        res = _run(["pacman", "-Qu"], timeout=15)
        lines = [l for l in res["stdout"].splitlines() if l.strip()] if res["stdout"] else []
        return {"ok": True, "pending_updates": len(lines), "packages": lines[:25]}
    if qt == "desktop":
        return {
            "ok": True,
            "session": os.environ.get("XDG_SESSION_TYPE", "unknown"),
            "desktop": os.environ.get("XDG_CURRENT_DESKTOP", "unknown"),
            "shell": os.environ.get("SHELL", "unknown"),
        }
    return {"ok": False, "error": f"Unknown query_type: '{query_type}'."}
