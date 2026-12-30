# Release validation

## Public source candidate (0.1.0)

- Reviewed from a clean source-only copy of build 2026.12.29.28, with a previously verified isolated Windows runtime (no changes to the installed app or its state). Pinned cryptography, pip and setuptools versions, source import location, dependency readiness and local CLI help passed. After the public changes and targeted Tk guards, **186 Windows offline tests passed, 117 skipped** (external PostgreSQL and platform-specific tests), with one pre-existing Starlette/httpx deprecation warning. Ruff lint and formatting passed.
- Mocked Windows bootstrap, launcher, legacy state migration and Linux shell syntax checks passed. The bootstrap validates the fixed Python installer using its expected hash and publisher; actual installation on every supported Windows configuration is unverified.
- The two graphical Windows setup-wizard tests skip on headless hosts lacking optional Tk. Simulated absent Tk: precisely two targeted tests skipped. The headless CLI does not import Tk. Normal Windows tests retain those GUI import and behavior checks. Physical Pi testing and app-specific Slack acceptance must still be confirmed by the host operator.
- Sanitized institutional/naming documents and examples; inspected outgoing source-only contents for credentials, private identifiers and internal paths. No actual Slack startup, deployment or public repository action was performed in this candidate review.

## 2026.12.29.28 security dependency release

- Clean Windows source-only staging environment installed from official PyPI: Python 3.11.5; cryptography 51.0.1; SQLCipher driver 4.12.0 community; pip 26.3.1; setuptools 84.2.1. Full offline mock suite **185 passed, 117 skipped** with external PostgreSQL unset; one existing Starlette/httpx deprecation warning. Ruff checks/format, `pip check`, Linux setup `bash -n`, build identity/import location and local CLI `--help` passed. No live bot startup or profile access.
- Added fictional Windows backup regression: real DPAPI credential envelope -> portable encrypted recovery -> simulated POSIX Scrypt/Fernet envelope with SQLCipher content preserved and keys absent from plaintext. This is not actual cross-host or ARM/Linux acceptance; verify on the Pi separately before migrating real profile data.
- OSV advisory API reviewed public package name/version pairs on 2026-12-30 UTC, excluding tinyLabRat and all local paths/data. .27 runtime scan matched four unique cryptography issues (three duplicate aliases); development/build scan also identified outdated pip and setuptools. .28 fresh Windows candidate scan covered all 42 exact installed public runtime/dev/build distributions with **zero matching OSV advisory records** at review time. The Pi dependency resolution and native OS/bundled-library security must be checked separately; unpinned dependency ranges can resolve differently in a future install.
- Exact public package snapshot from candidate acceptance (not a cross-platform lockfile):

```text
alembic==1.20.1 annotated-doc==0.0.7 annotated-types==0.9.0 anyio==4.17.0
certifi==2026.11.20 cffi==2.1.1 click==8.5.1 colorama==0.4.6 cryptography==51.0.1
fastapi==0.170.4 h11==0.16.0 httpcore==1.0.9 httpx==0.29.0 idna==3.22
iniconfig==2.3.1 mako==1.4.3 markupsafe==3.0.4 opentelemetry-api==1.46.2
packaging==26.4 pip==26.3.1 pluggy==1.7.0 psycopg==3.3.11 psycopg-binary==3.3.11
pycparser==3.12 pydantic==2.14.4 pydantic-core==2.50.5 pydantic-settings==2.16.4
pygments==2.21.1 pytest==9.2.0 python-dotenv==1.2.5 python-multipart==0.0.37
ruff==0.17.8 setuptools==84.2.1 slack-bolt==1.31.2 slack-sdk==3.53.0
sqlalchemy==2.1.10 sqlcipher3==0.6.2 starlette==1.11.2 typing-extensions==4.16.0
typing-inspection==0.4.5 tzdata==2026.6 uvicorn==0.58.0
```
