"""A small, unambiguous subset of Hermes front matter. Never construct YAML objects."""

import re
import unicodedata
from dataclasses import dataclass

from .native_package import SLUG


@dataclass(frozen=True)
class Document:
    name: str
    description: str
    instructions: str


def scalar(value: str) -> str:
    if value[:1] in {"'", '"'}:
        if len(value) < 2 or value[-1] != value[0] or value[0] in value[1:-1]:
            raise ValueError("invalid_quoted_value")
        return value[1:-1]
    if not value or value[0] in "-?:,[]{}#&*!|>'\"%@\x60" or ": " in value or "#" in value:
        raise ValueError("invalid_plain_value")
    if (
        value.endswith(":")
        or value.lower() in {"true", "false", "null", "yes", "no", "on", "off", "~", "y", "n"}
        or not any(c.isalpha() for c in value)
    ):
        raise ValueError("text_required")
    return value


def document(source: str) -> Document:
    """Parse metadata for validation only. The signed bytes are never rewritten."""
    text = source.removeprefix("\ufeff").replace("\r\n", "\n")
    if "\r" in text or not text.startswith("---\n"):
        raise ValueError("invalid_header")
    header, sep, body = text[4:].partition("\n---\n")
    if (
        not sep
        or len(header.encode()) > 2048
        or not body.strip()
        or re.search(r"(?m)^\s*(?:---|\.\.\.)\s*$", body)
    ):
        raise ValueError("invalid_document")
    fields: dict[str, str] = {}
    for line in header.split("\n"):
        if not line.strip():
            continue
        key, colon, raw = line.partition(":")
        if (
            not colon
            or not raw.startswith(" ")
            or key not in {"name", "description"}
            or key in fields
        ):
            raise ValueError("invalid_header_key")
        value = scalar(raw.strip(" "))
        if (
            not value.strip()
            or any(unicodedata.category(c).startswith("C") or c in "\u2028\u2029" for c in value)
            or "\\" in value
        ):
            raise ValueError("invalid_header_value")
        fields[key] = value
    if (
        not SLUG.fullmatch(fields.get("name", ""))
        or not 1 <= len(fields.get("description", "")) <= 600
    ):
        raise ValueError("missing_skill_fields")
    return Document(fields["name"], fields["description"], body)
