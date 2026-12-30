"""One-time upgrade of the default local profile; no Slack/network calls."""

import os
import subprocess
from pathlib import Path

from .branding import LEGACY_NAME, NAME


def state_directory():
    if os.name == "nt":
        return Path(os.environ["LOCALAPPDATA"]) / NAME
    return Path.home() / ".local" / "share" / "tinylabrat"


def prepare_directory(directory):
    directory = Path(directory).absolute()
    parent = state_directory().parent
    if directory.parent != parent:
        return directory.resolve()  # Respect an explicitly chosen custom data directory.
    modern = NAME if os.name == "nt" else "tinylabrat"
    legacy = LEGACY_NAME if os.name == "nt" else "slackassist"
    suffix = None
    for prefix in (modern, legacy):
        if directory.name == prefix or directory.name.startswith(prefix + "-"):
            suffix = directory.name[len(prefix) :]
            break
    if suffix is None:
        return directory.resolve()
    destination, old = parent / (modern + suffix), parent / (legacy + suffix)
    if os.name == "nt":
        script = Path(__file__).resolve().parent.parent / "scripts" / "Migrate-tinyLabRat.ps1"
        subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script),
                "-TargetRoot",
                str(destination),
                "-DataParent",
                str(parent),
            ],
            check=True,
        )
    else:
        _upgrade_posix(old, destination)
    return destination


def _upgrade_posix(old, destination):
    import fcntl

    if not old.exists():
        return
    if old.is_symlink():
        if old.resolve() != destination.resolve():
            raise ValueError("The legacy data link points somewhere unexpected.")
        return
    if destination.exists():
        raise ValueError("Both old and new data folders exist. They were not merged or overwritten.")
    with (old.parent / ("." + destination.name + "-upgrade.lock")).open("a+b") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with (old / "running.lock").open("a+b") as running:
            fcntl.flock(running, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # Recheck under the shared lock, then keep the running lock held until redirect is ready.
            if old.is_symlink():
                return
            if destination.exists():
                raise ValueError("The target data folder already exists. No data was overwritten.")
            old.rename(destination)
            try:
                old.symlink_to(destination, target_is_directory=True)
            except OSError:
                destination.rename(old)
                raise
