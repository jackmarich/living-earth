"""Build web/public/ports.json: UN/LOCODE port codes -> port names.

Usage: python scripts/make_ports.py path/to/code-list.csv

Input is the UN/LOCODE code list (UNECE), as republished in CSV at
github.com/datasets/un-locode (data/code-list.csv). Only locations whose
function code marks them as a port (first character "1") are kept, and
entries marked for deletion ("X") are dropped. Ships report destinations
like "GBHRW" or "NL RTM"; the browser turns those into "Harwich".
"""

import csv
import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "web" / "public" / "ports.json"


def build(rows: list[dict[str, str]]) -> dict[str, str]:
    ports: dict[str, str] = {}
    for r in rows:
        if r["Function"][:1] != "1" or r["Change"] == "X":
            continue
        code = r["Country"] + r["Location"]
        if len(code) == 5:
            ports[code] = r["Name"].strip()
    return dict(sorted(ports.items()))


def main() -> None:
    with open(sys.argv[1], encoding="utf-8") as f:
        ports = build(list(csv.DictReader(f)))
    OUT.write_text(
        json.dumps(ports, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {OUT} ({len(ports)} ports)")


if __name__ == "__main__":
    main()
