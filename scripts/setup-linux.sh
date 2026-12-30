#!/usr/bin/env bash
# Prepare a local virtual environment only; never connect to Slack or install a service.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
umask 077

mode="${1:---install}"
if (( $# > 1 )); then
    echo "Usage: bash scripts/setup-linux.sh [--install|--test|--check|--help]" >&2
    exit 2
fi
case "$mode" in
    --help)
        echo "Usage: bash scripts/setup-linux.sh [--install|--test|--check]"
        echo "  --install  prepare isolated Python runtime (default)"
        echo "  --test     install development tools and run offline regression checks"
        echo "  --check    check an existing runtime, without installing packages"
        exit 0 ;;
    --install|--test|--check) ;;
    *) echo "Unknown option: $mode" >&2; exit 2 ;;
esac
if [[ "$(id -u)" == "0" ]]; then
    echo "Use a dedicated, non-root account. Do not run this script with sudo." >&2
    exit 1
fi
if ! command -v python3 >/dev/null || ! python3 -c 'import sys; sys.exit(sys.version_info < (3,11))'; then
    echo "Python 3.11 or newer is required. See docs/PI_SETUP.md." >&2
    exit 1
fi
if [[ -e .venv && ! -x .venv/bin/python ]]; then
    echo "Existing .venv is not usable on Linux. Use a clean checkout without the Windows environment." >&2
    exit 1
fi
if [[ "$mode" != "--check" ]]; then
    if [[ ! -x .venv/bin/python ]]; then
        python3 -m venv .venv
    fi
    # Replace potentially vulnerable platform-bundled installer/build tools inside
    # this dedicated venv before resolving the application dependencies. Use
    # official binary releases; do not edit the system Python installation.
    .venv/bin/python -m pip --isolated install --disable-pip-version-check --index-url https://pypi.org/simple --only-binary=:all: --no-deps 'pip==26.3.1' 'setuptools==84.2.1'
    if [[ "$mode" == "--test" ]]; then
        .venv/bin/python -m pip --isolated install --disable-pip-version-check --index-url https://pypi.org/simple -e '.[dev]'
    else
        .venv/bin/python -m pip --isolated install --disable-pip-version-check --index-url https://pypi.org/simple -e .
    fi
fi
if [[ ! -x .venv/bin/python ]]; then
    echo "No virtual environment yet. Run --install first." >&2
    exit 1
fi
.venv/bin/python -c 'import sys; sys.exit(sys.version_info < (3,11))'
.venv/bin/python -c 'from importlib.metadata import version; assert version("pip") == "26.3.1" and version("setuptools") == "84.2.1" and version("cryptography") == "51.0.1", "Security release dependency versions do not match; rerun setup-linux.sh --install."'
.venv/bin/python -m pip check
.venv/bin/python -c 'import sqlcipher3; c = sqlcipher3.connect(":memory:"); assert c.execute("PRAGMA cipher_version").fetchone(); c.close()'
.venv/bin/python -m tinylabrat.local --help >/dev/null
if [[ "$mode" == "--test" ]]; then
    # Never let a shell's real database setting reach the regression suite.
    unset TEST_DATABASE_URL
    .venv/bin/python -m pytest -q
    .venv/bin/python -m ruff check .
    .venv/bin/python -m ruff format --check .
fi
echo "Runtime checks passed. No Slack session or service was started."
echo "Next: follow docs/PI_SETUP.md to connect an approved private test app and configure encrypted storage."
