"""Check installed distributions without network access; install only unsatisfied requirements."""

import argparse
import subprocess
import sys
import tomllib
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

# pip ships this parser with every Python installation used by the launcher.
from pip._vendor.packaging.requirements import Requirement

INSTALLER_REQUIREMENTS = ("pip==26.3.1", "setuptools==84.2.1")


def requirements_missing(requirements, finder=distribution):
    queue = list(requirements)
    seen, missing = set(), []
    while queue:
        req = Requirement(queue.pop())
        if req.marker and not req.marker.evaluate():
            continue
        key = (req.name.lower().replace("_", "-"), str(req.specifier), tuple(sorted(req.extras)))
        if key in seen:
            continue
        seen.add(key)
        try:
            installed = finder(req.name)
        except PackageNotFoundError:
            missing.append(str(req))
            continue
        if not req.specifier.contains(installed.version, prereleases=True):
            missing.append(str(req))
            continue
        for child in installed.requires or []:
            dependency = Requirement(child)
            if dependency.marker and not any(
                dependency.marker.evaluate({"extra": extra}) for extra in req.extras | {""}
            ):
                continue
            dependency.marker = None  # Its parent-extra context was evaluated above.
            queue.append(str(dependency))
    return missing


def ensure_install_tools(install=False, finder=distribution, runner=subprocess.run):
    missing = requirements_missing(INSTALLER_REQUIREMENTS, finder)
    if not missing:
        return 0
    print("Missing or incompatible installer/build tools: " + ", ".join(missing))
    if not install:
        return 1
    # Upgrade only this app's isolated environment; use fixed PyPI wheels, not arbitrary source archives.
    result = runner(
        [
            sys.executable,
            "-m",
            "pip",
            "--isolated",
            "install",
            "--disable-pip-version-check",
            "--index-url",
            "https://pypi.org/simple",
            "--only-binary=:all:",
            "--no-deps",
            *INSTALLER_REQUIREMENTS,
        ]
    )
    return result.returncode


def ensure_dependencies(requirements, install=False, finder=distribution, runner=subprocess.run):
    missing = requirements_missing(requirements, finder)
    if not missing:
        print("All required packages are already available. No downloads needed.")
        return 0
    print("Missing or incompatible requirements: " + ", ".join(missing))
    if not install:
        return 1
    print("Installing missing requirements; reusing installed packages and pip's download cache.")
    # No --upgrade, --force-reinstall, --ignore-installed or --no-cache-dir.
    result = runner(
        [
            sys.executable,
            "-m",
            "pip",
            "--isolated",
            "install",
            "--disable-pip-version-check",
            "--index-url",
            "https://pypi.org/simple",
            "--only-binary=:all:",
            *requirements,
        ]
    )
    return result.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", action="store_true")
    args = parser.parse_args()
    project = Path(__file__).resolve().parent.parent
    requirements = tomllib.loads((project / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "dependencies"
    ]
    if ensure_install_tools(install=args.install):
        raise SystemExit(1)
    raise SystemExit(ensure_dependencies(requirements, install=args.install))


if __name__ == "__main__":
    main()
