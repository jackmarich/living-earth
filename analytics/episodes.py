"""Turns a detector's current hits into `anomalies` rows (one row per episode).

The episode id is decided once, when the episode opens, and found again in the
table afterwards, so a restarted process keeps the same id."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from analytics.config import END_GRACE_FRACTION, REOPEN_INTERVALS
from analytics.detector import Hit


@dataclass(frozen=True)
class Reconciled:
    opened: int = 0
    updated: int = 0
    reopened: int = 0
    ended: int = 0


def episode_id(type: str, subject: str, started_at: datetime) -> str:
    return f"{type}:{subject}:{int(started_at.timestamp())}"


_UPDATE = """
UPDATE anomalies SET label = $2, updated_at = $3, lon = $4, lat = $5, details = $6::jsonb,
                     ended_at = NULL
WHERE id = $1
"""

_INSERT = """
INSERT INTO anomalies (id, type, entity_kind, entity_id, label, started_at, updated_at, lon, lat, details)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb)
ON CONFLICT (id) DO UPDATE SET label = EXCLUDED.label, updated_at = EXCLUDED.updated_at,
    lon = EXCLUDED.lon, lat = EXCLUDED.lat, details = EXCLUDED.details, ended_at = NULL
"""


async def reconcile(
    conn: Any, type: str, hits: list[Hit], now: datetime, interval_s: float
) -> Reconciled:
    by_subject = {h.subject: h for h in hits}
    opened = updated = reopened = 0
    async with conn.transaction():
        active = {
            r["subject"]: r["id"]
            for r in await conn.fetch(
                "SELECT id, split_part(id, ':', 2) AS subject FROM anomalies "
                "WHERE type = $1 AND ended_at IS NULL",
                type,
            )
        }
        reopen_after = now - timedelta(seconds=REOPEN_INTERVALS * interval_s)
        for subject, hit in by_subject.items():
            details = json.dumps(hit.details, default=str)
            fields = (now, hit.lon, hit.lat, details)
            if subject in active:
                await conn.execute(_UPDATE, active[subject], hit.label, *fields)
                updated += 1
                continue
            recent = await conn.fetchval(
                "SELECT id FROM anomalies WHERE type = $1 AND split_part(id, ':', 2) = $2 "
                "AND ended_at > $3 ORDER BY ended_at DESC LIMIT 1",
                type,
                subject,
                reopen_after,
            )
            if recent is not None:
                await conn.execute(_UPDATE, recent, hit.label, *fields)
                reopened += 1
                continue
            await conn.execute(
                _INSERT,
                episode_id(type, subject, hit.started_at),
                type,
                hit.entity_kind,
                hit.entity_id,
                hit.label,
                hit.started_at,
                now,
                hit.lon,
                hit.lat,
                details,
            )
            opened += 1
        # Stopped holding for one full detector cycle: the grace is a fraction
        # of the interval since the episode was last confirmed.
        ended = await conn.fetch(
            "UPDATE anomalies SET ended_at = $2 WHERE type = $1 AND ended_at IS NULL "
            "AND updated_at < $3 AND split_part(id, ':', 2) <> ALL($4::text[]) RETURNING id",
            type,
            now,
            now - timedelta(seconds=END_GRACE_FRACTION * interval_s),
            list(by_subject),
        )
    return Reconciled(opened, updated, reopened, len(ended))
