import csv
import hashlib
import pytest
from sqlmodel import Session, SQLModel, select

from app.db import create_db_engine, initialize_database
from app.models import (
    ApplicationDocument,
    Document,
    DocumentCategory,
    LoanApplication,
    LoanStatus,
    Property,
    User,
)
from app.services.library import resolve
from scripts.import_folder import (
    DEFAULT_MAPPING,
    MappingDefinition,
    Rule,
    _long_path,
    _with_assignment_scores,
    build_groups,
    clean_display_name,
    import_folder,
    load_mapping,
    resolve_rules,
    scan_source,
)


def _plan(source):
    mapping = load_mapping(DEFAULT_MAPPING)
    records, ignored, summary = scan_source(source, mapping)
    records.sort(key=lambda item: item.relative_path.casefold())
    _with_assignment_scores(records, mapping)
    return mapping, records, ignored, summary, build_groups(records, mapping)


@pytest.mark.parametrize(
    ("raw", "expected", "expected_date", "expected_flags"),
    [
        ("signée .pdf", "signée.pdf", None, {"renamed"}),
        ("offre.PDF.Pdf", "offre.pdf", None, {"renamed"}),
        ("18 Dossier de diagnostics.pdf", "Dossier de diagnostics.pdf", None, {"renamed"}),
        ("1 Compromis.pdf", "Compromis.pdf", None, {"renamed"}),
        ("rapport 15.2026.pdf", "rapport 15.2026.pdf", None, {"date incomplete"}),
        ("13135_2026-08-01.pdf", "13135_2026-08-01.pdf", "2026-08-01", set()),
        ("Relevé du 15.06.2026.pdf", "2026-06-15 Relevé du.pdf", "2026-06-15", {"renamed"}),
        ("Relevé 03 2025.pdf", "Relevé 03 2025.pdf", "2025-03-01", set()),
        ("1ER TRI 2026.pdf", "1ER TRI 2026.pdf", "2026-01-01", set()),
        ("releve 20260831.pdf", "releve 20260831.pdf", "2026-08-31", set()),
        ("offre.pdf 2", "offre.pdf", None, {"renamed"}),
        ("offre.pdf 2.Pdf", "offre.pdf", None, {"renamed"}),
        ("scan_compressedAverage.pdf", "scan.pdf", None, {"renamed"}),
    ],
)
def test_display_name_cleanup(raw, expected, expected_date, expected_flags):
    name, document_date, flags = clean_display_name(raw)
    assert name == expected
    assert (document_date.isoformat() if document_date else None) == expected_date
    assert flags == expected_flags


def test_path_rule_priority_beats_keyword_fallback():
    mapping = load_mapping(DEFAULT_MAPPING)
    resolved = resolve_rules(
        "Achat/Notaire/taxe fonciere.pdf", "taxe fonciere.pdf", mapping
    )
    assert resolved["folder"] == "Achat/Notaire"
    assert resolved["category"] == "Acquisition"


def test_priority_precedes_prefix_length_and_ties_use_longest_prefix():
    mapping = MappingDefinition(
        properties={},
        applications={},
        rules=(
            Rule("Appartement/Avant Achat", ("appartement", "avant achat"), {"folder": "Specific", "priority": 50}, 50, 0),
            Rule("Appartement", ("appartement",), {"folder": "High priority", "priority": 120}, 120, 1),
            Rule("Appartement/Avant Achat/Diagnostics", ("appartement", "avant achat", "diagnostics"), {"folder": "Longest tie", "priority": 120}, 120, 2),
        ),
        keywords=(),
        fillers=frozenset(),
    )
    resolved = resolve_rules(
        "Appartement/Avant Achat/Diagnostics/dpe.pdf", "dpe.pdf", mapping
    )
    assert resolved["folder"] == "Longest tie"


def test_application_sections_are_taken_from_next_folder_only():
    mapping = load_mapping(DEFAULT_MAPPING)
    nested = resolve_rules(
        "Demandes de prêts/Boursorama/Identité/justificatif.pdf",
        "justificatif.pdf",
        mapping,
    )
    loose = resolve_rules(
        "Demandes de prêts/Boursorama/offre.pdf",
        "offre.pdf",
        mapping,
    )
    assert nested["applications"]["boursorama"] == {"Identité"}
    assert loose["applications"]["boursorama"] == set()


def test_section_only_rule_adds_section_to_inherited_application():
    mapping = load_mapping(DEFAULT_MAPPING)
    resolved = resolve_rules(
        "Demandes de prêts/Casden/Prêt avec cession de Points/offre.pdf",
        "offre.pdf",
        mapping,
    )
    assert resolved["applications"]["casden"] == {"Prêt avec cession de Points"}


@pytest.mark.parametrize(
    ("name", "expected_folder", "expected_sensitive"),
    [
        ("Bulletin d'adhésion_A537W.pdf", "Financement/Assurance emprunteur", False),
        ("Notice d'information - contrat.pdf", "Financement/Assurance emprunteur", False),
        ("FormulairePreparationProjetImmoSigned2.pdf", "Financement/Offres et accords", False),
        ("TransfertDePointsAnne.pdf", "Financement/Justificatifs personnels", True),
    ],
)
def test_keywords_match_apostrophes_and_camel_case(name, expected_folder, expected_sensitive):
    mapping = load_mapping(DEFAULT_MAPPING)
    resolved = resolve_rules(
        f"Demandes de prêts/Casden/{name}", name, mapping
    )
    assert resolved["folder"] == expected_folder
    assert resolved["sensitive"] is expected_sensitive


def test_exact_duplicates_merge_path_rules_per_property(tmp_path):
    source = tmp_path / "source"
    first = source / "Achat" / "Orpi" / "promesse d'achat signée .pdf"
    second = (
        source
        / "Demandes de prêts"
        / "Casden"
        / "Achat d'un bien immobilier ancien"
        / "promesse d'achat signée .pdf"
    )
    first.parent.mkdir(parents=True)
    second.parent.mkdir(parents=True)
    first.write_bytes(b"identical contract")
    second.write_bytes(b"identical contract")

    _mapping, records, _ignored, summary, groups = _plan(source)
    assert summary["exact_duplicates"] == 1
    assert len(groups) == 1
    group = groups[0]
    assert group.property_key == "apartment"
    assert group.folder == "Achat/Agence"
    assert group.tags == {"Orpi"}
    assert group.applications["casden"] == {"Achat d'un bien immobilier ancien"}
    assert group.display_name == "promesse d'achat signée.pdf"
    assert len(group.records) == 2
    assert records[0].sha256 == records[1].sha256


def test_sensitive_is_or_and_keyword_folder_fills_only_missing_path_rule(tmp_path):
    source = tmp_path / "source"
    ordinary = source / "Achat" / "Notaire" / "Taxe fonciere.pdf"
    sensitive = (
        source
        / "Demandes de prêts"
        / "Casden"
        / "Justificatifs bancaires"
        / "releve.pdf"
    )
    ordinary.parent.mkdir(parents=True)
    sensitive.parent.mkdir(parents=True)
    ordinary.write_bytes(b"tax document")
    sensitive.write_bytes(b"statement")

    _mapping, _records, _ignored, _summary, groups = _plan(source)
    by_name = {group.display_name: group for group in groups}
    assert by_name["Taxe fonciere.pdf"].category == "Acquisition"
    assert by_name["Taxe fonciere.pdf"].folder == "Achat/Notaire"
    assert by_name["releve.pdf"].sensitive is True
    assert by_name["releve.pdf"].folder == "Financement/Justificatifs personnels"


def test_sensitive_flag_is_or_when_duplicate_paths_are_merged(tmp_path):
    source = tmp_path / "source"
    first = source / "Achat" / "Notaire" / "document.pdf"
    second = (
        source
        / "Demandes de prêts"
        / "Casden"
        / "Justificatifs bancaires"
        / "document.pdf"
    )
    first.parent.mkdir(parents=True)
    second.parent.mkdir(parents=True)
    first.write_bytes(b"same content")
    second.write_bytes(b"same content")

    _mapping, _records, _ignored, _summary, groups = _plan(source)
    assert len(groups) == 1
    assert groups[0].sensitive is True


def test_also_attaches_same_hash_to_another_property(tmp_path):
    source = tmp_path / "source"
    file_path = source / "Achat" / "acte.pdf"
    file_path.parent.mkdir(parents=True)
    file_path.write_bytes(b"shared")
    mapping = MappingDefinition(
        properties={"apartment": {}, "parking": {}},
        applications={},
        rules=(
            Rule(
                "Achat",
                ("achat",),
                {"property": "apartment", "also": ["parking"]},
                100,
                0,
            ),
        ),
        keywords=(),
        fillers=frozenset(),
    )
    records, _ignored, _summary = scan_source(source, mapping)
    _with_assignment_scores(records, mapping)
    groups = build_groups(records, mapping)
    assert {group.property_key for group in groups} == {"apartment", "parking"}
    assert len({group.sha256 for group in groups}) == 1


def test_near_duplicates_are_flagged_but_not_merged(tmp_path):
    source = tmp_path / "source"
    folder = source / "Appartement" / "Factures Et Tickets De Caisse"
    folder.mkdir(parents=True)
    (folder / "ticket facture Leroy Merlin.pdf").write_bytes(b"version one")
    (folder / "copie Leroy Merlin.pdf").write_bytes(b"version two")

    _mapping, _records, _ignored, _summary, groups = _plan(source)
    assert len(groups) == 2
    assert all("near duplicate" in item.flags for item in groups)
    assert all(item.near_notes for item in groups)


def test_display_name_collisions_get_numbered_suffix(tmp_path):
    source = tmp_path / "source"
    folder = source / "Appartement" / "Factures Et Tickets De Caisse"
    folder.mkdir(parents=True)
    (folder / "ticket.pdf").write_bytes(b"first")
    (folder / "ticket (1).pdf").write_bytes(b"second")

    _mapping, _records, _ignored, _summary, groups = _plan(source)
    assert [item.display_name for item in groups] == ["ticket.pdf", "ticket (2).pdf"]
    assert "name collision" in groups[1].flags


def test_source_is_unchanged_and_ignored_files_are_reported(tmp_path):
    source = tmp_path / "source"
    content = source / "Appartement" / "Avant Achat" / "Diagnostics" / "DPE été.pdf"
    content.parent.mkdir(parents=True)
    content.write_bytes(b"source document")
    (source / "Thumbs.db").write_bytes(b"ignore")
    before = {
        item.relative_to(source).as_posix(): (item.stat().st_mtime_ns, item.stat().st_size)
        for item in source.rglob("*")
        if item.is_file()
    }

    report = tmp_path / "reports" / "import.csv"
    result = import_folder(source, report_path=report)
    after = {
        item.relative_to(source).as_posix(): (item.stat().st_mtime_ns, item.stat().st_size)
        for item in source.rglob("*")
        if item.is_file()
    }
    assert before == after
    assert result["ignored"] == [{"source_path": "Thumbs.db", "reason": "ignored"}]
    assert result["groups"][0].folder == "Diagnostics"
    with report.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream, delimiter=";"))
    assert rows[0]["source paths"] == "Appartement/Avant Achat/Diagnostics/DPE été.pdf"
    assert rows[0]["hash"] == hashlib.sha256(b"source document").hexdigest()


def test_unmapped_files_are_listed_as_unassigned(tmp_path):
    source = tmp_path / "source"
    file_path = source / "unmapped" / "unknown.pdf"
    file_path.parent.mkdir(parents=True)
    file_path.write_bytes(b"unmapped")
    report = tmp_path / "import.csv"

    result = import_folder(source, report_path=report)
    assert result["summary"]["unassigned"] == 1
    with report.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream, delimiter=";"))
    assert rows[0]["status"] == "unassigned"
    assert rows[0]["flags"] == "unfiled"


def test_long_unicode_paths_are_walked_and_hashed(tmp_path):
    source = tmp_path / "source"
    directory = source
    for index in range(5):
        directory = directory / (f"segment-{index}-" + "é" * 42)
        _long_path(directory).mkdir(parents=True, exist_ok=True)
    long_file = _long_path(directory / "document.pdf")
    long_file.write_bytes(b"long path")

    records, ignored, summary = scan_source(source, load_mapping(DEFAULT_MAPPING))
    assert not ignored
    assert summary["scanned"] == 1
    assert records[0].sha256 == hashlib.sha256(b"long path").hexdigest()


def test_apply_is_idempotent_and_creates_expected_entities(tmp_path):
    source = tmp_path / "source"
    document_path = source / "Achat" / "Orpi" / "promesse.pdf"
    document_path.parent.mkdir(parents=True)
    document_path.write_bytes(b"%PDF-1.7\npromesse")
    database_path = tmp_path / "isolated" / "app.db"
    data_dir = tmp_path / "isolated" / "data"
    database_path.parent.mkdir()

    engine = create_db_engine(str(database_path))
    initialize_database(engine)
    with Session(engine) as session:
        session.add(User(name="Importer"))
        session.commit()
    engine.dispose()

    before = (document_path.stat().st_mtime_ns, document_path.stat().st_size)
    first = import_folder(
        source,
        apply=True,
        data_dir=data_dir,
        database_path=database_path,
    )
    second = import_folder(
        source,
        apply=True,
        data_dir=data_dir,
        database_path=database_path,
    )

    engine = create_db_engine(str(database_path))
    with Session(engine) as session:
        imported_properties = session.exec(select(Property)).all()
        document = session.exec(select(Document)).one()
        stored_rel_path = document.rel_path
        assert len(imported_properties) == 2
        apartment = next(item for item in imported_properties if item.kind.value == "apartment")
        parking = next(item for item in imported_properties if item.kind.value == "parking")
        assert parking.parent_id == apartment.id
        assert len(session.exec(select(LoanApplication)).all()) == 5
        assert len(session.exec(select(Document)).all()) == 1
        assert len(session.exec(select(ApplicationDocument)).all()) == 0
        applications_by_name = {
            item.bank_name: item.status
            for item in session.exec(select(LoanApplication)).all()
        }
        assert applications_by_name["Boursorama"] == LoanStatus.REFUSED
        assert applications_by_name["Casden"] == LoanStatus.ACCEPTED
    engine.dispose()

    assert first["counters"]["properties"] == 2
    assert first["counters"]["applications"] == 5
    assert first["counters"]["documents"] == 1
    assert not any(second["counters"].values())
    assert before == (document_path.stat().st_mtime_ns, document_path.stat().st_size)
    group = first["groups"][0]
    stored = resolve(stored_rel_path, data_dir / "library")
    assert stored.read_bytes() == b"%PDF-1.7\npromesse"


def test_apply_refuses_a_source_inside_data(tmp_path):
    data_dir = tmp_path / "data"
    source = data_dir / "archive"
    source.mkdir(parents=True)
    with pytest.raises(ValueError, match="interdit"):
        import_folder(source, apply=True, data_dir=data_dir)
