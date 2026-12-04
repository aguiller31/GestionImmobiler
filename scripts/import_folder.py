#!/usr/bin/env python
from __future__ import annotations

import argparse
import csv
import ctypes
import hashlib
import mimetypes
import os
import re
import sys
import tomllib
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any

sys.dont_write_bytecode = True

from sqlmodel import select

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.models import (
    ApplicationDocument,
    Document,
    DocumentCategory,
    DocumentTag,
    LoanApplication,
    LoanStatus,
    Property,
    PropertyKind,
    Tag,
    User,
)
from app.services import applications, documents, folders, properties
from app.services import library
from app.services.text import normalize


CHUNK_SIZE = 1024 * 1024
DEFAULT_MAPPING = Path(__file__).with_name("import_mapping.toml")
IGNORED_NAMES = {"thumbs.db", "desktop.ini"}
FILLER_TOKENS = {"et", "ticket", "facture", "compressed", "compressedaverage", "copie"}
KNOWN_SUPPLIERS = (
    ("Conforama", "conforama"),
    ("Gifi", "gifi"),
    ("Leroy Merlin", "leroy merlin"),
    ("Centrakor", "centrakor"),
    ("Action", "action"),
    ("IDMarket", "idmarket"),
    ("Orpi", "orpi"),
    ("Casden", "casden"),
)


@dataclass(frozen=True)
class Rule:
    prefix: str
    prefix_parts: tuple[str, ...]
    values: dict[str, Any]
    priority: int
    order: int


@dataclass(frozen=True)
class KeywordRule:
    terms: tuple[str, ...]
    values: dict[str, Any]
    priority: int
    substring: bool
    order: int


@dataclass(frozen=True)
class MappingDefinition:
    properties: dict[str, dict[str, Any]]
    applications: dict[str, dict[str, Any]]
    rules: tuple[Rule, ...]
    keywords: tuple[KeywordRule, ...]
    fillers: frozenset[str]


@dataclass
class FileRecord:
    path: Path
    relative_path: str
    raw_name: str
    sha256: str
    size_bytes: int
    display_name: str
    doc_date: date | None
    supplier: str | None
    name_flags: set[str]
    assignment: dict[str, Any]


@dataclass
class ImportGroup:
    property_key: str
    sha256: str
    records: list[FileRecord] = field(default_factory=list)
    folder: str | None = None
    category: str | None = None
    tags: set[str] = field(default_factory=set)
    sensitive: bool = False
    applications: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    section_scores: dict[tuple[str, str], tuple[int, int, int]] = field(default_factory=dict)
    display_name: str = ""
    doc_date: date | None = None
    supplier: str | None = None
    flags: set[str] = field(default_factory=set)
    near_notes: list[str] = field(default_factory=list)
    folder_candidates: list[tuple[str, tuple[int, int, int], str]] = field(default_factory=list)
    category_candidates: list[tuple[str, tuple[int, int, int], str]] = field(default_factory=list)


def _parts(value: str) -> tuple[str, ...]:
    return tuple(normalize(part) for part in value.replace("\\", "/").split("/") if part)


def load_mapping(path: Path) -> MappingDefinition:
    with path.open("rb") as source:
        raw = tomllib.load(source)

    property_defs = {item["key"]: item for item in raw.get("properties", [])}
    application_defs = {item["key"]: item for item in raw.get("applications", [])}
    if not property_defs:
        raise ValueError("Le mapping doit définir au moins un bien.")
    for key, item in property_defs.items():
        try:
            PropertyKind(item["kind"])
        except (KeyError, ValueError) as exc:
            raise ValueError(f"Type invalide pour le bien {key!r}.") from exc
    if any(
        item.get("parent") is not None and item.get("parent") not in property_defs
        for item in property_defs.values()
    ):
        raise ValueError("Le mapping référence un bien parent inexistant.")
    for item in application_defs.values():
        if item.get("property") not in property_defs:
            raise ValueError(f"Bien invalide pour la demande {item.get('key')!r}.")
        try:
            LoanStatus(item["status"])
        except (KeyError, ValueError) as exc:
            raise ValueError(f"Statut invalide pour la demande {item.get('key')!r}.") from exc

    rules = []
    for order, item in enumerate(raw.get("rules", [])):
        prefix = str(item["prefix"])
        prefix_parts = _parts(prefix)
        if not prefix_parts:
            raise ValueError("Le préfixe d’une règle ne peut pas être vide.")
        values = {key: value for key, value in item.items() if key != "prefix"}
        if values.get("property") not in (None, *property_defs):
            raise ValueError(f"Bien invalide dans la règle {prefix!r}.")
        if values.get("application") not in (None, *application_defs):
            raise ValueError(f"Demande invalide dans la règle {prefix!r}.")
        if any(key not in property_defs for key in values.get("also", [])):
            raise ValueError(f"Bien invalide dans le champ also de la règle {prefix!r}.")
        if not isinstance(values.get("tags", []), list):
            raise ValueError(f"Les tags doivent être une liste dans la règle {prefix!r}.")
        if values.get("category") is not None:
            try:
                DocumentCategory(values["category"])
            except ValueError as exc:
                raise ValueError(f"Catégorie invalide dans la règle {prefix!r}.") from exc
        rules.append(
            Rule(prefix, prefix_parts, values, int(values.get("priority", 100)), order)
        )

    keywords = []
    for order, item in enumerate(raw.get("keywords", [])):
        terms = tuple(
            normalize(str(term)).replace("'", " ")
            for term in item.get("terms", [])
        )
        if not terms:
            raise ValueError("Chaque règle de mots-clés doit avoir au moins un terme.")
        if item.get("category") is not None:
            try:
                DocumentCategory(item["category"])
            except ValueError as exc:
                raise ValueError("Catégorie invalide dans une règle de mots-clés.") from exc
        keywords.append(
            KeywordRule(
                terms=terms,
                values={key: value for key, value in item.items() if key not in {"terms", "priority", "substring"}},
                priority=int(item.get("priority", 50)),
                substring=bool(item.get("substring", False)),
                order=order,
            )
        )

    fillers = frozenset(
        normalize(str(token))
        for token in raw.get("near_duplicate_filler_tokens", sorted(FILLER_TOKENS))
    )
    return MappingDefinition(
        properties=property_defs,
        applications=application_defs,
        rules=tuple(rules),
        keywords=tuple(keywords),
        fillers=fillers,
    )


def clean_display_name(raw_name: str) -> tuple[str, date | None, set[str]]:
    name = raw_name
    flags: set[str] = set()

    match = re.match(r"^(.*\.[A-Za-z0-9]{1,10})\s+(?:2|3|4)$", name)
    if match:
        name = match.group(1)
        flags.add("renamed")

    stem, suffix = os.path.splitext(name)
    while True:
        duplicate = re.search(r"(?i)(\.[a-z0-9]{1,10})$", stem)
        if duplicate is None or duplicate.group(1).casefold() != suffix.casefold():
            break
        stem = stem[: -len(duplicate.group(1))]
        flags.add("renamed")

    if not suffix:
        repaired = re.match(r"(?i)^(.*\d{4})pdf$", name)
        if repaired:
            stem, suffix = repaired.group(1), ".pdf"
            flags.add("renamed")
        else:
            stem = name
    else:
        suffix = suffix.casefold()
        stem = stem.rstrip()
        if name != f"{stem}{suffix}":
            flags.add("renamed")

    compressed_suffix = re.search(
        r"(?i)(?:_compressedaverage|_compressed|\s+\(\d+\)|\s+[234])$", stem
    )
    if compressed_suffix:
        stem = stem[: compressed_suffix.start()].rstrip()
        flags.add("renamed")

    while suffix:
        duplicate = re.search(r"(?i)(\.[a-z0-9]{1,10})$", stem)
        if duplicate is None or duplicate.group(1).casefold() != suffix.casefold():
            break
        stem = stem[: -len(duplicate.group(1))]
        flags.add("renamed")

    prefix_removed = re.sub(r"^\d+\s+(?=[^\W\d_])", "", stem, count=1)
    if prefix_removed != stem:
        stem = prefix_removed
        flags.add("renamed")

    parsed_date: date | None = None
    date_match: re.Match[str] | None = None
    full_patterns = (
        (r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)", "ymd"),
        (r"(?<!\d)(\d{2})[.-](\d{2})[.-](\d{4})(?!\d)", "dmy"),
    )
    for pattern, kind in full_patterns:
        candidate = re.search(pattern, stem)
        if candidate is None:
            continue
        parts = [int(value) for value in candidate.groups()]
        try:
            parsed_date = date(*parts) if kind == "ymd" else date(parts[2], parts[1], parts[0])
        except ValueError:
            continue
        date_match = candidate
        break

    incomplete = False
    if parsed_date is None:
        incomplete = bool(re.search(r"(?<!\d)\d{1,2}[.-]\d{4}(?!\d)", stem))
        period = re.search(r"(?<!\d)(0?[1-9]|1[0-2])[ .](\d{4})(?!\d)", stem)
        if period:
            parsed_date = date(int(period.group(2)), int(period.group(1)), 1)
        else:
            quarter = re.search(r"(?i)(?<!\w)([1-4])(?:er|e)?\s+tri(?:mestre)?\s+(\d{4})(?!\d)", stem)
            if quarter:
                month = (int(quarter.group(1)) - 1) * 3 + 1
                parsed_date = date(int(quarter.group(2)), month, 1)
            else:
                compact = re.search(r"(?<!\d)(\d{4})(\d{2})(\d{2})(?!\d)", stem)
                if compact:
                    try:
                        parsed_date = date(*(int(value) for value in compact.groups()))
                    except ValueError:
                        pass

    if incomplete:
        flags.add("date incomplete")
    if date_match is not None:
        remainder = (stem[: date_match.start()] + stem[date_match.end() :]).strip(" _-,.")
        if remainder and not remainder.isdigit():
            stem = f"{parsed_date.isoformat()} {remainder}"
            flags.add("renamed")
    display_name = f"{stem}{suffix}"
    if display_name != raw_name:
        flags.add("renamed")
    return display_name, parsed_date, flags


def _supplier_from_name(name: str) -> str | None:
    normalized_name = normalize(name)
    for label, term in KNOWN_SUPPLIERS:
        if re.search(rf"(?<!\w){re.escape(term)}(?!\w)", normalized_name):
            return label
    return None


def _matches_keyword(name: str, keyword: KeywordRule) -> bool:
    split_name = re.sub(r"(?<=[a-zà-öø-ÿ0-9])(?=[A-ZÀ-Þ])", " ", name)
    normalized_name = normalize(split_name).replace("'", " ")
    for term in keyword.terms:
        if keyword.substring:
            if term in normalized_name:
                return True
        elif re.search(rf"(?<!\w){re.escape(term)}(?!\w)", normalized_name):
            return True
    return False


def _next_folder(relative_path: str, prefix_parts: tuple[str, ...]) -> str | None:
    parts = relative_path.split("/")
    if len(parts) <= len(prefix_parts):
        return None
    next_part = parts[len(prefix_parts)]
    if len(parts) == len(prefix_parts) + 1:
        return None
    return next_part


def resolve_rules(
    relative_path: str, display_name: str, mapping: MappingDefinition
) -> dict[str, Any]:
    path_parts = _parts(relative_path)
    matching = [
        rule
        for rule in mapping.rules
        if path_parts[: len(rule.prefix_parts)] == rule.prefix_parts
    ]

    def path_value(key: str) -> Any:
        candidates = [
            rule
            for rule in matching
            if rule.values.get(key) is not None and rule.values.get(key) != ""
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda rule: (rule.priority, len(rule.prefix_parts), -rule.order)).values[key]

    keywords = [item for item in mapping.keywords if _matches_keyword(display_name, item)]
    result: dict[str, Any] = {
        "property": path_value("property"),
        "folder": path_value("folder"),
        "category": path_value("category"),
        "tags": set(),
        "applications": defaultdict(set),
        "section_scores": {},
        "sensitive": False,
    }
    for field_name in ("folder", "category"):
        candidates = [
            rule
            for rule in matching
            if rule.values.get(field_name) is not None and rule.values.get(field_name) != ""
        ]
        if candidates:
            result[f"{field_name}_source"] = "path"
            result[f"{field_name}_score"] = _rule_score(max(candidates, key=_rule_score))
        else:
            keyword_candidates = [
                keyword
                for keyword in keywords
                if keyword.values.get(field_name) is not None
            ]
            if keyword_candidates:
                winner = max(
                    keyword_candidates,
                    key=lambda item: (item.priority, -item.order),
                )
                result[f"{field_name}_score"] = (winner.priority, 0, -winner.order)
                result[f"{field_name}_source"] = "keyword"
    if not result["folder"]:
        result["folder"] = _keyword_value(keywords, "folder")
    if not result["category"]:
        result["category"] = _keyword_value(keywords, "category")

    application_keys = {
        rule.values["application"]
        for rule in matching
        if rule.values.get("application")
    }
    for application_key in application_keys:
        result["applications"].setdefault(application_key, set())

    for rule in matching:
        result["tags"].update(rule.values.get("tags", []))
        if rule.values.get("tag_from") == "@next_folder":
            tag = _next_folder(relative_path, rule.prefix_parts)
            if tag:
                result["tags"].add(tag)
        section_value = rule.values.get("section")
        if section_value:
            application_keys_for_section = (
                {rule.values["application"]}
                if rule.values.get("application")
                else application_keys
            )
            section = (
                _next_folder(relative_path, rule.prefix_parts)
                if section_value == "@next_folder"
                else section_value
            )
            if section:
                for key in application_keys_for_section:
                    result["applications"][key].add(section)
                    score = (rule.priority, len(rule.prefix_parts), -rule.order)
                    current = result["section_scores"].get((key, section))
                    if current is None or score > current:
                        result["section_scores"][(key, section)] = score
        result["sensitive"] = result["sensitive"] or bool(rule.values.get("sensitive", False))

    for keyword in keywords:
        result["sensitive"] = result["sensitive"] or bool(keyword.values.get("sensitive", False))

    result["property_keys"] = set()
    if result["property"]:
        result["property_keys"].add(result["property"])
    for rule in matching:
        if rule.values.get("also"):
            result["property_keys"].update(rule.values["also"])
    result["tags"] = {tag for tag in result["tags"] if str(tag).strip()}
    return result


def _keyword_value(matches: list[KeywordRule], key: str) -> Any:
    candidates = [
        item for item in matches
        if item.values.get(key) is not None and item.values.get(key) != ""
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda item: (item.priority, -item.order)).values[key]


def _long_path(path: Path) -> Path:
    if os.name != "nt":
        return path
    value = str(path.absolute())
    if len(value) < 248 or value.startswith("\\\\?\\"):
        return path
    if value.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + value[2:])
    return Path("\\\\?\\" + value)


def _walk_files(source: Path):
    stack: list[tuple[Path, tuple[str, ...]]] = [(source, ())]
    while stack:
        directory, relative_parts = stack.pop()
        children = []
        with os.scandir(_long_path(directory)) as entries:
            for entry in entries:
                relative = (*relative_parts, entry.name)
                if entry.is_symlink():
                    yield Path(entry.path), relative, "symlink"
                elif entry.is_dir(follow_symlinks=False):
                    children.append((Path(entry.path), relative))
                else:
                    ignored = _ignored_reason(entry.name)
                    if ignored:
                        yield Path(entry.path), relative, ignored
                    elif entry.is_file(follow_symlinks=False):
                        yield Path(entry.path), relative, None
        stack.extend(reversed(sorted(children, key=lambda item: item[1])))


def _ignored_reason(name: str) -> str | None:
    lowered = name.casefold()
    if lowered in IGNORED_NAMES:
        return "ignored"
    if name.startswith("~$"):
        return "ignored"
    if lowered.endswith(".tmp") or lowered.endswith(".zip"):
        return "ignored"
    return None


def _hash_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with _long_path(path).open("rb") as source:
        while True:
            chunk = source.read(CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def scan_source(source: Path, mapping: MappingDefinition) -> tuple[list[FileRecord], list[dict[str, str]], dict[str, int]]:
    records = []
    ignored = []
    first_path_by_hash: dict[str, str] = {}
    summary = {
        "scanned": 0,
        "unique_hashes": 0,
        "exact_duplicates": 0,
        "bytes_saved": 0,
        "unassigned": 0,
    }
    for path, relative_parts, ignored_reason in _walk_files(source):
        relative_path = "/".join(relative_parts)
        if ignored_reason:
            ignored.append({"source_path": relative_path, "reason": ignored_reason})
            continue
        sha256, size = _hash_file(path)
        summary["scanned"] += 1
        if sha256 in first_path_by_hash:
            summary["exact_duplicates"] += 1
            summary["bytes_saved"] += size
        else:
            first_path_by_hash[sha256] = relative_path
            summary["unique_hashes"] += 1

        raw_name = relative_parts[-1]
        display_name, doc_date, name_flags = clean_display_name(raw_name)
        assignment = resolve_rules(relative_path, display_name, mapping)
        if not assignment["property_keys"]:
            summary["unassigned"] += 1
        records.append(
            FileRecord(
                path=path,
                relative_path=relative_path,
                raw_name=raw_name,
                sha256=sha256,
                size_bytes=size,
                display_name=display_name,
                doc_date=doc_date,
                supplier=_supplier_from_name(display_name),
                name_flags=name_flags,
                assignment=assignment,
            )
        )
    return records, ignored, summary


def build_groups(records: list[FileRecord], mapping: MappingDefinition) -> list[ImportGroup]:
    by_key: dict[tuple[str, str], ImportGroup] = {}
    for record in records:
        for property_key in record.assignment["property_keys"]:
            key = (property_key, record.sha256)
            group = by_key.setdefault(key, ImportGroup(property_key, record.sha256))
            group.records.append(record)
            group.tags.update(record.assignment["tags"])
            group.sensitive = group.sensitive or record.assignment["sensitive"]
            for application_key, sections in record.assignment["applications"].items():
                if mapping.applications[application_key]["property"] != property_key:
                    continue
                group.applications[application_key].update(sections)
            for section_key, score in record.assignment["section_scores"].items():
                current = group.section_scores.get(section_key)
                if current is None or score > current:
                    group.section_scores[section_key] = score

            folder = record.assignment["folder"]
            if folder:
                group.folder_candidates.append(
                    (
                        record.assignment["folder_source"],
                        record.assignment["folder_score"],
                        folder,
                    )
                )
            category = record.assignment["category"]
            if category:
                group.category_candidates.append(
                    (
                        record.assignment["category_source"],
                        record.assignment["category_score"],
                        category,
                    )
                )

    groups = sorted(by_key.values(), key=lambda item: (item.property_key, item.records[0].relative_path))
    for group in groups:
        group.folder = _best_candidate(group.folder_candidates)
        group.category = _best_candidate(group.category_candidates)
        if group.category is None and group.folder:
            property_kind = mapping.properties[group.property_key]["kind"]
            group.category = _folder_template_category(property_kind, group.folder)
        group.records.sort(key=lambda item: item.relative_path.casefold())
        chosen = group.records[0]
        group.display_name = chosen.display_name
        group.doc_date = next((record.doc_date for record in group.records if record.doc_date), None)
        group.supplier = next((record.supplier for record in group.records if record.supplier), None)
        for record in group.records:
            group.flags.update(record.name_flags)
        if not group.folder:
            group.flags.add("unfiled")

    collision_counts: dict[tuple[str, str | None, str], int] = {}
    for group in groups:
        key = (group.property_key, group.folder, normalize(group.display_name))
        number = collision_counts.get(key, 0) + 1
        collision_counts[key] = number
        if number > 1:
            group.display_name = _with_collision_suffix(group.display_name, number)
            group.flags.update({"renamed", "name collision"})

    by_property_tokens: dict[str, dict[frozenset[str], list[ImportGroup]]] = defaultdict(lambda: defaultdict(list))
    for group in groups:
        tokens = _filename_tokens(group.display_name, mapping.fillers)
        if tokens:
            by_property_tokens[group.property_key][tokens].append(group)
    for token_map in by_property_tokens.values():
        for same_tokens in token_map.values():
            if len({item.sha256 for item in same_tokens}) < 2:
                continue
            for group in same_tokens:
                others = [item for item in same_tokens if item.sha256 != group.sha256]
                group.flags.add("near duplicate")
                group.near_notes.extend(
                    f"version possible de {item.display_name}" for item in others
                )
    return groups


def _best_candidate(candidates: list[tuple[str, tuple[int, int, int], str]]) -> str | None:
    if not candidates:
        return None
    path_candidates = [item for item in candidates if item[0] == "path"]
    selected = path_candidates or candidates
    return max(selected, key=lambda item: item[1])[2]


def _with_collision_suffix(name: str, number: int) -> str:
    path = PurePosixPath(name)
    return f"{path.stem} ({number}){path.suffix}"


def _filename_tokens(name: str, fillers: frozenset[str]) -> frozenset[str]:
    return frozenset(
        token
        for token in re.findall(r"\w+", normalize(name))
        if token not in fillers
    )


@lru_cache(maxsize=1)
def _folder_template_categories() -> dict[tuple[str, tuple[str, ...]], str]:
    template_path = PROJECT_ROOT / "app" / "data" / "folder_templates.toml"
    with template_path.open("rb") as source:
        templates = tomllib.load(source)
    categories = {}
    for property_kind, definition in templates.items():
        for item in definition.get("folders", []):
            category = item.get("category")
            if not category:
                continue
            parts = item["path"].split("/")
            for index in range(1, len(parts) + 1):
                categories[(property_kind, _parts("/".join(parts[:index])))] = category
    return categories


def _folder_template_category(property_kind: str, folder_path: str) -> str | None:
    parts = _parts(folder_path)
    defaults = _folder_template_categories()
    for index in range(len(parts), 0, -1):
        category = defaults.get((property_kind, parts[:index]))
        if category:
            return category
    return None


def _rule_score(rule: Rule) -> tuple[int, int, int]:
    return rule.priority, len(rule.prefix_parts), -rule.order


def _add_scores_to_assignment(relative_path: str, assignment: dict[str, Any], mapping: MappingDefinition) -> None:
    path_parts = _parts(relative_path)
    matching = [
        rule for rule in mapping.rules
        if path_parts[: len(rule.prefix_parts)] == rule.prefix_parts
    ]
    for field_name in ("folder", "category"):
        candidates = [
            rule for rule in matching
            if rule.values.get(field_name) is not None and rule.values.get(field_name) != ""
        ]
        if candidates:
            winner = max(candidates, key=_rule_score)
            assignment[f"{field_name}_score"] = _rule_score(winner)
            continue
        keyword_candidates = [
            keyword for keyword in mapping.keywords
            if _matches_keyword(assignment.get("_display_name", ""), keyword)
            and keyword.values.get(field_name) is not None
        ]
        if keyword_candidates:
            winner = max(keyword_candidates, key=lambda item: (item.priority, -item.order))
            assignment[f"{field_name}_score"] = (winner.priority, 0, -winner.order)


def _with_assignment_scores(records: list[FileRecord], mapping: MappingDefinition) -> None:
    for record in records:
        record.assignment["_display_name"] = record.display_name
        _add_scores_to_assignment(record.relative_path, record.assignment, mapping)


def _report_rows(
    records: list[FileRecord],
    ignored: list[dict[str, str]],
    groups: list[ImportGroup],
    first_path_by_hash: dict[str, str],
    apply_statuses: dict[tuple[str, str], str] | None = None,
) -> list[dict[str, str]]:
    rows = []
    for group in groups:
        first_path = first_path_by_hash[group.sha256]
        app_sections = []
        for app_key, sections in sorted(group.applications.items()):
            section_text = ", ".join(sorted(sections, key=normalize))
            app_sections.append(f"{app_key}: {section_text}" if section_text else app_key)
        for record in group.records:
            duplicate_of = "" if record.relative_path == first_path else first_path
            flags = set(group.flags)
            flags.update(record.name_flags)
            status = (
                "duplicate"
                if duplicate_of
                else (apply_statuses or {}).get((group.property_key, group.sha256), "dry-run")
            )
            rows.append(
                {
                    "source paths": record.relative_path,
                    "hash": record.sha256,
                    "duplicate of": duplicate_of,
                    "property": group.property_key,
                    "display name": group.display_name,
                    "folder": group.folder or "",
                    "category": group.category or DocumentCategory.OTHER.value,
                    "tags": ", ".join(sorted(group.tags, key=normalize)),
                    "applications/sections": "; ".join(app_sections),
                    "doc_date": group.doc_date.isoformat() if group.doc_date else "",
                    "supplier": group.supplier or "",
                    "sensitive": "yes" if group.sensitive else "no",
                    "flags": ", ".join(sorted(flags)),
                    "status": status,
                }
            )
    grouped_record_ids = {
        id(record) for group in groups for record in group.records
    }
    for record in records:
        if id(record) in grouped_record_ids:
            continue
        flags = set(record.name_flags)
        flags.add("unfiled")
        duplicate_of = "" if record.relative_path == first_path_by_hash[record.sha256] else first_path_by_hash[record.sha256]
        rows.append(
            {
                "source paths": record.relative_path,
                "hash": record.sha256,
                "duplicate of": duplicate_of,
                "property": "",
                "display name": record.display_name,
                "folder": "",
                "category": "",
                "tags": "",
                "applications/sections": "",
                "doc_date": record.doc_date.isoformat() if record.doc_date else "",
                "supplier": record.supplier or "",
                "sensitive": "",
                "flags": ", ".join(sorted(flags)),
                "status": "unassigned",
            }
        )
    for item in ignored:
        rows.append(
            {
                "source paths": item["source_path"],
                "hash": "",
                "duplicate of": "",
                "property": "",
                "display name": "",
                "folder": "",
                "category": "",
                "tags": "",
                "applications/sections": "",
                "doc_date": "",
                "supplier": "",
                "sensitive": "",
                "flags": "ignored",
                "status": item["reason"],
            }
        )
    return sorted(rows, key=lambda item: (item["source paths"].casefold(), item["property"]))


def write_report(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = [
        "source paths", "hash", "duplicate of", "property", "display name",
        "folder", "category", "tags", "applications/sections", "doc_date",
        "supplier", "sensitive", "flags", "status",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=columns, delimiter=";")
        writer.writeheader()
        writer.writerows(rows)


def _ensure_properties_and_applications(
    session, mapping: MappingDefinition, user: User
) -> tuple[dict[str, Property], dict[str, LoanApplication], int, int]:
    property_map: dict[str, Property] = {}
    new_properties = 0
    remaining = set(mapping.properties)
    while remaining:
        progressed = False
        for key in list(remaining):
            definition = mapping.properties[key]
            parent_key = definition.get("parent")
            if parent_key and parent_key not in property_map:
                continue
            existing = [
                item for item in session.exec(select(Property)).all()
                if item.kind == PropertyKind(definition["kind"])
                and normalize(item.name) == normalize(definition["name"])
            ]
            if existing:
                property_ = existing[0]
                expected_parent = property_map[parent_key].id if parent_key else None
                if property_.parent_id != expected_parent:
                    raise ValueError(f"Le bien {definition['name']!r} existe avec un autre parent.")
            else:
                values = {
                    "kind": PropertyKind(definition["kind"]),
                    "name": definition["name"],
                    "address": definition["address"],
                    "parent_id": property_map[parent_key].id if parent_key else None,
                }
                property_ = properties.create_property(session, user.id, values)
                new_properties += 1
            property_map[key] = property_
            remaining.remove(key)
            progressed = True
        if not progressed:
            raise ValueError("Le mapping contient une boucle dans les biens parents.")

    application_map: dict[str, LoanApplication] = {}
    new_applications = 0
    for key, definition in mapping.applications.items():
        property_ = property_map[definition["property"]]
        candidates = session.exec(
            select(LoanApplication).where(LoanApplication.property_id == property_.id)
        ).all()
        existing = next(
            (item for item in candidates if normalize(item.bank_name) == normalize(definition["bank_name"])),
            None,
        )
        if existing is None:
            application = applications.create_application(
                session, property_.id, definition["bank_name"], template=True
            )
            application.status = LoanStatus(definition["status"])
            session.add(application)
            session.commit()
            new_applications += 1
        else:
            application = existing
        application_map[key] = application
    return property_map, application_map, new_properties, new_applications


def apply_groups(
    groups: list[ImportGroup],
    mapping: MappingDefinition,
    data_dir: Path,
    database_path: Path | None = None,
    library_root: Path | None = None,
) -> tuple[dict[tuple[str, str], str], dict[str, int]]:
    from sqlmodel import Session, select

    from app.db import create_db_engine, initialize_database

    if database_path is None:
        if data_dir is None:
            from app.config import load_settings

            data_dir = load_settings().data_dir
        database_path = data_dir / "app.db"
    if library_root is None:
        library_root = Path(
            os.getenv("APP_LIBRARY_DIR", str(data_dir / "library"))
        ).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    engine = create_db_engine(str(database_path))
    initialize_database(engine)
    statuses: dict[tuple[str, str], str] = {}
    counters = {
        "properties": 0,
        "applications": 0,
        "folders": 0,
        "documents": 0,
        "tags": 0,
        "sections": 0,
        "links": 0,
    }

    try:
        with Session(engine) as session:
            user = session.exec(select(User).order_by(User.id)).first()
            if user is None:
                raise ValueError("Créez d’abord un utilisateur dans l’application avant l’import.")
            property_map, application_map, new_properties, new_applications = (
                _ensure_properties_and_applications(session, mapping, user)
            )
            counters["properties"] = new_properties
            counters["applications"] = new_applications

            tag_map = {
                normalize(tag.name): tag
                for tag in session.exec(select(Tag)).all()
            }
            folder_map: dict[tuple[int, str], Any] = {}
            for group in groups:
                property_ = property_map[group.property_key]
                existing = session.exec(
                    select(Document).where(
                        Document.property_id == property_.id,
                        Document.sha256 == group.sha256,
                    )
                ).first()
                if existing is None:
                    source_record = group.records[0]
                    folder_id = None
                    folder = None
                    effective_category = None
                    if group.folder:
                        folder_key = (property_.id, normalize(group.folder))
                        folder = folder_map.get(folder_key)
                        if folder is None:
                            existing_folders = session.exec(
                                select(folders.Folder).where(
                                    folders.Folder.property_id == property_.id
                                )
                            ).all()
                            before = len(existing_folders)
                            folder = folders.ensure_path(
                                session,
                                property_.id,
                                group.folder,
                                default_category=group.category,
                                sensitive_default=group.sensitive,
                            )
                            refreshed = session.exec(
                                select(folders.Folder).where(
                                    folders.Folder.property_id == property_.id
                                )
                            ).all()
                            counters["folders"] += max(0, len(refreshed) - before)
                            folder_map[folder_key] = folder
                        folder_id = folder.id
                        effective_category, inherited_sensitive = folders.effective_defaults(session, folder)
                        group.sensitive = group.sensitive or inherited_sensitive
                    if group.category:
                        category = DocumentCategory(group.category)
                    else:
                        category = effective_category or DocumentCategory.OTHER

                    display_name = group.display_name
                    if len(display_name) > 200:
                        raise ValueError(f"Nom affiché trop long : {display_name!r}")
                    mime = mimetypes.guess_type(display_name, strict=False)[0] or "application/octet-stream"
                    with _long_path(source_record.path).open("rb") as source:
                        stored_hash, stored_size, stored_path, mtime_ns = library.save_upload(
                            source,
                            session,
                            property_,
                            folder,
                            source_record.raw_name,
                            sys.maxsize,
                            library_root=library_root,
                        )
                    if stored_hash != group.sha256 or stored_size != source_record.size_bytes:
                        stored_path.unlink(missing_ok=True)
                        raise RuntimeError(
                            f"Le fichier source a changé pendant l’import : {source_record.relative_path}"
                        )
                    document = Document(
                        property_id=property_.id,
                        folder_id=folder_id,
                        display_name=display_name,
                        original_name=stored_path.name,
                        sha256=group.sha256,
                        rel_path=stored_path.relative_to(library_root).as_posix(),
                        file_status="ok",
                        mime=mime,
                        size_bytes=group.records[0].size_bytes,
                        mtime_ns=mtime_ns,
                        category=category,
                        doc_date=group.doc_date,
                        supplier=group.supplier,
                        uploaded_by=user.id,
                        is_sensitive=group.sensitive,
                        notes="; ".join(group.near_notes) or None,
                    )
                    session.add(document)
                    try:
                        session.commit()
                    except Exception:
                        session.rollback()
                        stored_path.unlink(missing_ok=True)
                        raise
                    session.refresh(document)
                    counters["documents"] += 1
                    status = "imported"
                else:
                    document = existing
                    status = "existing"
                    if group.folder:
                        folder_key = (property_.id, normalize(group.folder))
                        folder = folder_map.get(folder_key)
                        if folder is None:
                            folder = folders.ensure_path(
                                session,
                                property_.id,
                                group.folder,
                                default_category=group.category,
                                sensitive_default=group.sensitive,
                            )
                            folder_map[folder_key] = folder
                        document.folder_id = folder.id
                    if group.category:
                        document.category = DocumentCategory(group.category)
                    document.is_sensitive = document.is_sensitive or group.sensitive
                    if group.doc_date and document.doc_date is None:
                        document.doc_date = group.doc_date
                    if group.supplier and document.supplier is None:
                        document.supplier = group.supplier
                    if group.near_notes and not document.notes:
                        document.notes = "; ".join(group.near_notes)
                    session.add(document)
                    session.commit()

                statuses[(group.property_key, group.sha256)] = status
                for tag_name in group.tags:
                    tag_key = normalize(tag_name)
                    tag = tag_map.get(tag_key)
                    if tag is None:
                        tag = Tag(name=tag_name)
                        session.add(tag)
                        session.flush()
                        tag_map[tag_key] = tag
                        counters["tags"] += 1
                    link = session.get(DocumentTag, (document.id, tag.id))
                    if link is None:
                        session.add(DocumentTag(document_id=document.id, tag_id=tag.id))
                        counters["links"] += 1
                session.commit()

                for application_key, section_names in group.applications.items():
                    application = application_map[application_key]
                    sections_by_name = {}
                    for section_name in sorted(section_names, key=normalize):
                        before = session.exec(
                            select(applications.ApplicationSection).where(
                                applications.ApplicationSection.application_id == application.id
                            )
                        ).all()
                        section = applications.get_or_create_section(
                            session, application, section_name
                        )
                        after = session.exec(
                            select(applications.ApplicationSection).where(
                                applications.ApplicationSection.application_id == application.id
                            )
                        ).all()
                        if len(after) > len(before):
                            counters["sections"] += 1
                        sections_by_name[section_name] = section
                    selected_section_name = None
                    if section_names:
                        selected_section_name = max(
                            section_names,
                            key=lambda value: (
                                group.section_scores.get(
                                    (application_key, value), (0, 0, 0)
                                ),
                                normalize(value),
                            ),
                        )
                    selected_section = (
                        sections_by_name.get(selected_section_name)
                        if selected_section_name
                        else None
                    )
                    before_link = session.exec(
                        select(ApplicationDocument).where(
                            ApplicationDocument.application_id == application.id,
                            ApplicationDocument.document_id == document.id,
                        )
                    ).first()
                    applications.attach_document(
                        session, application, document, selected_section
                    )
                    if before_link is None:
                        counters["links"] += 1
    finally:
        engine.dispose()
    return statuses, counters


def _peak_rss_bytes() -> int:
    if os.name == "nt":
        class ProcessMemoryCounters(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentProcess.argtypes = []
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi = ctypes.windll.psapi
        psapi.GetProcessMemoryInfo.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ProcessMemoryCounters),
            ctypes.c_ulong,
        ]
        psapi.GetProcessMemoryInfo.restype = ctypes.c_int
        if not psapi.GetProcessMemoryInfo(
            kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb
        ):
            raise OSError("Impossible de mesurer le pic de mémoire du processus.")
        return int(counters.PeakWorkingSetSize)

    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(peak if sys.platform == "darwin" else peak * 1024)


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _print_summary(
    scanned: dict[str, int],
    groups: list[ImportGroup],
    ignored: list[dict[str, str]],
    statuses: dict[tuple[str, str], str] | None,
    counters: dict[str, int] | None,
    report_path: Path | None,
    include_plan: bool = True,
) -> None:
    properties_count = len({group.property_key for group in groups})
    applications_count = len({key for group in groups for key in group.applications})
    sensitive_count = sum(group.sensitive for group in groups)
    unfiled_count = sum("unfiled" in group.flags for group in groups) + scanned["unassigned"]
    flagged_count = sum(bool(group.flags - {"unfiled"}) for group in groups) + scanned["unassigned"]
    if include_plan:
        print(
            f"Plan: properties={properties_count}, applications={applications_count}, "
            f"documents={len(groups)}, ignored={len(ignored)}"
        )
    if statuses is None:
        print(
            f"Dry-run: files scanned={scanned['scanned']}, unique={scanned['unique_hashes']}, "
            f"exact duplicates avoided={scanned['exact_duplicates']}, "
            f"bytes saved={scanned['bytes_saved']}, sensitive={sensitive_count}, "
            f"unfiled={unfiled_count}, flagged={flagged_count}"
        )
    else:
        print(
            f"Applied: files scanned={scanned['scanned']}, unique={scanned['unique_hashes']}, "
            f"exact duplicates avoided={scanned['exact_duplicates']}, "
            f"bytes saved={scanned['bytes_saved']}, sensitive={sensitive_count}, "
            f"unfiled={unfiled_count}, flagged={flagged_count}"
        )
        print(
            "Created: "
            + ", ".join(f"{key}={value}" for key, value in counters.items())
        )
        if not any(counters.values()):
            print("No database records or files were created on this run.")
    print(f"Peak RSS: {_peak_rss_bytes() / (1024 * 1024):.1f} MiB")
    if report_path:
        print(f"Report: {report_path}")


def import_folder(
    source: Path,
    mapping_path: Path = DEFAULT_MAPPING,
    apply: bool = False,
    report_path: Path | None = None,
    data_dir: Path | None = None,
    database_path: Path | None = None,
) -> dict[str, Any]:
    source = source.expanduser().resolve(strict=True)
    if not source.is_dir():
        raise ValueError(f"La source doit être un dossier : {source}")
    if report_path is not None:
        report_path = report_path.expanduser().absolute()
        if _inside(report_path, source):
            raise ValueError("Le rapport ne peut pas être écrit dans le dossier source.")

    mapping = load_mapping(mapping_path)
    if apply:
        configured_data_dir = data_dir or Path(
            os.getenv("APP_DATA_DIR", "./data")
        ).expanduser()
        configured_data_dir = configured_data_dir.expanduser().resolve()
        repository_data = Path(__file__).resolve().parents[1] / "data"
        if _inside(source, configured_data_dir) or _inside(source, repository_data):
            raise ValueError("L’import en mode --apply est interdit depuis le dossier data/.")
        data_dir = configured_data_dir

    records, ignored, summary = scan_source(source, mapping)
    records.sort(key=lambda item: item.relative_path.casefold())
    _with_assignment_scores(records, mapping)
    groups = build_groups(records, mapping)
    first_path_by_hash: dict[str, str] = {}
    for record in records:
        first_path_by_hash.setdefault(record.sha256, record.relative_path)

    statuses = None
    counters = None
    if apply:
        print(
            f"Plan: properties={len(mapping.properties)}, applications={len(mapping.applications)}, "
            f"documents={len(groups)}, ignored={len(ignored)}"
        )
        assert data_dir is not None
        statuses, counters = apply_groups(groups, mapping, data_dir, database_path)
    else:
        _print_summary(summary, groups, ignored, statuses, counters, report_path)

    rows = _report_rows(records, ignored, groups, first_path_by_hash, statuses)
    if report_path:
        write_report(report_path, rows)
    if apply:
        _print_summary(
            summary, groups, ignored, statuses, counters, report_path, include_plan=False
        )

    return {
        "records": records,
        "ignored": ignored,
        "groups": groups,
        "summary": summary,
        "statuses": statuses,
        "counters": counters,
        "rows": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Importe un dossier de documents sans modifier sa source.")
    parser.add_argument("source", type=Path)
    parser.add_argument("--mapping", type=Path, default=DEFAULT_MAPPING)
    parser.add_argument("--apply", action="store_true", help="Applique le plan à la base et au stockage.")
    parser.add_argument("--report", type=Path, help="Écrit le rapport CSV (UTF-8 avec BOM, séparateur ;) ")
    arguments = parser.parse_args(argv)
    import_folder(
        arguments.source,
        arguments.mapping,
        arguments.apply,
        arguments.report,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
