"""The compose memory limits stay within the box's budget."""

import re
from pathlib import Path

COMPOSE = Path(__file__).resolve().parent.parent / "infra" / "docker-compose.prod.yml"
BUDGET_MB = 3648


def service_blocks() -> dict[str, str]:
    text = COMPOSE.read_text().split("\nservices:\n", 1)[1].split("\nvolumes:\n", 1)[0]
    parts = re.split(r"^  (\w+):\n", text, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def limits() -> dict[str, int]:
    out = {}
    for name, block in service_blocks().items():
        m = re.search(r"^    mem_limit: (\d+)m$", block, flags=re.MULTILINE)
        assert m, f"{name} has no mem_limit"
        out[name] = int(m.group(1))
    return out


def test_total_memory_within_budget():
    assert sum(limits().values()) <= BUDGET_MB


def test_analytics_service():
    assert limits()["analytics"] == 192
    block = service_blocks()["analytics"]
    assert 'command: ["python", "-m", "analytics"]' in block
    assert "writer: {condition: service_healthy}" in block
