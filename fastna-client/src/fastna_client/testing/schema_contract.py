"""Validate replies against the official OpenAPI schemas, offline.

The schemas reference each other by $id URL and, in places, by '#/components/...' paths that only work
inside the OpenAPI document. We register every schema under its $id and rewrite the in-document paths
so the validator never touches the network.
"""

from __future__ import annotations

import copy
import json
from importlib import resources


def load_openapi() -> dict:
    """The OpenAPI file recorded from the live service on 2026-12-02 (packaged with the client)."""
    data = resources.files("fastna_client.testing") / "data" / "openapi_2026-12-02.json"
    return json.loads(data.read_text(encoding="utf8"))


def build_validators(openapi: dict | None = None) -> dict:
    """Validators keyed "request" (a GET /api/{id} reply) and "results". Needs the optional jsonschema package."""
    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource
    from referencing.jsonschema import DRAFT202012

    openapi = openapi or load_openapi()
    schemas = openapi["components"]["schemas"]
    rewrites = {
        "Results": ("#/components/schemas/Results/$definitions/", "#/$definitions/"),
        "TaxonomyResults": (
            "#/components/schemas/TaxonomyResults/$definitions/",
            "#/$definitions/",
        ),
    }
    docs: dict[str, dict] = {}
    for name in ("Rest Response", "Results", "TaxonomyResults"):
        text = json.dumps(copy.deepcopy(schemas[name]))
        if name in rewrites:
            old, new = rewrites[name]
            text = text.replace(old, new)
        docs[name] = json.loads(text)
    registry = Registry()
    for doc in docs.values():
        registry = registry.with_resource(
            doc["$id"], Resource.from_contents(doc, default_specification=DRAFT202012)
        )
    return {
        "request": Draft202012Validator(docs["Rest Response"], registry=registry),
        "results": Draft202012Validator(docs["Results"], registry=registry),
    }
