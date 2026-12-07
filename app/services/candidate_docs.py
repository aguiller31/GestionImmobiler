"""The list of documents asked of rental candidates (« pièces à fournir »), editable as plain text.

One list for the candidate, one for a guarantor (caution personne physique). The text format stays
simple so it can be pasted from a Word document and copied back into an e-mail:

    # Identité                          ← a section
    Pièce d’identité (recto verso)      ← a document to check
    # Domicile actuel (selon le cas)    ← « selon le cas »: one document of the section is enough
    Locataire : 3 dernières quittances
    Hébergé : attestation d’hébergement
    Justificatif de … (facultatif)      ← « facultatif »: shown, not counted (in a title: the
                                          whole section, e.g. the current home of the candidate)

Only the checks are stored per candidate (no file): see services/candidates.py.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime

from sqlmodel import Session, select

from app.models import Candidate, MemberRole, PropertyMember, User

MAX_CHARS = 4000
MAX_LINES = 80

_JOBS = """# Situation professionnelle (selon le cas)
Salarié : contrat de travail ou attestation d’employeur de moins d’un mois, et 3 derniers bulletins de salaire
Intérim, missions ou petits boulots : contrats ou attestations des missions en cours et des 6 derniers mois, avec les bulletins de salaire correspondants
Alternant ou apprenti : contrat d’apprentissage ou de professionnalisation, et 3 derniers bulletins de salaire
Indépendant : extrait Kbis ou inscription au répertoire des métiers de moins de 3 mois, et 2 derniers bilans
Demandeur d’emploi : attestation de France Travail et 3 derniers avis de paiement des allocations
Retraité : dernier justificatif de pension ou de retraite
Étudiant : certificat de scolarité ou carte d’étudiant de l’année en cours
"""

DEFAULT_TENANT = """# Identité
Pièce d’identité en cours de validité (recto verso)
# Domicile actuel, facultatif (selon le cas)
Locataire : 3 dernières quittances de loyer ou attestation du précédent bailleur
Hébergé : attestation d’hébergement datée et signée de moins de 3 mois
Propriétaire : dernier avis de taxe foncière ou titre de propriété
""" + _JOBS + """# Avis d’imposition (selon le cas)
Dernier ou avant-dernier avis d’imposition, complet
Rattaché au foyer fiscal d’un parent ou du garant : dernier avis d’imposition de ce foyer, complet
# Autres pièces
Justificatifs des autres ressources : allocations, bourse, pension alimentaire (facultatif)
Visa Visale, si vous l’avez obtenu (facultatif si vous avez un garant)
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
""" + "\n".join(line for line in _JOBS.split("\n") if not line.startswith(("Étudiant", "Alternant"))) + """# Ressources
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
        optional = "facultatif" in _plain(line) or (bool(sections) and "facultatif" in _plain(sections[-1].title))
        if not sections:
            sections.append(Section(title="Pièces"))
        sections[-1].items.append(Item(key=f"{prefix}:{line}", label=line, optional=optional))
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


# Situations of a candidate, which can be combined (a student on a work-study contract with a
# fixed-term job): they pick the documents asked and the reason given for a guarantor.
OCCUPATIONS = {
    "cdi": "CDI / fonctionnaire",
    "cdd": "CDD",
    "temp": "Intérim, missions, petits boulots",
    "apprentice": "Alternance / apprentissage",
    "student": "Étudiant",
    "self": "Indépendant",
    "jobseeker": "Demandeur d’emploi",
    "retired": "Retraité",
    "other": "Autre",
}
# Those of whom a guarantor may be required even with unpaid-rent insurance (art. 22-1).
GUARANTOR_ALLOWED = ("student", "apprentice")
# Start of a « Situation professionnelle » line (accents and case ignored) → situations it is for.
SITUATION_LINES = (
    ("salarie", {"cdi", "cdd"}),
    ("interim", {"temp"}),
    ("missions", {"temp"}),
    ("petits boulots", {"temp"}),
    ("alternant", {"apprentice"}),
    ("apprenti", {"apprentice"}),
    ("etudiant", {"student"}),
    ("independant", {"self"}),
    ("demandeur", {"jobseeker"}),
    ("retraite", {"retired"}),
)
# Said to every candidate without a guarantor: a request, never a requirement.
GUARANTEE_NOTE = ("Un garant n’est pas obligatoire, mais il renforce nettement votre dossier. La garantie Visale "
                  "d’Action Logement est également acceptée, mais pèse moins dans le dossier qu’un véritable garant.")


def occupations_of(candidate: Candidate) -> list[str]:
    """The candidate's situations, stored comma-separated, in the order of OCCUPATIONS."""
    given = {part.strip() for part in (candidate.occupation or "").split(",")}
    return [key for key in OCCUPATIONS if key in given]


def occupation_label(candidate: Candidate) -> str:
    return " + ".join(OCCUPATIONS[key] for key in occupations_of(candidate))


def guarantor_allowed(candidate: Candidate) -> bool:
    return any(key in GUARANTOR_ALLOWED for key in occupations_of(candidate))


def _situations(label: str) -> set[str] | None:
    head = _plain(label.split(":", 1)[0]) if ":" in label else ""
    found: set[str] = set()
    for start, kinds in SITUATION_LINES:
        if start in head:
            found |= kinds
    return found or None


def for_candidate(sections: list[Section], candidate: Candidate) -> list[Section]:
    """The candidate list fitted to their situations: in a « selon le cas » section of situation
    lines (Salarié :, Étudiant :…), the lines of each of their situations are all asked and the
    others dropped; with a Visale guarantee, the Visale visa is asked. Keys are unchanged, so
    the checks stay when the situations change."""
    mine = set(occupations_of(candidate))
    visale = candidate.guarantee == "visale"
    result = []
    for section in sections:
        items = section.items
        one_of = section.one_of
        title = section.title
        if one_of and mine:
            kept = [item for item in items if (_situations(item.label) or set()) & mine]
            if kept and any(_situations(item.label) for item in items):
                items, one_of = kept, False
                title = re.sub(r"\s*\(selon le cas\)", "", title).strip()
        if visale:
            items = [Item(key=item.key, label=item.label, optional=False) if "visale" in _plain(item.label)
                     else item for item in items]
        result.append(Section(title=title, one_of=one_of, items=list(items)))
    return result


def signature(name: str, phone: str | None = None, email: str | None = None) -> str:
    """Closing of the e-mails sent to candidates, with the landlord's contact details."""
    lines = ["Bien cordialement,", "", name]
    if phone:
        lines.append(f"Tél. {phone}")
    if email:
        lines.append(email)
    return "\n".join(lines)


def _first_name(candidate: Candidate) -> str:
    first = (candidate.name or "").strip().split(" ")[0]
    return f"Bonjour {first}," if first else "Bonjour,"


# « mon appartement », « ma maison »… in the e-mails, by kind of property.
_POSSESSIVE = {"apartment": "mon appartement", "parking": "ma place de parking", "cellar": "ma cave"}


def place(property_) -> str:
    """How the e-mails name the property: « mon appartement « Studio Capitole » »."""
    kind = getattr(property_.kind, "value", property_.kind)
    return f"{_POSSESSIVE.get(kind, 'mon logement')} « {property_.name} »"


def _place(name: str) -> str:
    """A name already worded by place(), or a bare name (« le logement « X » »)."""
    return name if name.startswith(("mon ", "ma ")) else f"le logement « {name} »"


def opening(candidate: Candidate, property_name: str, now: datetime | None = None) -> str:
    """Thanks matching where the candidate stands: visit to come, visit done or file only."""
    now = now or datetime.now()
    visit = candidate.visit_at
    if visit is not None and visit > now and candidate.status in ("new", "visit"):
        return (f"Merci pour votre intérêt pour {_place(property_name)}. Je vous confirme la visite "
                f"du {visit:%d/%m/%Y} à {visit:%H}h{visit:%M}.")
    if visit is not None and visit <= now:
        return f"Merci d’avoir visité {_place(property_name)} le {visit:%d/%m/%Y} et pour votre candidature."
    if candidate.status == "visited":
        return f"Merci d’avoir visité {_place(property_name)} et pour votre candidature."
    return f"Merci pour votre candidature pour {_place(property_name)}."


def _ratio_text(income_cents: int, monthly_cost_cents: int) -> str:
    ratio = f"{income_cents / monthly_cost_cents:.1f}".replace(".", ",")
    return (f"Le loyer charges comprises de {_euros(monthly_cost_cents)} en représente une part importante : "
            f"vos revenus sont de {ratio} fois le loyer, quand l’usage, notamment celui des assurances contre "
            f"les impayés, est d’au moins {MIN_RATIO:.0f} fois.")


# Situations whose income stops at a date, as said in the guarantor e-mail.
_LIMITED = {"cdd": "un CDD", "temp": "des missions ou petits boulots", "apprentice": "une alternance",
            "student": "des études"}


def _and(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " et " + parts[-1]


def guarantor_reason(candidate: Candidate, monthly_cost_cents: int) -> str:
    """Why a guarantor is asked, worded for the candidate's situations (one or several)."""
    income = candidate.income_cents or 0
    amount = _euros(income) + " nets par mois" if income else ""
    kinds = occupations_of(candidate)
    kind = kinds[0] if len(kinds) == 1 else ""
    limited = [key for key in kinds if key in _LIMITED]
    if len(kinds) > 1:
        what = _and([_LIMITED.get(key) or OCCUPATIONS[key].lower() for key in kinds])
        if limited and income:
            first = (f"Vous cumulez {what} : l’ensemble de vos revenus ({amount}) est pris en compte, mais "
                     "une partie dépend de contrats ou d’études à durée limitée.")
        elif limited:
            first = f"Vous cumulez {what} ; vos revenus ne sont pas encore indiqués dans votre dossier."
        else:
            first = (f"Vous cumulez {what} : l’ensemble de vos revenus ({amount}) est pris en compte."
                     if income else f"Vous cumulez {what} ; vos revenus ne sont pas encore indiqués.")
    elif kind == "student":
        first = (f"Pendant vos études, vos revenus ({amount}, job étudiant ou bourse) sont appréciables, "
                 "mais ils dépendent souvent de votre emploi du temps." if income else
                 "Votre dossier ne fait pas apparaître de revenus propres, ce qui est fréquent pendant les études.")
    elif kind == "apprentice":
        first = (f"En alternance, votre rémunération ({amount}) est prise en compte, mais elle s’arrête avec "
                 "votre contrat." if income else
                 "En alternance, votre rémunération n’est pas encore indiquée dans votre dossier.")
    elif kind in ("cdd", "temp"):
        first = (f"Vos revenus en CDD, intérim ou missions ({amount}) sont bien pris en compte, mais leur durée "
                 "n’est pas garantie au-delà de vos contrats en cours." if income else
                 "Vos revenus en CDD, intérim ou missions ne sont pas encore indiqués dans votre dossier.")
    elif kind == "self":
        first = (f"Les revenus d’une activité indépendante ({amount} en moyenne) varient d’un mois à l’autre."
                 if income else "Les revenus de votre activité indépendante ne sont pas encore indiqués.")
    elif kind == "jobseeker":
        first = (f"Vos revenus actuels ({amount}, allocations comprises) sont pris en compte." if income else
                 "Votre dossier ne fait pas apparaître de revenus pour le moment.")
    else:
        first = (f"Vos revenus indiqués sont de {amount}." if income else
                 "Votre dossier ne fait pas apparaître de revenus propres.")
    if income and monthly_cost_cents:
        return f"{first} {_ratio_text(income, monthly_cost_cents)}"
    return first


def received_text(missing: list[str], done: int, tenant: list[Section]) -> list[str]:
    """What the candidate already sent: nothing (the full list follows), a part, or all."""
    if done == 0:
        return ["", "Je n’ai pas encore reçu les pièces de votre propre dossier ; en voici la liste :", "",
                as_text(tenant, "").strip()]
    if missing:
        return ["", "J’ai bien reçu une partie de votre dossier, merci. Il me manque encore :",
                *[f"- {label}" for label in missing]]
    return ["", "J’ai bien reçu toutes les pièces de votre dossier, merci."]


def guarantor_request(candidate: Candidate, property_name: str, monthly_cost_cents: int,
                      guarantor: list[Section], tenant: list[Section] | None = None,
                      checked: set[str] | None = None, sign: str = "Bien cordialement,",
                      now: datetime | None = None) -> str:
    """E-mail asking a candidate for a guarantor, with the reason. Worded as a request: a landlord
    insured against unpaid rent may not require a guarantor, except from a student or an
    apprentice (loi n° 89-462, art. 22-1); and Visale is offered as a free alternative."""
    lines = [_first_name(candidate), "", opening(candidate, property_name, now),
             "", guarantor_reason(candidate, monthly_cost_cents), "",
             "Pour renforcer votre dossier, je vous propose d’y ajouter un garant : une personne (un parent "
             "par exemple) qui s’engage à payer le loyer si vous ne pouviez plus le faire. La garantie Visale "
             "d’Action Logement est également acceptée, mais pèse moins dans le dossier qu’un véritable garant."]
    if tenant is not None:
        mine = progress(candidate, checked or set(), tenant, [], [])
        lines += received_text(mine["missing"], mine["done"], tenant)
    lines += [
        "", "Si vous avez un garant, voici les pièces à me transmettre :", "",
        as_text(guarantor, "Pièces à fournir par le garant").split("\n", 2)[-1].strip(),
        "", "Ainsi qu’une attestation sur l’honneur, datée et signée, sur ce modèle :", "",
        GUARANTOR_LETTER.strip(), "", sign,
    ]
    return "\n".join(lines)


def missing_request(candidate: Candidate, property_name: str, missing: list[str],
                    sign: str = "Bien cordialement,", now: datetime | None = None) -> str:
    """E-mail listing the documents still missing (candidate and guarantors)."""
    return "\n".join([_first_name(candidate), "", opening(candidate, property_name, now), "",
                      "Pour compléter votre dossier, il me manque :", *[f"- {label}" for label in missing],
                      *(["", GUARANTEE_NOTE] if suggest_guarantee(candidate) else []), "", sign])


def suggest_guarantee(candidate: Candidate, guarantors: list | None = None) -> bool:
    """No guarantor and no Visale yet: the e-mails mention that one strengthens the file."""
    return not guarantors and candidate.guarantee not in ("person", "visale", "other")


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
                if all(item.optional for item in section.items):
                    continue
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
