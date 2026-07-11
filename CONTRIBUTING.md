# Contributing

## Development Setup

Use Python 3.14 or later. The core test suite uses synthetic measurements only.

```sh
python scripts/run_core_tests.py
python -m compileall -q custom_components tests
python scripts/verify_dependencies.py
```

Run `python -m unittest discover -s tests -t .` only in an isolated Home
Assistant development environment compatible with `hacs.json`. Do not add
Home Assistant or its dependency graph as a package dependency of this project.

## Change Requirements

- Add or update focused tests for behavioral changes.
- Keep the component dependency-free unless a reviewed, pinned dependency is
  necessary.
- Do not use real OAuth material, Home Assistant exports, or health data in
  tests, issues, pull requests, or logs.
- Update `CHANGELOG.md`, the relevant documentation, and an ADR when changing
  OAuth, persistence, timestamps, deduplication, or delivery semantics.

## Pull Requests

Keep pull requests narrowly scoped. Describe the user-visible behavior,
validation performed, rollback considerations, and any effect on stored queue
data. Report security-sensitive issues privately as described in
[`SECURITY.md`](SECURITY.md).
