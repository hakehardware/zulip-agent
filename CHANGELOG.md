# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-03

The first release.

### Added

- `setup`, `whoami`, `topics`, `read`, `mentions`, `send`, `upload` and `fetch`, limited to one
  channel on one site, with uploads only from `~/zulip-share/` and downloads only into its inbox.
- A runnable zipapp, built by `scripts/build_zipapp.py` and attached to each release with a
  build-provenance attestation.

[0.1.0]: https://github.com/hakehardware/zulip-agent/releases/tag/v0.1.0
