# Release changes

## 0.1.0 private self-hosted pilot candidate

- Action Items and Project Dashboard share a consistent native Slack Home, project grouping, task checkboxes, notes, recruitment milestones and personal navigation/preferences.
- Private project selection requires current bot and viewer membership. Shared assignments update the acting assignee's own progress; project editing and note deletion remain scoped to the authorized channel.
- Assignment alerts use Slack Activity by default, optional per-recipient immediate generic DMs, and independent daily reminder preferences. Durable outbox and retries; actual phone notifications depend on Slack and device settings.
- Local Socket Mode requires SQLCipher encryption, protected settings (Windows DPAPI / Linux Scrypt-Fernet), stopped-state encrypted backup and restore, and one active installation per app/profile. No PHI or confidential participant data.
- Security dependency build 2026.12.29.28 pins cryptography 51.0.1, pip 26.3.1 and setuptools 84.2.1. Public candidate onboarding and docs clarify first install, approval, updates and recovery. No Slack scope change or hosted service.

See [validation](docs/VALIDATION.md) for tested evidence and unresolved platform checks.
