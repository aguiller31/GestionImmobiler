from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
import re
from typing import Any

from pydantic import ValidationError

from app.schemas.import_v1 import ImportEnvelope, SECTION_MODELS


DEFAULT_MAX_IMPORT_BYTES = 5 * 1024 * 1024
MAX_MONEY_EUR = Decimal("92233720368547758.07")
_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*\r?\n?(.*?)\r?\n?\s*```\s*$", re.IGNORECASE | re.DOTALL)


@dataclass
class ParsedImport:
    data: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def euros_to_cents(value: Decimal | None) -> int | None:
    if value is None:
        return None
    if not value.is_finite() or value < 0 or value > MAX_MONEY_EUR:
        raise ValueError("Euro amount is out of range.")
    try:
        return int((value * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except InvalidOperation as exc:
        raise ValueError("Euro amount is out of range.") from exc


def percent_to_basis_points(value: Decimal | None) -> int | None:
    if value is None:
        return None
    if not value.is_finite() or value < 0 or value > MAX_MONEY_EUR:
        raise ValueError("Interest rate is out of range.")
    try:
        return int((value * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except InvalidOperation as exc:
        raise ValueError("Interest rate is out of range.") from exc


def has_import_content(value: Any) -> bool:
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {"confidence", "source", "__source_index"}:
                continue
            if key == "kind" and item in {"apartment", "works", "person"}:
                continue
            if has_import_content(item):
                return True
        return False
    if isinstance(value, list):
        return any(has_import_content(item) for item in value)
    return value not in (None, "")


def _format_error(path: str, error: dict[str, Any]) -> str:
    location = ".".join(str(part) for part in error["loc"])
    reason = error["msg"]
    if reason.startswith("Value error, "):
        reason = reason.removeprefix("Value error, ")
    return f"{path}.{location}: {reason}" if location else f"{path}: {reason}"


def _unknown_keys(value: Any, model, path: str) -> list[str]:
    if not isinstance(value, dict):
        return []
    fields = model.model_fields
    warnings = [
        f"{path}.{key}: unknown key"
        for key in value
        if key not in fields
    ]
    for key, field_info in fields.items():
        if key not in value:
            continue
        annotation = field_info.annotation
        nested_model = getattr(annotation, "__pydantic_model__", None)
        if nested_model is None and hasattr(annotation, "model_fields"):
            nested_model = annotation
        if nested_model is not None:
            warnings.extend(_unknown_keys(value[key], nested_model, f"{path}.{key}"))
        elif isinstance(value[key], list):
            item_model = getattr(annotation, "__args__", ())
            item_model = item_model[0] if item_model else None
            if hasattr(item_model, "model_fields"):
                for index, item in enumerate(value[key]):
                    warnings.extend(_unknown_keys(item, item_model, f"{path}.{key}[{index}]"))
    return warnings


def parse_import(raw: str | bytes, max_bytes: int = DEFAULT_MAX_IMPORT_BYTES) -> ParsedImport:
    result = ParsedImport()
    if isinstance(raw, str):
        text = raw.lstrip("\ufeff")
        encoded_size = len(text.encode("utf-8"))
    else:
        if len(raw) > max_bytes:
            result.errors.append(f"JSON exceeds the {max_bytes // (1024 * 1024)} MiB limit.")
            return result
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            result.errors.append("Input must be valid UTF-8 JSON.")
            return result
        encoded_size = len(raw)
    if encoded_size > max_bytes:
        result.errors.append(f"JSON exceeds the {max_bytes // (1024 * 1024)} MiB limit.")
        return result

    match = _FENCE_RE.fullmatch(text)
    if match:
        text = match.group(1)
    try:
        raw_data = json.loads(text, parse_float=Decimal, parse_int=int)
    except (json.JSONDecodeError, ValueError) as exc:
        result.errors.append(f"Invalid JSON: {exc}")
        return result
    if not isinstance(raw_data, dict):
        result.errors.append("$: expected a JSON object")
        return result
    if raw_data.get("schema") != "gestion-locative/1":
        result.errors.append("schema: expected 'gestion-locative/1'")
        return result

    result.warnings.extend(
        f"{key}: unknown key" for key in raw_data
        if key not in ImportEnvelope.model_fields and key != "schema"
    )
    parsed: dict[str, Any] = {"schema": "gestion-locative/1"}
    for section, model in SECTION_MODELS.items():
        if section not in raw_data:
            continue
        section_value = raw_data[section]
        if section == "property":
            if section_value is None:
                parsed[section] = None
                continue
            result.warnings.extend(_unknown_keys(section_value, model, section))
            try:
                parsed[section] = model.model_validate(section_value).model_dump(mode="python")
            except ValidationError as exc:
                result.errors.extend(_format_error(section, error) for error in exc.errors())
            continue
        if section_value is None:
            continue
        if not isinstance(section_value, list):
            result.errors.append(f"{section}: expected an array")
            continue
        valid_items = []
        for index, item in enumerate(section_value):
            path = f"{section}[{index}]"
            result.warnings.extend(_unknown_keys(item, model, path))
            try:
                validated_model = model.model_validate(item)
                validated = validated_model.model_dump(mode="python")
                if isinstance(item, dict):
                    empty_placeholder = not has_import_content(item)
                else:
                    empty_placeholder = False
                requirements = {
                    "key_infos": ("label",),
                    "tenants": ("name", "lease_start", "rent_eur", "charges_eur", "deposit_eur"),
                    "events": ("kind", "date", "title"),
                    "loan_applications": ("bank_name",),
                    "contacts": ("display_name",),
                }.get(section, ())
                missing = [
                    key for key in requirements
                    if getattr(validated_model, key, None) in (None, "")
                ]
                if missing and not empty_placeholder:
                    result.errors.extend(f"{path}.{key}: required value is missing" for key in missing)
                    continue
                validated["__source_index"] = index
                valid_items.append(validated)
            except ValidationError as exc:
                result.errors.extend(_format_error(path, error) for error in exc.errors())
            except (TypeError, ValueError) as exc:
                result.errors.append(f"{path}: {exc}")
        parsed[section] = valid_items
    result.data = parsed
    return result
