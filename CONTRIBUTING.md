# Contributing

Use Python 3.11+, install `pip install -e '.[dev]'`, and run `ruff check .` and `pytest -q`. Use a disposable PostgreSQL database with TEST_DATABASE_URL for integration tests; those tests drop tables. Never point it at a real workspace database.

Keep every data access scoped to a workspace. Lock the workspace row for mutations and outbox writes. Preserve request idempotency and test unauthorized/cross-tenant actions, reminder timing, cancellation and retries when changing those paths. New schema changes need an Alembic migration; do not edit released migrations.

Use your own private Slack app and test workspace. Keep scopes minimal and explain any proposed expansion by method, purpose and affected resources. No new third-party service should be required for basic tasks. Mark planned functionality clearly and document notification behavior and limitations.

Do not publish or enable distribution on behalf of another operator. Report security concerns privately using the repository security contact. Do not include data, tokens or credentials in public issues. Contributions are licensed under MIT.
