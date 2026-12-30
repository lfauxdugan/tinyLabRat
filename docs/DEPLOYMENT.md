# Optional future deployment and self-hosting

No deployment is required or configured for the current personal pilot. Local setup is in [SETUP.md](SETUP.md). This file records future options only; no account, server, DNS record or paid resource has been provisioned.

## Portable runtime

The current package, image examples and fresh-development database defaults use **tinylabrat**. For an existing PostgreSQL deployment, retain its actual DATABASE_URL, credentials and persistent volume until a separate database upgrade is planned. Renaming a Compose project/source folder changes default volume names; it does not migrate an existing PostgreSQL volume. The automatic desktop migration applies only to the local SQLite profiles.

The same Docker image runs two processes: `uvicorn tinylabrat.app:create_app --factory --host 0.0.0.0 --port 8000 --no-access-log` and `python -m tinylabrat.worker`. Run `alembic upgrade head` once as a release step. Both processes need the same environment and access to PostgreSQL. Data and scheduling live in PostgreSQL, not the image or local disk. Do not allow the worker to scale to zero: scheduled reminders cannot wake it through an incoming HTTP request.

For an independent private instance, clone the repository, create your own Slack developer app with the manifest, generate your own token-encryption key, use your own PostgreSQL database and HTTPS URL, and follow SETUP. Never reuse another operator's Slack credentials. PRODUCT_NAME changes web/dashboard branding; also edit manifest display names and bot name. If changing SLASH_COMMAND, change the manifest command to match and reinstall if necessary.

For eventual central hosting, use always-on web + worker + PostgreSQL, TLS, secret injection, restricted DB network access, encrypted backups and restore tests. Configure a real support contact and accurate privacy terms before other people install it. Use a non-superuser database role. Keep access logs off or redact OAuth query strings at the proxy. Restrict `/slack/install` at the proxy during personal testing if exposed broadly, and set ALLOWED_TEAM_IDS to your workspace. Restrict API body sizes and add installation-endpoint rate limits at the reverse proxy before public exposure.

## Low-cost options reviewed December 14, 2026

| Provider | Fit for this architecture | Cost/operation considerations |
| --- | --- | --- |
| [Railway pricing](https://railway.com/pricing) | Container web/worker plus PostgreSQL services | Usage billing; ensure worker stays awake. Request-woken free services are unsuitable for reliable scheduled reminders. |
| [Render pricing](https://render.com/pricing) | Web service, background worker and managed PostgreSQL | Price all three separately. Free/sleeping compute is for experiments; it does not meet reliable reminder uptime. |
| [Fly.io pricing](https://docs.fly.io/about/pricing) | Separate web/worker Machines plus PostgreSQL | More control of process groups and regions, with more operational setup. Machines, database, storage and traffic have separate charges. |

There is no guaranteed permanently free, always-on production deployment in this repository. Do not choose a plan or provision it until you decide the private app works well. Prices and free allowances change; verify the linked primary sources when making that decision. No provider SDK or platform-specific configuration is required by the code.

## Operations

Monitor worker liveness, due-job age, failed-job counts, database capacity and HTTPS health. `/healthz` checks the database but does not prove worker health. Alerting is not implemented. Failed jobs store sanitized error codes and can be reactivated using `tinylabrat.admin retry-failed TEAM` after fixing the cause.

Back up PostgreSQL and the encryption key separately. Test restore before accepting important tasks. Stop web and worker, restore a compatible database backup and matching key, run migrations, restart both. Expect possible duplicate Slack messages around crash/restore boundaries; see ARCHITECTURE. Key rotation currently needs a reviewed operator migration that re-encrypts tokens; do not simply replace the key.

Self-hosted deletion/export is handled with the operator CLI. Database deletion does not erase Slack messages or backups. Define and enforce backup expiration before serving other workspaces. Docker Compose's sample password and localhost bind are development defaults, not a production deployment specification.
