"""Fail if any installed distribution has an unknown/no-assertion license."""

import json
import subprocess


def main() -> int:
    out = subprocess.check_output(
        [
            "uv",
            "run",
            "--with",
            "pip-licenses",
            "pip-licenses",
            "--format=json",
        ],
        text=True,
    )
    rows = json.loads(out)
    bad = [row for row in rows if row.get("License") in {"UNKNOWN", "NOASSERTION", ""}]
    if bad:
        print("UNKNOWN/NOASSERTION licenses:")
        for row in bad:
            print(row)
        return 1
    print(f"licenses OK: {len(rows)} distributions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
