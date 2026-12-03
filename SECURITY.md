# Security

`zulip-agent` exists to limit what an AI agent can do with a Zulip bot, so a way around one of
those limits is a security bug. Examples: reading or posting outside the configured channel,
reaching another host, reading or writing files outside `~/zulip-share/`, or printing the key.

## Reporting

Please report it privately through
[GitHub's private vulnerability reporting](https://github.com/hakehardware/zulip-agent/security/advisories/new),
not in a public issue. Include the version (`zulip-agent --version`), what you ran, and what happened.

This is a one-person project, so there's no response-time promise, but a confirmed report is fixed
before anything else, and credited in the changelog unless you'd rather not be named.

## Supported versions

Only the latest release.
