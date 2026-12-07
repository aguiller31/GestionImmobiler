"""The list of documents asked of rental candidates (« pièces à fournir »), editable as plain text.

One list for the candidate, one for a guarantor (caution personne physique). The text format stays
simple so it can be pasted from a Word document and copied back into an e-mail:

    # Identité                          ← a section
    Pièce d’identité (recto verso)      ← a document to check
    # Domicile actuel (selon le cas)    ← « selon le cas »: one document of the section is enough
    Locataire : 3 dernières quittances
    Hébergé : attestation d’hébergement
    Justificatif de … (facultatif)      ← « facultatif »: shown, not counted

Only the checks are stored per candidate (no file): see services/candidates.py.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from sqlmodel import Session, select

from app.models import Candidate, MemberRole, PropertyMember, User

MAX_CHARS = 4000
MAX_LINES = 80

_JOBS = """# Situation professionnelle (selon le cas)
Salarié : contrat de travail ou attestation d’employeur de moins d’un mois, et 3 derniers bulletins de salaire
Indépendant : extrait Kbis ou inscription au répertoire des métiers de moins de 3 mois, et 2 derniers bilans
Retraité : dernier justificatif de pension ou de retraite
Étudiant : certificat de scolarité ou carte d’étudiant de l’année en cours
"""

DEFAULT_TENANT = """# Identité
Pièce d’identité en cours de validité (recto verso)
# Domicile actuel (selon le cas)
Locataire : 3 dernières quittances de loyer ou attestation du précédent bailleur
Hébergé : attestation d’hébergement datée et signée de moins de 3 mois
Propriétaire : dernier avis de taxe foncière ou titre de propriété
""" + _JOBS + """# Avis d’imposition (selon le cas)
Dernier ou avant-dernier avis d’imposition, complet
Rattaché au foyer fiscal d’un parent ou du garant : dernier avis d’imposition de ce foyer, complet
# Autres pièces
Justificatifs des autres ressources : allocations, bourse, pension alimentaire (facultatif)
RIB, pour le prélèvement du loyer une fois le bail signé (facultatif)
"""

DEFAULT_GUARANTOR = """# Engagement
Attestation sur l’honneur de se porter garant, datée et signée
# Identité
Pièce d’identité en cours de validité (recto verso)
# Domicile (selon le cas)
Propriétaire : dernier avis de taxe foncière ou titre de propriété
Locataire : dernière quittance de loyer de moins de 3 mois
Autre : facture d’électricité, de gaz, d’eau ou de téléphone de moins de 3 mois
""" + _JOBS.replace("Étudiant : certificat de scolarité ou carte d’étudiant de l’année en cours\n", "") + """# Ressources
Dernier ou avant-dernier avis d’imposition, complet (le même que celui du candidat s’il est rattaché à ce foyer)
"""

# What the guarantor signs: the candidate can forward it as is.
GUARANTOR_LETTER = """Attestation sur l’honneur de se porter garant

Je soussigné(e) [prénom et nom du garant], né(e) le [date] à [lieu], demeurant [adresse],
déclare sur l’honneur me porter garant(e), en qualité de caution solidaire, de [prénom et nom
du candidat] pour la location du logement situé [adresse du logement], au loyer mensuel de
[montant] € charges comprises.

Je m’engage à signer l’acte de cautionnement au moment de la signature du bail.
Je certifie l’exactitude des informations et des pièces fournies.

Fait à [ville], le [date]
Signature
"""

# A net income of three times the rent with charges is the usual requirement (and that of
# unpaid-rent insurers); below it, or without income (a student), a guarantor is asked.
MIN_RATIO = 3.0

# Asked for by habit but forbidden by the décret n° 2015-1437 (or not in its list) at the
# application stage. A RIB may be asked once the lease is signed, for the payments.
FORBIDDEN = {
    "rib": "RIB",
    "releve de compte": "relevé de compte bancaire",
    "bonne tenue de compte": "attestation de bonne tenue de compte",
    "divorce": "jugement de divorce",
    "carte vitale": "carte Vitale",
    "photo": "photo d’identité",
    "dossier medical": "dossier médical",
    "casier judiciaire": "extrait de casier judiciaire",
    "contrat de mariage": "contrat de mariage",
    "acte de naissance": "extrait d’acte de naissance",
    "autorisation de prelevement": "autorisation de prélèvement",
    "cheque de reservation": "chèque de réservation",
    "fiche de renseignements": "fiche de renseignements (les informations, pas un document)",
}


@dataclass
class Item:
    key: str
    label: str
    optional: bool = False


@dataclass
class Section:
    title: str
    one_of: bool = False
    items: list[Item] = field(default_factory=list)


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", text)


def clean(text: str) -> str:
    """Normalized list text: trimmed lines, no bullets, no empty lines, bounded size."""
    lines = []
    for raw in str(text or "").replace("\r", "").split("\n"):
        line = re.sub(r"^\s*(?:[-•*▪❑☐]|\d+[.)])\s*", "", raw).strip()
        if line.startswith("#"):
            line = "# " + line.lstrip("#").strip()
        if line and line != "#":
            lines.append(line[:300])
    if len(lines) > MAX_LINES:
        raise ValueError(f"La liste est limitée à {MAX_LINES} lignes.")
    result = "\n".join(lines)
    if len(result) > MAX_CHARS:
        raise ValueError(f"La liste est limitée à {MAX_CHARS} caractères.")
    return result


def parse(text: str, prefix: str) -> list[Section]:
    sections: list[Section] = []
    for line in clean(text).split("\n"):
        if not line:
            continue
        if line.startswith("# "):
            title = line[2:].strip()
            sections.append(Section(title=title, one_of="selon le cas" in _plain(title)))
            continue
        if not sections:
            sections.append(Section(title="Pièces"))
        sections[-1].items.append(Item(key=f"{prefix}:{line}", label=line, optional="facultatif" in _plain(line)))
    return [section for section in sections if section.items]


def forbidden(text: str) -> list[str]:
    """Documents the décret forbids requiring; a line marked « facultatif » is not required."""
    plain = _plain("\n".join(line for line in text.split("\n") if "facultatif" not in _plain(line)))
    return [label for word, label in FORBIDDEN.items() if re.search(rf"\b{word}s?\b", plain)]


def owner_of(session: Session, property_id: int, fallback: User) -> User:
    """The lists used for a property are those of its (first) owner, so every member sees the
    same documents and the same checks."""
    member = session.exec(select(PropertyMember).where(
        PropertyMember.property_id == property_id, PropertyMember.role == MemberRole.OWNER,
    ).order_by(PropertyMember.user_id)).first()
    owner = session.get(User, member.user_id) if member else None
    return owner or fallback


def texts(user: User) -> tuple[str, str]:
    return (user.candidate_docs_tenant or DEFAULT_TENANT.strip(),
            user.candidate_docs_guarantor or DEFAULT_GUARANTOR.strip())


def lists(user: User) -> tuple[list[Section], list[Section]]:
    tenant, guarantor = texts(user)
    return parse(tenant, "t"), parse(guarantor, "g")


def save(user: User, tenant_text: str, guarantor_text: str) -> None:
    """Empty or unchanged-from-default text is stored as None (the default, kept up to date)."""
    tenant, guarantor = clean(tenant_text), clean(guarantor_text)
    if not tenant:
        raise ValueError("La liste des pièces du candidat ne peut pas être vide.")
    user.candidate_docs_tenant = None if tenant == clean(DEFAULT_TENANT) else tenant
    user.candidate_docs_guarantor = None if not guarantor or guarantor == clean(DEFAULT_GUARANTOR) else guarantor


def as_text(sections: list[Section], title: str) -> str:
    """For an e-mail or a copy-paste."""
    out = [title]
    for section in sections:
        out.append("")
        out.append(section.title.replace("(selon le cas)", "— selon votre cas, une seule de ces pièces :").strip()
                   if section.one_of else section.title)
        out.extend(f"- {item.label}" for item in section.items)
    return "\n".join(out)


def full_text(user: User) -> str:
    tenant, guarantor = lists(user)
    parts = [as_text(tenant, "Pièces à fournir par le candidat")]
    if guarantor:
        parts.append(as_text(guarantor, "Pièces à fournir par le garant (caution personne physique)"))
    return "\n\n".join(parts)


def _euros(cents: int) -> str:
    units, rest = divmod(cents, 100)
    return f"{units:,}".replace(",", " ") + f",{rest:02d} €"


def guarantor_request(candidate: Candidate, property_name: str, monthly_cost_cents: int,
                      guarantor: list[Section]) -> str:
    """E-mail asking a candidate for a guarantor, with the reason. Worded as a request: a landlord
    insured against unpaid rent may not require a guarantor, except from a student or an
    apprentice (loi n° 89-462, art. 22-1); and Visale is offered as a free alternative."""
    first = (candidate.name or "").split(" ")[0]
    lines = [f"Bonjour {first},".replace(" ,", ","), "",
             f"Merci pour votre candidature pour le logement « {property_name} »."]
    if candidate.income_cents and monthly_cost_cents:
        ratio = candidate.income_cents / monthly_cost_cents
        lines.append(
            f"Au vu des revenus indiqués ({_euros(candidate.income_cents)} nets par mois), le loyer charges comprises "
            f"de {_euros(monthly_cost_cents)} en représente une part importante : vos revenus sont de "
            f"{ratio:.1f}".replace(".", ",") + f" fois le loyer, quand l’usage, notamment celui des assurances "
            f"contre les impayés, est d’au moins {MIN_RATIO:.0f} fois.")
    else:
        lines.append("Votre dossier ne fait pas apparaître de revenus propres, ce qui est fréquent pendant les études.")
    lines += [
        "Pour renforcer votre dossier, je vous propose d’y ajouter un garant : une personne (un parent "
        "par exemple) qui s’engage à payer le loyer si vous ne pouviez plus le faire. Vous pouvez aussi "
        "demander la garantie Visale d’Action Logement, gratuite (www.visale.fr), que j’accepte également.",
        "", "Si vous avez un garant, voici les pièces à me transmettre :", "",
        as_text(guarantor, "Pièces à fournir par le garant").split("\n", 2)[-1].strip(),
        "", "Ainsi qu’une attestation sur l’honneur, datée et signée, sur ce modèle :", "",
        GUARANTOR_LETTER.strip(), "", "Bien cordialement,",
    ]
    return "\n".join(lines)


def needs_guarantor(candidate: Candidate) -> bool:
    return candidate.guarantee == "person"


def for_guarantor(sections: list[Section], guarantor_id: int) -> list[Section]:
    """The guarantor list with keys of its own, so each guarantor is checked separately."""
    return [Section(title=section.title, one_of=section.one_of, items=[
        Item(key=f"g{guarantor_id}:{item.label}", label=item.label, optional=item.optional)
        for item in section.items
    ]) for section in sections]


def guarantor_blocks(candidate: Candidate, guarantor: list[Section], guarantors: list) -> list[tuple]:
    """(heading, sections, guarantor or None) for each guarantor whose documents are followed."""
    if guarantors:
        return [(person.name, for_guarantor(guarantor, person.id), person) for person in guarantors]
    if needs_guarantor(candidate):
        return [("Garant", guarantor, None)]
    return []


def progress(candidate: Candidate, checked: set[str], tenant: list[Section], guarantor: list[Section],
             guarantors: list | None = None) -> dict:
    """Done / total units and what is missing. A « selon le cas » section is one unit, done when
    any of its documents is checked; « facultatif » documents are not counted."""
    blocks = [("", tenant)] + [(f"{heading} : ", sections) for heading, sections, _ in
                               guarantor_blocks(candidate, guarantor, guarantors or [])]
    done = total = 0
    missing: list[str] = []
    for prefix, sections in blocks:
        for section in sections:
            if section.one_of:
                total += 1
                if any(item.key in checked for item in section.items):
                    done += 1
                else:
                    missing.append(f"{prefix}{section.title.replace('(selon le cas)', '').strip()} (une pièce selon votre cas)")
                continue
            for item in section.items:
                if item.optional:
                    continue
                total += 1
                if item.key in checked:
                    done += 1
                else:
                    missing.append(f"{prefix}{item.label}")
    return {"done": done, "total": total, "missing": missing, "complete": total > 0 and done == total}
