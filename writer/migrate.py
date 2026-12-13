"""Minimal forward-only SQL migration runner."""

from __future__ import annotations

from pathlib import Path
from typing import Any

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "infra" / "db" / "migrations"


async def migrate(conn: Any, directory: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply unapplied *.sql files in filename order, each in its own
    transaction. Returns the versions applied by this call."""
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
    )
    done = {
        r["version"] for r in await conn.fetch("SELECT version FROM schema_migrations")
    }
    applied: list[str] = []
    for path in sorted(directory.glob("*.sql")):
        version = path.stem
        if version in done:
            continue
        async with conn.transaction():
            await conn.execute(path.read_text())
            await conn.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES ($1, now())",
                version,
            )
        applied.append(version)
    return applied
