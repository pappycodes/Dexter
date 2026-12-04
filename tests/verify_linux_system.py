"""Verification script for CachyOS/Hyprland native system control."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from actions.app_registry import get_app_registry
from actions.linux_system import (
    list_running_apps,
    system_control,
    system_power,
    system_query,
)


def main() -> None:
    reg = get_app_registry()
    print(f"Indexed .desktop apps: {len(reg.apps)}")
    assert len(reg.apps) > 0, "Expected at least 1 .desktop app"

    for query in ("code", "brave", "terminal", "settings"):
        match = reg.resolve(query)
        print(f"  resolve({query!r}) -> {match.name if match else None} ({match.exec_cmd if match else None})")
        assert match is not None, f"Failed to resolve {query!r}"

    # Power safety gate
    gate = system_power("shutdown", confirm=False)
    print(f"  power gate: {gate}")
    assert gate.get("requires_confirmation") is True

    dry = system_power("reboot", dry_run=True)
    print(f"  power dry-run: {dry}")
    assert dry.get("ok") is True and dry.get("dry_run") is True

    # Settings & screenshot dry-run
    panel = system_control("settings", "system", dry_run=True)
    print(f"  settings dry-run: {panel}")
    assert panel.get("ok") is True

    shot = system_control("display", "screenshot", dry_run=True)
    print(f"  screenshot dry-run: {shot}")
    assert shot.get("ok") is True

    # Read-only queries
    desk = system_query("desktop")
    print(f"  desktop info: {desk}")
    assert desk.get("ok") is True

    running = list_running_apps()
    print(f"  running windows: {running.get('count')}")
    assert running.get("ok") is True

    print("ALL CHECKS PASSED")


if __name__ == "__main__":
    main()
