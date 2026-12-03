"""Bundle src/zulip_agent into one runnable file with Python's own zipapp, nothing else.

python3 scripts/build_zipapp.py [OUTPUT]      (default: dist/zulip-agent)
"""

from __future__ import annotations

import pathlib
import sys
import zipapp

ROOT = pathlib.Path(__file__).resolve().parent.parent


def keep(path: pathlib.Path) -> bool:
    """Only the package folder and its Python source: nothing stray in src/, and no links."""
    if (ROOT / "src" / path).is_symlink():
        return False
    if path == pathlib.Path("zulip_agent"):
        return True
    return path.parts[0] == "zulip_agent" and len(path.parts) == 2 and path.suffix == ".py"


def main() -> int:
    output = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist" / "zulip-agent"
    output.parent.mkdir(parents=True, exist_ok=True)
    zipapp.create_archive(
        ROOT / "src",
        target=output,
        interpreter="/usr/bin/env python3",
        main="zulip_agent.cli:run",
        filter=keep,
        compressed=True,
    )
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
