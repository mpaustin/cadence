"""Install or update the local GarminDB sync worker as a macOS LaunchAgent."""

import os
import plistlib
import subprocess
import sys
from pathlib import Path

from .settings import get_settings


LABEL = "com.cadence.garmin-sync"
QUEUE_CHECK_SECONDS = 120


def main() -> None:
    backend = Path(__file__).resolve().parents[1]
    config = backend / ".env"
    if not config.is_file():
        raise SystemExit("Configure backend/.env before installing the schedule")

    interval_minutes = get_settings().automatic_interval_minutes
    agent = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
    agent.parent.mkdir(parents=True, exist_ok=True)
    logs = backend / "logs"
    logs.mkdir(exist_ok=True)
    data = {
        "Label": LABEL,
        "ProgramArguments": [sys.executable, "-m", "app.sync", "--scheduled"],
        "WorkingDirectory": str(backend),
        "StartInterval": QUEUE_CHECK_SECONDS,
        "RunAtLoad": False,
        "StandardOutPath": str(logs / "sync.log"),
        "StandardErrorPath": str(logs / "sync-error.log"),
    }

    domain = f"gui/{os.getuid()}"
    service = f"{domain}/{LABEL}"
    loaded = subprocess.run(
        ["launchctl", "print", service], capture_output=True, check=False
    ).returncode == 0
    if loaded:
        subprocess.run(["launchctl", "bootout", service], check=True)

    with agent.open("wb") as handle:
        plistlib.dump(data, handle)
    subprocess.run(["launchctl", "bootstrap", domain, str(agent)], check=True)
    print(f"Installed {agent}: queue check every {QUEUE_CHECK_SECONDS}s, "
          f"automatic import every {interval_minutes} minutes while logged in")


if __name__ == "__main__":
    main()
