# Repository safety rationale

Use the repository's [agent guidance](../AGENTS.md) alongside technical controls, not as a substitute for them. Keep scope and account identity explicit, minimize permission scopes, never test with live tokens or institutional data, and distinguish a mock from a real target-platform check. The project uses no AI service at runtime.

The test suite blocks unexpected Slack network calls and uses fictional records. PostgreSQL fixtures may recreate tables; never use production connection strings. An individual's authorization to use Slack is not authority to change their live account, enable distribution, or publish code. Preserve app identity, signed transport validation, tenant isolation and database/backup guardrails.

See [Slack developer security](https://docs.slack.dev/concepts/security/) and [security guidance](../SECURITY.md). Review actual staged code and data before release, do not assume ignore files guarantee safety.
