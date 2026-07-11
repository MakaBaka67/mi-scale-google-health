"""Restricted local storage for OAuth material and single-use callback state."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import hmac
import json
import os
from pathlib import Path
import secrets
from typing import Callable


class OAuthStoreError(RuntimeError):
    """A deliberately redacted storage or callback-state error."""


@dataclass(frozen=True, slots=True, repr=False)
class OAuthCredentials:
    client_id: str
    client_secret: str
    redirect_uri: str
    refresh_token: str


@dataclass(frozen=True, slots=True, repr=False)
class AuthorizationSession:
    state: str
    expires_at: datetime


@dataclass(slots=True)
class OAuthSecretStore:
    """Persist sensitive data atomically with restrictive POSIX permissions only."""

    path: Path
    state_factory: Callable[[], str] = secrets.token_urlsafe

    def load_credentials(self) -> OAuthCredentials | None:
        document = self._read_document()
        raw = document.get("credentials")
        if raw is None:
            return None
        if not isinstance(raw, dict):
            raise OAuthStoreError("invalid credential store")
        try:
            values = {name: raw[name] for name in OAuthCredentials.__dataclass_fields__}
        except KeyError as error:
            raise OAuthStoreError("invalid credential store") from error
        if not all(isinstance(value, str) and value for value in values.values()):
            raise OAuthStoreError("invalid credential store")
        return OAuthCredentials(**values)

    def save_credentials(self, credentials: OAuthCredentials) -> None:
        self._validate_credentials(credentials)
        document = self._read_document()
        document["credentials"] = {
            "client_id": credentials.client_id,
            "client_secret": credentials.client_secret,
            "redirect_uri": credentials.redirect_uri,
            "refresh_token": credentials.refresh_token,
        }
        self._write_document(document)

    def begin_authorization(
        self, *, now: datetime, lifetime: timedelta = timedelta(minutes=10)
    ) -> AuthorizationSession:
        now = _as_utc(now)
        if lifetime <= timedelta():
            raise ValueError("authorization state lifetime must be positive")
        session = AuthorizationSession(state=self.state_factory(), expires_at=now + lifetime)
        if not session.state:
            raise OAuthStoreError("invalid generated authorization state")
        document = self._read_document()
        document["authorization"] = {
            "state": session.state,
            "expires_at": session.expires_at.isoformat(),
        }
        self._write_document(document)
        return session

    def consume_authorization_state(self, *, state: str, now: datetime) -> bool:
        """Accept a matching unexpired state exactly once; never retain the authorization code."""
        document = self._read_document()
        raw = document.get("authorization")
        if not isinstance(raw, dict):
            return False
        document.pop("authorization", None)
        self._write_document(document)
        try:
            expected = raw["state"]
            expires_at = _as_utc(datetime.fromisoformat(raw["expires_at"]))
        except (KeyError, TypeError, ValueError) as error:
            raise OAuthStoreError("invalid authorization state") from error
        if not isinstance(expected, str):
            raise OAuthStoreError("invalid authorization state")
        return _as_utc(now) <= expires_at and hmac.compare_digest(expected, state)

    def _read_document(self) -> dict[str, object]:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        try:
            document = json.loads(raw)
        except json.JSONDecodeError as error:
            raise OAuthStoreError("invalid credential store") from error
        if not isinstance(document, dict):
            raise OAuthStoreError("invalid credential store")
        return document

    def _write_document(self, document: dict[str, object]) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.path.parent, 0o700)
        temporary = self.path.with_suffix(f"{self.path.suffix}.tmp")
        descriptor = os.open(temporary, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as file:
                json.dump(document, file, separators=(",", ":"))
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, self.path)
            os.chmod(self.path, 0o600)
        finally:
            if temporary.exists():
                temporary.unlink()

    @staticmethod
    def _validate_credentials(credentials: OAuthCredentials) -> None:
        if not all(
            isinstance(value, str) and value
            for value in (
                credentials.client_id,
                credentials.client_secret,
                credentials.redirect_uri,
                credentials.refresh_token,
            )
        ):
            raise OAuthStoreError("invalid credential store")


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise OAuthStoreError("authorization timestamp must include a timezone")
    return value.astimezone(UTC)
