"""Gap report: find stretches where a feed has no successful fetch, and say whose fault.

    DATABASE_URL=postgresql://... python scripts/gap_report.py --since 2026-12-20T00:00Z --until 2026-12-27T00:00Z

A gap is the time between two consecutive successful fetches of one source that
exceeds 10 minutes, including the stretch from --since to the first success and
from the last success to --until. Each gap is labelled:

  upstream  every failure inside it was the source's fault (and there was at least one)
  internal  no fetch records at all (our process was down) or any failure was ours
  mixed     both upstream and internal failures

Exit code 1 if any gap is internal or mixed, else 0.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import pairwise

from api.status import SOURCES  # the feeds we expect, defined once

THRESHOLD = timedelta(minutes=10)
DEFAULT_WINDOW = timedelta(days=7)


@dataclass(frozen=True)
class Fetch:
    at: datetime
    ok: bool
    cause: str  # "ok" | "upstream" | "internal"


@dataclass(frozen=True)
class Gap:
    source: str
    start: datetime
    end: datetime
    label: str  # "upstream" | "internal" | "mixed"
    upstream_failures: int
    internal_failures: int

    @property
    def duration(self) -> timedelta:
        return self.end - self.start


def _label(upstream: int, internal: int) -> str:
    if upstream and internal:
        return "mixed"
    if upstream:
        return "upstream"
    return "internal"  # nothing recorded (we were down) or only our own failures


def find_gaps(
    source: str,
    fetches: Iterable[Fetch],
    since: datetime,
    until: datetime,
    threshold: timedelta = THRESHOLD,
) -> list[Gap]:
    """Pure: gaps over `threshold` between successes of one source within [since, until]."""
    inside = sorted((f for f in fetches if since <= f.at <= until), key=lambda f: f.at)
    anchors = [since, *(f.at for f in inside if f.ok), until]
    failures = [f for f in inside if not f.ok]
    gaps: list[Gap] = []
    for a, b in pairwise(anchors):
        if b - a <= threshold:
            continue
        # Window edges are inclusive; a failure sharing a timestamp with a success is not blamed on the gap.
        in_gap = [
            f
            for f in failures
            if (a < f.at or (a == since and f.at == a))
            and (f.at < b or (b == until and f.at == b))
        ]
        upstream = sum(1 for f in in_gap if f.cause == "upstream")
        internal = len(in_gap) - upstream
        gaps.append(Gap(source, a, b, _label(upstream, internal), upstream, internal))
    return gaps


def exit_code(gaps: Sequence[Gap]) -> int:
    return 1 if any(g.label in ("internal", "mixed") for g in gaps) else 0


def format_table(gaps: Sequence[Gap]) -> str:
    if not gaps:
        return "no gaps over 10 minutes"
    rows = [
        (
            "source",
            "label",
            "start (UTC)",
            "end (UTC)",
            "duration",
            "upstream",
            "internal",
        )
    ]
    for g in gaps:
        rows.append((
            g.source, g.label, g.start.strftime("%Y-%m-%d %H:%M:%S"),
            g.end.strftime("%Y-%m-%d %H:%M:%S"), str(g.duration).split(".")[0],
            str(g.upstream_failures), str(g.internal_failures),
        ))  # fmt: skip
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return "\n".join(
        "  ".join(c.ljust(w) for c, w in zip(r, widths, strict=True)).rstrip()
        for r in rows
    )


async def report(
    database_url: str,
    since: datetime,
    until: datetime,
    sources: Sequence[str] | None = None,
    threshold: timedelta = THRESHOLD,
) -> list[Gap]:
    import asyncpg

    conn = await asyncpg.connect(database_url)
    try:
        if not sources:
            # Expected feeds always count (zero rows = one internal gap, not a clean bill of
            # health), plus any other source recorded.
            seen = [
                r["source"]
                for r in await conn.fetch(
                    "SELECT DISTINCT source FROM fetches ORDER BY 1"
                )
            ]
            sources = [*SOURCES, *(x for x in seen if x not in SOURCES)]
        gaps: list[Gap] = []
        for source in sources:
            rows = await conn.fetch(
                "SELECT at, ok, cause FROM fetches WHERE source = $1 AND at BETWEEN $2 AND $3 ORDER BY at",
                source, since, until,
            )  # fmt: skip
            gaps += find_gaps(
                source,
                [Fetch(r["at"], r["ok"], r["cause"]) for r in rows],
                since,
                until,
                threshold,
            )
        return gaps
    finally:
        await conn.close()


def _iso(text: str) -> datetime:
    dt = datetime.fromisoformat(text)
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="List gaps over 10 min between successful fetches, per feed."
    )
    p.add_argument(
        "--since", type=_iso, help="ISO time, default: 7 days before --until"
    )
    p.add_argument("--until", type=_iso, help="ISO time, default: now")
    p.add_argument(
        "--source",
        action="append",
        help="limit to a source (repeatable); default: all in the table",
    )
    args = p.parse_args(argv)
    until = args.until or datetime.now(UTC)
    since = args.since or until - DEFAULT_WINDOW
    since, until = since.astimezone(UTC), until.astimezone(UTC)
    if since >= until:
        p.error("--since must be before --until")
    url = os.environ.get(
        "DATABASE_URL", "postgresql://living:living@localhost:5432/living"
    )
    gaps = asyncio.run(report(url, since, until, args.source))
    print(f"gap report {since.isoformat()} .. {until.isoformat()}")
    print(format_table(gaps))
    return exit_code(gaps)


if __name__ == "__main__":
    sys.exit(main())
