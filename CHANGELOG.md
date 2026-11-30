# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- Audit-remediation baseline: rust-dev findings dispositioned (116 findings).
- S-rename cleanup across the codebase.
- Gateway splits (gateway-python-legacy, provider-runtime, platform-workspace).
- Production gates: secret and readiness checks.

### Changed

- Monolith `backend` + compose `frontend` moved behind the `monolith`
  compose profile; bare `up -d` runs the default dev set.

## [0.1.x] — initial development (unreleased, no tags yet)
