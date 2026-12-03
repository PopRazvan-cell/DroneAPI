"""Create .env from .env.example and append missing keys without overwriting."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / ".env.example"
ENV = ROOT / ".env"


def _keys(text: str) -> set[str]:
    keys: set[str] = set()
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        keys.add(stripped.split("=", 1)[0].strip())
    return keys


def main() -> int:
    if not EXAMPLE.is_file():
        print(f"Missing {EXAMPLE}", file=sys.stderr)
        return 1
    if not ENV.is_file():
        shutil.copyfile(EXAMPLE, ENV)
        print(f"Created {ENV} from {EXAMPLE}")
        return 0

    current = ENV.read_text(encoding="utf-8")
    existing = _keys(current)
    missing: list[str] = []
    for line in EXAMPLE.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key = stripped.split("=", 1)[0].strip()
        if key not in existing:
            missing.append(line)
    if missing:
        with ENV.open("a", encoding="utf-8") as handle:
            handle.write("\n# Added by scripts/sync_env.py\n")
            for line in missing:
                handle.write(f"{line}\n")
        missing_keys = sorted(_keys("\n".join(missing)))
        print(f"Added {len(missing)} missing key(s) to {ENV}: {', '.join(missing_keys)}")
    else:
        print(f"{ENV} already contains every key from {EXAMPLE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
