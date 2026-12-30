# Deploy to an approved workspace

Before institutional use, confirm the exact integration, host, workspace, data handling, operator and retention requirements with authorized workplace/security/privacy contacts. Get Slack app approval if required, and use a separately approved app/profile instead of reusing a private test connection. [Approval note](PI_APPROVAL.md).

Use the [installation instructions](../INSTALL.md) with the approved target workspace. Test only fictional content first. No PHI, participant names/IDs, identifiable health or research records, or confidential research data may be entered. For separate Windows profiles the launcher accepts `-StateRoot` with a distinct local directory; Linux accepts `--data-dir` on every command. Never run duplicate copies against the same Slack app and do not sync a live database. See [privacy](../PRIVACY.md) and [local recovery](STORAGE_SECURITY.md).
