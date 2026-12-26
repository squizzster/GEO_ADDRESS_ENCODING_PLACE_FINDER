"""Build a single-file executable from an explicit list of files. No keys or logs."""

import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent
APP = ROOT / "find_a_place.pyz"


def build():
    demo = "trace/place-search-example.json"
    fixture = json.loads((ROOT / demo).read_text(encoding="utf-8"))
    with APP.open("wb") as stream:
        stream.write(b"#!/usr/bin/env python3\n")
        with ZipFile(stream, "w", compression=ZIP_DEFLATED) as bundle:
            bundle.write(ROOT / "find_a_place.py", "__main__.py")
            for module in ("__init__", "locations", "matching", "providers"):
                path = f"place_search/{module}.py"
                bundle.write(ROOT / path, path)
            data = {
                key: fixture[key] for key in ("input", "responses_by_request_index")
            }
            bundle.writestr(demo, json.dumps(data))
    APP.chmod(0o755)


if __name__ == "__main__":
    build()
