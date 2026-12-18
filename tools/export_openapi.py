"""Write the web API's OpenAPI schema to web/openapi.json.

Usage: poetry run python tools/export_openapi.py [OUTPUT]
(or ./tool.sh openapi). OUTPUT defaults to web/openapi.json; lint writes
a fresh copy elsewhere to compare.

The frontend's TypeScript types are generated from this file, so it is
committed; the same code always gives the same bytes.
"""

import json
import logging
import sys
from pathlib import Path

from zeitmaschine.core.config import Config
from zeitmaschine.web.app import create_app
from zeitmaschine.web.system import LinuxSystem

OUTPUT = Path(__file__).resolve().parents[1] / "web" / "openapi.json"


def main() -> int:
    """Export the schema; the app is built but never started."""
    output = Path(sys.argv[1]) if len(sys.argv) > 1 else OUTPUT
    # The app's catalog warns that the unused data dir holds no scenes.
    logging.disable(logging.WARNING)
    app = create_app(Config(Path("unused")), LinuxSystem())
    text = json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n"
    output.parent.mkdir(exist_ok=True)
    output.write_text(text, encoding="utf-8")
    print(f"wrote {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
