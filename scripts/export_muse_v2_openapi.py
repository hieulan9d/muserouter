"""Export the customer API schema from the actual FastAPI route definitions.

No application lifespan is started. This command does not load .env, open the
account pool, contact Muse, or start a server.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "docs" / "muse-v2-openapi.json"


def _schema_refs(tree: object) -> set[str]:
    if isinstance(tree, dict):
        refs = set()
        ref = tree.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
            refs.add(ref.rsplit("/", 1)[1])
        discriminator = tree.get("discriminator")
        if isinstance(discriminator, dict) and isinstance(discriminator.get("mapping"), dict):
            for target in discriminator["mapping"].values():
                if isinstance(target, str) and target.startswith("#/components/schemas/"):
                    refs.add(target.rsplit("/", 1)[1])
        for value in tree.values():
            refs.update(_schema_refs(value))
        return refs
    if isinstance(tree, list):
        return set().union(*(_schema_refs(item) for item in tree))
    return set()


def customer_openapi() -> dict[str, Any]:
    from fastapi import FastAPI

    from muse2api import __version__
    from muse2api.api.routes import build_router

    app = FastAPI(title="MuseRouter — customer API", version=__version__)
    app.include_router(build_router())
    spec = app.openapi()
    spec["info"]["description"] = (
        "Use the configured HTTPS Router address with a customer Bearer key. "
        "V2 capability is evaluated by the Router; a catalog entry is not a grant. "
        "A legacy media link and an authenticated V2 job download are different contracts."
    )
    spec["paths"] = {path: value for path, value in spec["paths"].items() if path.startswith("/v1/")}
    components = spec.get("components", {})
    schemas = components.get("schemas", {})
    pending = _schema_refs(spec["paths"])
    used: set[str] = set()
    while pending:
        name = pending.pop()
        if name not in used:
            used.add(name)
            pending.update(_schema_refs(schemas[name]) - used)
    if schemas:
        components["schemas"] = {name: value for name, value in schemas.items() if name in used}
    # Include only security schemes actually used by customer operations.
    methods = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}
    requirements = [
        requirement for path in spec["paths"].values() for method, operation in path.items()
        if method in methods for requirement in operation.get("security", spec.get("security", []))
    ]
    security = components.get("securitySchemes", {})
    if security:
        schemes_used = {name for requirement in requirements for name in requirement}
        components["securitySchemes"] = {name: value for name, value in security.items() if name in schemes_used}
    return spec


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify the export without changing files")
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT / "src"))
    encoded = (json.dumps(customer_openapi(), ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    if args.check:
        if not DEST.is_file() or DEST.read_bytes() != encoded:
            print("Customer OpenAPI is stale. Run scripts/export_muse_v2_openapi.py.", file=sys.stderr)
            return 1
    else:
        DEST.write_bytes(encoded)
    print(f"{DEST.relative_to(ROOT)}: {'verified' if args.check else 'exported'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
