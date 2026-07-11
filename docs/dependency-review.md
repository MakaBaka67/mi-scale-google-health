# Dependency Review

## Runtime

The integration declares no Python package requirements in its manifest and no
runtime dependencies in `pyproject.toml`. It uses Home Assistant APIs supplied
by the host and Python's standard library.

## Home Assistant Development Environment

Config-flow and adapter tests run only in an isolated Home Assistant
development environment compatible with `hacs.json`; Home Assistant is not a
project dependency. This avoids shipping or resolving Home Assistant's separate
dependency graph when users install the integration through HACS.

The latest reviewed Home Assistant environment fixed `PyJWT 2.12.1`, for which
the vulnerability database reported advisories with `2.13.0` as the fix. That
version is pinned by Home Assistant upstream, including its then-current patch
release. It is an upstream development-environment finding, not a dependency
installed by this integration. Do not suppress it: re-run the audit when Home
Assistant updates its pin, then restore full-suite CI if the audit is clean.

`scripts/verify_dependencies.py` rejects every runtime, component, and optional
dependency. Any change requires a documented license and vulnerability review.

## Release Check

Before every public release:

```sh
python scripts/verify_dependencies.py
python -m pip_audit
```

Run `pip-audit` in the dependency-free project environment for release checks.
If it is not installed, install it only in a disposable development environment.
Do not add it as a runtime or component dependency.
