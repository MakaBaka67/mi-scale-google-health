# Mi Scale Google Health

Home Assistant custom integration that sends a complete Xiaomi scale
measurement to the Google Health API without requiring a phone during normal
operation.

It is intended for a one-person setup using Home Assistant entities that expose
weight and body-fat percentage, such as Xiaomi BLE with Bodymiscale. It stores
and retries delivery locally, preserves the original measurement instant and
UTC offset, and sends only the required weight and body-fat metrics to Google
Health. Other metrics remain in Home Assistant.

## What It Does

```text
Scale BLE broadcast
  -> Home Assistant source entities
  -> Mi Scale Google Health
  -> durable local queue
  -> Google Health API
```

- Runs without a phone, mobile app, Health Connect, manual command, or sync
  button after initial OAuth setup.
- Waits for a matching body-fat update after a weight event. Incomplete
  readings are not uploaded.
- Suppresses matching duplicate readings inside a 30-second window. Two
  complete readings more than 30 seconds apart are distinct.
- Retries transient network and rate-limit failures with exponential backoff.
- Uses opaque, deterministic Google Health point IDs for idempotent delivery.
- Keeps tokens, measurements, timestamps, entity identifiers, and request
  bodies out of integration logs.

This is not medical software. Scale body-composition estimates are not clinical
measurements.

## Install

Install through HACS as a custom integration repository, then configure it from
Home Assistant. See [installation](docs/installation.md) and
[configuration](docs/configuration.md).

## Compatibility

- Home Assistant `2026.7.1` or later.
- A source integration that provides fresh weight and body-fat percentage
  entities for the same person and scale.
- A Google OAuth client entered through Home Assistant Application Credentials.

## Security

Never commit or share OAuth credentials, tokens, Home Assistant backups,
configuration exports, logs, entity names, or health data. Read
[SECURITY.md](SECURITY.md), the [threat model](docs/threat-model.md), and the
[runtime debugging guide](docs/runtime-debugging.md) before troubleshooting.
The [dependency review](docs/dependency-review.md) records the fixed test
environment and release checks.

## Development

The core test suite uses synthetic data only. With Python 3.14 or newer:

```sh
python scripts/run_core_tests.py
python -m compileall -q custom_components tests
python scripts/verify_dependencies.py
python scripts/validate_hacs_layout.py
```

The Home Assistant adapter and config-flow tests require an isolated Home
Assistant development environment. They are not installed as a project
dependency because Home Assistant owns its own fully pinned dependency set.

## License

[MIT](LICENSE)
