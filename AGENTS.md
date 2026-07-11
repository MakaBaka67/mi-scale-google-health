# Contributor Guide

## Purpose

This custom Home Assistant integration sends a complete Xiaomi scale measurement
to Google Health after Home Assistant receives the configured weight and body-fat
entities. Normal operation must remain independent of phones, mobile apps,
Health Connect, and manual synchronization.

## Security and Privacy

- Never commit credentials, tokens, OAuth codes, cookies, Home Assistant
  configuration, backups, logs, or real health measurements.
- Fixtures must contain synthetic values and non-routable example URLs only.
- Do not disable TLS, certificate validation, OAuth state validation, or
  redirect validation.
- Do not add listeners, webhooks, MQTT topics, or public services without a
  documented threat-model review.
- Keep runtime logs redacted by default. Do not log measurement values,
  timestamps, entity IDs, tokens, headers, or request/response bodies.

## Engineering Rules

- Keep the component compatible with the Home Assistant versions declared in
  `hacs.json`.
- Prefer Home Assistant OAuth and storage facilities over parallel credential
  stores or external services.
- Preserve the original measurement instant and its UTC offset.
- Maintain persisted deduplication, queue recovery, idempotent delivery, and
  retry behavior when changing the delivery pipeline.
- Update public documentation and an ADR for any material architecture or
  security decision.

## Before a Change Is Complete

- Run the relevant test suite and static checks.
- Review the diff and scan it for secrets and personal data.
- Update `CHANGELOG.md` for user-visible changes.
- Do not modify a live Home Assistant instance, authorize OAuth, or perform a
  cloud write as part of repository changes without the operator's explicit
  approval.
