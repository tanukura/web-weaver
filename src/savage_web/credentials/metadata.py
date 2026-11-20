"""Non-secret credential lifecycle metadata (expiration dates, intervals, auto-rotate)."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    clean = value.strip()
    if not clean:
        return None
    try:
        return date.fromisoformat(clean[:10])
    except ValueError:
        return None


@dataclass(frozen=True)
class CredentialPolicy:
    """Lifecycle policy and rotation state for one credential key (no secret values)."""

    key: str
    updated_at: str | None = None
    expires_at: str | None = None
    rotation_interval_days: int | None = None
    auto_rotate: bool = False
    last_rotated_at: str | None = None

    def evaluate(self, *, today: date | None = None, warn_days: int = 14) -> dict[str, Any]:
        """Compute days remaining and expiration status."""
        ref_today = today or datetime.now(UTC).date()
        exp_date = _parse_date(self.expires_at)
        days_remaining: int | None = None
        exp_status = "unset"
        rotation_due = False

        if exp_date is not None:
            days_remaining = (exp_date - ref_today).days
            if days_remaining < 0:
                exp_status = "expired"
                rotation_due = True
            elif days_remaining <= warn_days:
                exp_status = "expiring_soon"
                rotation_due = True
            else:
                exp_status = "ok"

        return {
            "key": self.key,
            "updated_at": self.updated_at,
            "expires_at": exp_date.isoformat() if exp_date else None,
            "rotation_interval_days": self.rotation_interval_days,
            "auto_rotate": self.auto_rotate,
            "last_rotated_at": self.last_rotated_at,
            "days_remaining": days_remaining,
            "expiration_status": exp_status,
            "rotation_due": rotation_due,
        }

    @classmethod
    def from_dict(cls, key: str, raw: dict[str, Any]) -> CredentialPolicy:
        interval = raw.get("rotation_interval_days")
        parsed_interval = int(interval) if isinstance(interval, int) and interval > 0 else None
        return cls(
            key=key,
            updated_at=str(raw.get("updated_at") or "").strip() or None,
            expires_at=str(raw.get("expires_at") or "").strip() or None,
            rotation_interval_days=parsed_interval,
            auto_rotate=bool(raw.get("auto_rotate", False)),
            last_rotated_at=str(raw.get("last_rotated_at") or "").strip() or None,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "updated_at": self.updated_at,
            "expires_at": self.expires_at,
            "rotation_interval_days": self.rotation_interval_days,
            "auto_rotate": self.auto_rotate,
            "last_rotated_at": self.last_rotated_at,
        }


class CredentialPolicyStore:
    """File-backed store for credential expiration & rotation metadata."""

    def __init__(self, policy_file: Path) -> None:
        self.policy_file = Path(policy_file)

    def load_all(self) -> dict[str, CredentialPolicy]:
        if not self.policy_file.is_file():
            return {}
        try:
            raw = json.loads(self.policy_file.read_text(encoding="utf-8"))
        except Exception:
            return {}
        if not isinstance(raw, dict):
            return {}
        out: dict[str, CredentialPolicy] = {}
        for key, entry in raw.items():
            if isinstance(entry, dict) and str(key).strip():
                clean_key = str(key).strip()
                out[clean_key] = CredentialPolicy.from_dict(clean_key, entry)
        return out

    def _save_all(self, policies: dict[str, CredentialPolicy]) -> None:
        self.policy_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {k: v.to_dict() for k, v in sorted(policies.items())}
        tmp = self.policy_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.policy_file)

    def get(self, key: str) -> CredentialPolicy:
        clean = key.strip()
        return self.load_all().get(clean, CredentialPolicy(key=clean))

    def upsert(
        self,
        key: str,
        *,
        rotation_interval_days: int | None = None,
        expires_at: str | None = None,
        clear_expiry: bool = False,
        auto_rotate: bool | None = None,
        mark_rotated: bool = False,
        today: date | None = None,
    ) -> CredentialPolicy:
        """Create or update lifecycle policy for ``key``."""
        clean = key.strip()
        if not clean:
            raise ValueError("Credential key name cannot be empty")

        policies = self.load_all()
        existing = policies.get(clean, CredentialPolicy(key=clean))
        now_iso = _utc_now_iso()
        ref_today = today or datetime.now(UTC).date()

        next_interval = existing.rotation_interval_days
        if clear_expiry:
            next_interval = None
        elif rotation_interval_days is not None:
            if rotation_interval_days <= 0:
                raise ValueError("rotation_interval_days must be greater than 0")
            next_interval = int(rotation_interval_days)

        next_expires = existing.expires_at
        if clear_expiry:
            next_expires = None
        elif expires_at is not None and expires_at.strip():
            parsed = _parse_date(expires_at)
            if parsed is None:
                raise ValueError(f"Invalid expires_at date {expires_at!r}; expected YYYY-MM-DD")
            next_expires = parsed.isoformat()
        elif rotation_interval_days is not None or (mark_rotated and next_interval is not None):
            assert next_interval is not None
            next_expires = (ref_today + timedelta(days=next_interval)).isoformat()

        next_auto = existing.auto_rotate if auto_rotate is None else bool(auto_rotate)
        next_rotated = now_iso if mark_rotated else existing.last_rotated_at

        updated = CredentialPolicy(
            key=clean,
            updated_at=now_iso if (mark_rotated or existing.updated_at is None) else existing.updated_at,
            expires_at=next_expires,
            rotation_interval_days=next_interval,
            auto_rotate=next_auto,
            last_rotated_at=next_rotated,
        )
        policies[clean] = updated
        self._save_all(policies)
        return updated

    def delete(self, key: str) -> bool:
        clean = key.strip()
        policies = self.load_all()
        if clean not in policies:
            return False
        del policies[clean]
        self._save_all(policies)
        return True
