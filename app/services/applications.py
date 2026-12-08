from pathlib import Path, PurePosixPath
import re
import tempfile
import tomllib
import zipfile

from sqlmodel import Session, select

from app.models import (
    ApplicationDocument,
    ApplicationSection,
    ChecklistItem,
    Document,
    LoanApplication,
    LoanStatus,
)
from app.services.library import open_for_read
from app.services.text import normalize

TEMPLATE_PATH = Path(__file__).parent.parent / "data" / "loan_templates.toml"


def create_application(
    session: Session,
    property_id: int,
    bank_name: str,
    template: bool = True,
    bank_contact_id: int | None = None,
) -> LoanApplication:
    bank_name = bank_name.strip()
    if not bank_name or len(bank_name) > 150:
        raise ValueError("Le nom de la banque doit contenir entre 1 et 150 caractères.")
    application = LoanApplication(
        property_id=property_id,
        bank_name=bank_name,
        status=LoanStatus.DRAFT,
        bank_contact_id=bank_contact_id,
    )
    session.add(application)
    session.flush()
    if template:
        with TEMPLATE_PATH.open("rb") as source:
            definition = tomllib.load(source)
        for sort_order, section in enumerate(definition.get("sections", [])):
            section_name = str(section["name"]).strip()
            application_section = ApplicationSection(
                application_id=application.id,
                name=section_name,
                name_norm=normalize(section_name),
                sort_order=sort_order,
            )
            session.add(application_section)
            session.flush()
            for item_order, label in enumerate(section.get("items", [])):
                session.add(ChecklistItem(
                    application_id=application.id,
                    section_id=application_section.id,
                    label=str(label),
                    required=True,
                    sort_order=item_order,
                ))
    session.commit()
    session.refresh(application)
    return application


def get_or_create_section(session: Session, application: LoanApplication, name: str) -> ApplicationSection:
    name = name.strip()
    if not name or len(name) > 150:
        raise ValueError("Le nom de la section doit contenir entre 1 et 150 caractères.")
    name_norm = normalize(name)
    section = session.exec(select(ApplicationSection).where(
        ApplicationSection.application_id == application.id,
        ApplicationSection.name_norm == name_norm,
    )).first()
    if section is not None:
        return section
    max_order = session.exec(select(ApplicationSection.sort_order).where(
        ApplicationSection.application_id == application.id
    ).order_by(ApplicationSection.sort_order.desc())).first()
    section = ApplicationSection(
        application_id=application.id,
        name=name,
        name_norm=name_norm,
        sort_order=(max_order + 1) if max_order is not None else 0,
    )
    session.add(section)
    session.commit()
    session.refresh(section)
    return section


def attach_document(session: Session, application: LoanApplication, document: Document,
                    section: ApplicationSection | None = None,
                    item: ChecklistItem | None = None) -> ApplicationDocument:
    if document.property_id != application.property_id:
        raise ValueError("Le document doit appartenir au même bien que la demande.")
    if section is not None and section.application_id != application.id:
        raise ValueError("La section n'appartient pas à cette demande.")
    if item is not None and item.application_id != application.id:
        raise ValueError("Le point de checklist n'appartient pas à cette demande.")
    link = session.exec(select(ApplicationDocument).where(
        ApplicationDocument.application_id == application.id,
        ApplicationDocument.document_id == document.id,
    )).first()
    if link is not None:
        if section is not None:
            link.section_id = section.id
        if item is not None:
            link.checklist_item_id = item.id
        session.add(link)
        session.commit()
        session.refresh(link)
        return link
    max_order = session.exec(select(ApplicationDocument.sort_order).where(
        ApplicationDocument.application_id == application.id
    ).order_by(ApplicationDocument.sort_order.desc())).first()
    link = ApplicationDocument(
        application_id=application.id,
        document_id=document.id,
        section_id=section.id if section else None,
        checklist_item_id=item.id if item else None,
        sort_order=(max_order + 1) if max_order is not None else 0,
    )
    session.add(link)
    session.commit()
    session.refresh(link)
    return link


def rename_section(session: Session, section: ApplicationSection, name: str) -> ApplicationSection:
    name = name.strip()
    if not name or len(name) > 150:
        raise ValueError("Le nom de la section doit contenir entre 1 et 150 caractères.")
    section.name = name
    section.name_norm = normalize(name)
    session.add(section)
    session.commit()
    session.refresh(section)
    return section


def add_checklist_item(session: Session, application: LoanApplication, label: str,
                       section: ApplicationSection | None = None, required: bool = True) -> ChecklistItem:
    label = label.strip()
    if not label or len(label) > 300:
        raise ValueError("Le libellé doit contenir entre 1 et 300 caractères.")
    max_order = session.exec(select(ChecklistItem.sort_order).where(ChecklistItem.application_id == application.id).order_by(ChecklistItem.sort_order.desc())).first()
    item = ChecklistItem(application_id=application.id, section_id=section.id if section else None,
                         label=label, required=required, sort_order=(max_order + 1) if max_order is not None else 0)
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def detach_document(session: Session, application: LoanApplication, document: Document) -> bool:
    link = session.exec(select(ApplicationDocument).where(
        ApplicationDocument.application_id == application.id,
        ApplicationDocument.document_id == document.id,
    )).first()
    if link is None:
        return False
    session.delete(link)
    session.commit()
    return True


def checklist_progress(session: Session, application: LoanApplication | int) -> dict:
    application_id = application.id if isinstance(application, LoanApplication) else application
    items = list(session.exec(select(ChecklistItem).where(
        ChecklistItem.application_id == application_id
    ).order_by(ChecklistItem.sort_order)).all())
    if not items:
        return {"done": 0, "total": 0, "missing": 0, "required_done": 0, "required_total": 0}
    linked_ids = set(session.exec(select(ApplicationDocument.checklist_item_id).where(
        ApplicationDocument.application_id == application_id,
        ApplicationDocument.checklist_item_id.is_not(None),
    ).distinct()).all())
    done = sum(item.waived or item.id in linked_ids for item in items)
    required = [item for item in items if item.required]
    required_done = sum(item.waived or item.id in linked_ids for item in required)
    missing = sum(item.required and not item.waived and item.id not in linked_ids for item in items)
    return {
        "done": done,
        "total": len(items),
        "missing": missing,
        "required_done": required_done,
        "required_total": len(required),
    }


def checklist_progress_by_application(
    session: Session, applications: list[LoanApplication]
) -> dict[int, dict[str, int]]:
    application_ids = [application.id for application in applications]
    if not application_ids:
        return {}
    items_by_application: dict[int, list[ChecklistItem]] = {
        application_id: [] for application_id in application_ids
    }
    for item in session.exec(
        select(ChecklistItem)
        .where(ChecklistItem.application_id.in_(application_ids))
        .order_by(ChecklistItem.sort_order)
    ).all():
        items_by_application[item.application_id].append(item)
    linked_ids_by_application: dict[int, set[int]] = {
        application_id: set() for application_id in application_ids
    }
    for application_id, item_id in session.exec(
        select(ApplicationDocument.application_id, ApplicationDocument.checklist_item_id)
        .where(
            ApplicationDocument.application_id.in_(application_ids),
            ApplicationDocument.checklist_item_id.is_not(None),
        )
        .distinct()
    ).all():
        linked_ids_by_application[application_id].add(item_id)

    progress_by_application = {}
    for application_id, items in items_by_application.items():
        linked_ids = linked_ids_by_application[application_id]
        required_items = [item for item in items if item.required]
        progress_by_application[application_id] = {
            "done": sum(item.waived or item.id in linked_ids for item in items),
            "total": len(items),
            "missing": sum(
                item.required and not item.waived and item.id not in linked_ids
                for item in items
            ),
            "required_done": sum(
                item.waived or item.id in linked_ids for item in required_items
            ),
            "required_total": len(required_items),
        }
    return progress_by_application


def approximate_total_cost(application: LoanApplication) -> int | None:
    from app.services import loans

    if loans.can_schedule(application):
        return loans.totals(loans.schedule(application))["cost"]
    if application.monthly_payment_cents is None or application.duration_months is None:
        return None
    insurance = application.insurance_monthly_cents or 0
    amount = application.amount_cents or 0
    return (application.monthly_payment_cents + insurance) * application.duration_months - amount


def compare(session: Session, property_id: int) -> list[dict]:
    applications = list(session.exec(select(LoanApplication).where(
        LoanApplication.property_id == property_id
    ).order_by(LoanApplication.bank_name)).all())
    rows = []
    for application in applications:
        rows.append({
            "application": application,
            "bank": application.bank_name,
            "status": application.status,
            "amount_cents": application.amount_cents,
            "rate_bp": application.rate_bp,
            "duration_months": application.duration_months,
            "monthly_payment_cents": application.monthly_payment_cents,
            "insurance_monthly_cents": application.insurance_monthly_cents,
            "total_cost_cents": approximate_total_cost(application),
        })
    return rows


def _safe_directory_name(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    return name[:100] or "Sans section"


def _safe_document_name(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    if not name:
        name = "document"
    return name[:180]


def create_application_zip(session: Session, application: LoanApplication, data_dir: Path,
                          include_sensitive: bool = True,
                          library_root: Path | None = None) -> tuple[Path, int]:
    links = list(session.exec(select(ApplicationDocument).where(
        ApplicationDocument.application_id == application.id
    ).order_by(ApplicationDocument.section_id, ApplicationDocument.sort_order)).all())
    sections = {item.id: item for item in session.exec(select(ApplicationSection).where(
        ApplicationSection.application_id == application.id
    )).all()}
    data_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="wb", suffix=".zip", prefix="application-", dir=data_dir, delete=False) as temporary:
        zip_path = Path(temporary.name)
    used: dict[str, int] = {}
    sensitive_count = 0
    missing = []
    items = list(session.exec(select(ChecklistItem).where(ChecklistItem.application_id == application.id)).all())
    linked_item_ids = {link.checklist_item_id for link in links if link.checklist_item_id is not None}
    missing = [item.label for item in items if item.required and not item.waived and item.id not in linked_item_ids]
    try:
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as archive:
            for link in links:
                document = session.get(Document, link.document_id)
                if document is None or document.trashed_at is not None:
                    continue
                if document.is_sensitive and not include_sensitive:
                    continue
                if document.is_sensitive:
                    sensitive_count += 1
                section = sections.get(link.section_id)
                directory = _safe_directory_name(section.name if section else "Sans section")
                stem = _safe_document_name(document.display_name)
                if not PurePosixPath(stem).suffix:
                    stem += PurePosixPath(document.original_name).suffix or ""
                base = f"{directory}/{stem}"
                lower = base.casefold()
                collision = used.get(lower, 0)
                if collision:
                    path = PurePosixPath(stem)
                    candidate = f"{path.stem} ({collision + 1}){path.suffix}"
                    stem = candidate
                used[base.casefold()] = collision + 1
                with archive.open(f"{directory}/{stem}", "w") as member:
                    with open_for_read(document, library_root) as source:
                        while chunk := source.read(1024 * 1024):
                            member.write(chunk)
            summary = "SOMMAIRE DE LA DEMANDE\n"
            summary += f"Banque : {application.bank_name}\n\nFichiers inclus :\n"
            namelist = archive.namelist()
            summary += "".join(f"- {name}\n" for name in namelist)
            summary += "\nDocuments requis manquants :\n"
            summary += "".join(f"- {label}\n" for label in missing) if missing else "- Aucun\n"
            archive.writestr("SOMMAIRE.txt", summary)
    except Exception:
        zip_path.unlink(missing_ok=True)
        raise
    return zip_path, sensitive_count


export_application_zip = create_application_zip
