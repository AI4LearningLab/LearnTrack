"""JSON-schema helpers for provider structured-output modes.

OpenAI strict mode and Anthropic `output_config.format` both expect closed object schemas
(`additionalProperties: false`, all properties required). Pydantic's default schema does not
set these, so we derive a strict copy. Application-level validation still happens afterwards
with the original Pydantic model.
"""
from __future__ import annotations

import copy
from typing import Any

from pydantic import BaseModel


def strict_json_schema(model: type[BaseModel]) -> dict[str, Any]:
    schema = copy.deepcopy(model.model_json_schema())

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node["properties"].keys())
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(schema)
    return schema
