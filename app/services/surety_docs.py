"""What the tenants and their guarantors fill in and sign before the lease is signed: the
information sheet (fiche de renseignements) of each tenant and each guarantor, and the
guarantor's deed (acte de cautionnement). Both are prefilled with what is known from the lease,
its guarantees and the retained candidate; the rest is left blank to be written by hand.

The deed is worded as the official model of service-public.gouv.fr (OFFICIAL_MODEL): rent and
revision terms, amount and duration of the commitment, the penultimate paragraph of article 22-1
of the loi du 6 juillet 1989 and article 2297 of the Code civil. It is signed by hand.
No social security number is asked: it is not among the documents a landlord may request.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlmodel import Session, select

from app.models import Candidate, CandidateGuarantor, Contact, LeaseGuarantee, Property, Tenant, User
from app.services import civility, lease_doc
from app.services.identity import display_name, landlord_lines
from app.services.simple_pdf import Line, render
from app.services.text import normalize

BLANK = "……………………………"
CERTIFY = "« Lu et approuvé, je certifie la pleine exactitude des informations ci-dessus »"
HAND_SIGNED = ("L’acte de cautionnement doit être signé à la main par la caution (signature manuscrite sur "
               "papier, ni signature électronique ni copie), avant la signature du bail.")
# Months covered by default when no amount guaranteed is set: the lease's first term.
TERM_MONTHS = {"3y": 36, "1y": 12, "9m": 9, "6y": 72}
ARTICLE_2297 = (
    "« Si la caution est privée des bénéfices de discussion ou de division, elle reconnaît ne pouvoir exiger du "
    "créancier qu’il poursuive d’abord le débiteur ou qu’il divise ses poursuites entre les cautions. À défaut, "
    "elle conserve le droit de se prévaloir de ces bénéfices. »"
)
# Where the official model can be filled in online.
OFFICIAL_MODEL = "https://www.service-public.gouv.fr/simulateur/calcul/ActeCautionnement"
ARTICLE_22_1 = (
    "« Lorsque le cautionnement d’obligations résultant d’un contrat de location conclu en application du présent "
    "titre ne comporte aucune indication de durée ou lorsque la durée du cautionnement est stipulée indéterminée, "
    "la caution peut le résilier unilatéralement. La résiliation prend effet au terme du contrat de location, "
    "qu’il s’agisse du contrat initial ou d’un contrat reconduit ou renouvelé au cours duquel le bailleur reçoit "
    "notification de la résiliation. »"
)


@dataclass
class Surety:
    """A guarantor (caution personne physique) of the lease, with what is known of them."""

    key: str  # « g<id> » for a guarantee of the lease, « c<id> » for a candidate's guarantor
    name: str
    email: str | None = None
    phone: str | None = None
    address: str | None = None
    income_cents: int | None = None
    relation: str | None = None
    limit_cents: int | None = None
    ends_on: object = None
    gender: str = "unknown"  # of the linked contact (services/civility.py)
    # What is left blank on the forms, to be written by hand (see PREFILL).
    blank: set = field(default_factory=set)

    def shown(self, part: str) -> bool:
        return part not in self.blank


# What can be prefilled on the guarantor's sheet and deed, or left blank when unsure.
PREFILL = {
    "address": "Adresse",
    "contact": "Téléphone et e-mail",
    "relation": "Lien avec le locataire",
    "income": "Revenus (fiche de renseignements)",
    "rent": "Loyer, charges et révision (acte)",
    "limit": "Montant de l’engagement (acte)",
    "duration": "Durée de l’engagement (acte)",
}


def blank_of(options: dict | None, name: str) -> set:
    stored = (options or {}).get("surety_blank") or {}
    return {part for part in stored.get(normalize(name), []) if part in PREFILL} if isinstance(stored, dict) else set()


def set_prefill(options: dict, name: str, prefilled: list[str]) -> dict:
    """Keep what is prefilled for this guarantor (by name, so it follows them from the candidate's
    file to the lease); the rest is left blank."""
    stored = dict(options.get("surety_blank") or {})
    blank = sorted(set(PREFILL) - set(prefilled))
    if blank:
        stored[normalize(name)] = blank
    else:
        stored.pop(normalize(name), None)
    return dict(options, surety_blank=stored)


def candidate_of(session: Session, tenant: Tenant) -> Candidate | None:
    return session.exec(select(Candidate).where(Candidate.tenant_id == tenant.id)).first()


def _gender(person) -> str:
    return civility.gender_of(person)


def sureties(session: Session, tenant: Tenant, options: dict | None = None) -> list[Surety]:
    """The guarantors of the lease (« Garanties » of the lease), completed by those given in the
    retained candidate's file (same name), and the candidate's guarantors not yet on the lease;
    with ``options`` (of the lease), what is to be left blank."""
    candidate = candidate_of(session, tenant)
    offered = list(session.exec(select(CandidateGuarantor).where(CandidateGuarantor.candidate_id == candidate.id)
                                .order_by(CandidateGuarantor.id)).all()) if candidate else []
    by_name = {normalize(person.name): person for person in offered}
    found: list[Surety] = []
    for row in session.exec(select(LeaseGuarantee).where(LeaseGuarantee.tenant_id == tenant.id,
                                                         LeaseGuarantee.kind == "person").order_by(LeaseGuarantee.id)):
        person = by_name.pop(normalize(row.name), None)
        found.append(Surety(
            key=f"g{row.id}", name=row.name, email=row.email or (person.email if person else None),
            phone=row.phone or (person.phone if person else None), address=row.address,
            income_cents=person.income_cents if person else None, relation=person.relation if person else None,
            limit_cents=row.limit_cents, ends_on=row.ends_on,
            gender=_gender(row) if _gender(row) != civility.UNKNOWN else _gender(person)))
    found += [Surety(key=f"c{person.id}", name=person.name, email=person.email, phone=person.phone,
                     income_cents=person.income_cents, relation=person.relation, gender=_gender(person))
              for person in by_name.values()]
    for surety in found:
        surety.blank = blank_of(options, surety.name)
    return found


def find(session: Session, tenant: Tenant, key: str, options: dict | None = None) -> Surety:
    for surety in sureties(session, tenant, options):
        if surety.key == key:
            return surety
    raise LookupError("Caution introuvable.")


def _field(label: str, value: str | None) -> Line:
    return Line(f"{label} : {value.strip() if value and value.strip() else BLANK}")


def _section(title: str) -> Line:
    return Line(title, bold=True, space_before=10)


def _tenant_address(session: Session, tenant: Tenant, options: dict) -> str | None:
    if options.get("tenant_current_address"):
        return options["tenant_current_address"]
    contact = session.get(Contact, tenant.contact_id) if tenant.contact_id else None
    return contact.address if contact is not None else None


def _signature_block(who: str) -> list[Line]:
    return [
        Line("Fait à " + BLANK + ", le " + BLANK, space_before=14),
        Line(f"Signature {who}, précédée de la mention manuscrite {CERTIFY} :", space_before=6),
        Line(" ", space_before=50),
    ]


def info_sheets_pdf(session: Session, landlord: User, property_: Property, tenant: Tenant, options: dict,
                    cotenants: list[str] = ()) -> bytes:
    """One sheet per tenant (co-tenants included), then one per guarantor."""
    candidate = candidate_of(session, tenant)
    people = [(tenant.name, tenant.email, tenant.phone, _tenant_address(session, tenant, options),
               lease_doc.field(options, "occupation"), candidate.income_cents if candidate else None, True)]
    people += [(name, None, None, None, None, None, False) for name in cotenants]
    lines: list[Line] = []
    intro = Line(f"Logement : {property_.address} — bailleur : {display_name(landlord, property_)} — "
                 f"bail à compter du {lease_doc._fr(tenant.lease_start)}.", size=9, align="center")
    for name, email, phone, address, occupation, income, main in people:
        lines += [
            Line("Fiche de renseignements du locataire", size=16, bold=True, align="center", new_page=True),
            intro,
            Line("Chaque locataire signataire du bail remplit et signe sa fiche. Les champs déjà remplis sont à "
                 "vérifier ; complétez les autres.", size=9, align="center", space_before=4),
            _section("Identité"),
            _field("Nom et prénom(s)", name),
            _field("Date et lieu de naissance", lease_doc.field(options, "tenant_birth") if main else None),
            _field("Nationalité", lease_doc.field(options, "nationality") if main else None),
            _field("Adresse actuelle", address),
            _field("Téléphone", phone),
            _field("E-mail", email),
            _section("Situation familiale"),
            _field("Situation de famille", lease_doc.field(options, "marital") if main else None),
            _field("Nombre d’enfants à charge", None),
            _field("N° d’allocataire CAF (si aide au logement)", None),
            _section("Situation professionnelle"),
            _field("Emploi occupé ou situation", occupation),
            _field("Type de contrat (CDI, CDD, indépendant, étudiant…)", None),
            _field("Date d’embauche", None),
            _field("Employeur (nom, adresse, téléphone)", None),
            _section("Ressources mensuelles"),
            _field("Revenus nets mensuels", lease_doc._euros(income) if income else None),
            _field("Autres revenus (à préciser)", None),
            _section("Paiement du loyer"),
            _field("Banque", None),
            _field("IBAN du compte qui paiera le loyer", None),
            Line("Le locataire certifie l’exactitude des informations ci-dessus ; une fausse déclaration ou "
                 "l’omission d’une information importante engage sa responsabilité.", size=9, space_before=10),
            *_signature_block("du locataire"),
        ]
    for surety in sureties(session, tenant, options):
        show = surety.shown
        lines += [
            Line("Fiche de renseignements de la caution", size=16, bold=True, align="center", new_page=True),
            intro,
            Line(f"Caution de : {', '.join([tenant.name, *cotenants])}"
                 + (f" — lien : {surety.relation}" if surety.relation and show("relation") else ""), size=9, align="center", space_before=4),
            Line("À remplir et signer par la caution avant la signature du bail, avec l’acte de cautionnement "
                 "signé à la main.", size=9, bold=True, align="center", space_before=4),
            _section("Identité"),
            _field("Nom et prénom(s)", surety.name),
            _field("Date et lieu de naissance", None),
            _field("Nationalité", None),
            _field("Adresse", surety.address if show("address") else None),
            _field("Téléphone", surety.phone if show("contact") else None),
            _field("E-mail", surety.email if show("contact") else None),
            _section("Situation familiale"),
            _field("Situation de famille", None),
            _field("Nombre d’enfants à charge", None),
            _section("Situation professionnelle"),
            _field("Emploi occupé ou situation (salarié en CDI, indépendant, retraité…)", None),
            _field("Date d’embauche", None),
            _field("Employeur (nom, adresse, téléphone)", None),
            _section("Ressources mensuelles"),
            _field("Revenus nets mensuels",
                   lease_doc._euros(surety.income_cents) if surety.income_cents and show("income") else None),
            _field("Autres revenus (à préciser)", None),
            Line("La caution certifie l’exactitude des informations ci-dessus ; une fausse déclaration ou "
                 "l’omission d’une information importante engage sa responsabilité.", size=9, space_before=10),
            *_signature_block("de la caution"),
        ]
    return render(lines, title=f"Fiches de renseignements — {tenant.name}")


def default_limit(tenant: Tenant, options: dict) -> int:
    """Rent and charges over the lease's first term, when no amount guaranteed is set."""
    if options.get("duration") == "mob":
        months = int(options.get("mobility_months") or 10)
    else:
        months = TERM_MONTHS.get(options.get("duration") or "", 12 if options.get("furnished") else 36)
    return (tenant.rent_cents + (tenant.charges_cents or 0)) * months


def surety_act_pdf(landlord: User, property_: Property, tenant: Tenant, options: dict, surety: Surety,
                   cotenants: list[str] = ()) -> bytes:
    """The guarantor's deed, worded as the official model of service-public.gouv.fr (caution
    solidaire), prefilled; the guarantor signs it by hand."""
    euros, words = lease_doc._euros, lease_doc.euros_in_words
    debtors = " et ".join([tenant.name, *cotenants])
    rent, charges = tenant.rent_cents, tenant.charges_cents or 0
    limit = surety.limit_cents or default_limit(tenant, options)
    start = tenant.lease_start
    landlord_address = ", ".join(landlord_lines(landlord, property_)[:2]) or BLANK
    duration = (f"déterminée, jusqu’au {lease_doc._fr(surety.ends_on)}" if surety.ends_on else "indéterminée")
    show = surety.shown
    if show("rent"):
        rent_text = (f"J’ai pris connaissance du montant du loyer de {words(rent)}, soit {euros(rent)} par mois"
                     + (f" (hors charges ; provision pour charges de {euros(charges)} par mois)" if charges else "")
                     + f". Il sera révisé annuellement tous les {lease_doc._day_month(start) if start else BLANK} "
                     "selon la variation de l’indice de référence des loyers publié par l’INSEE au "
                     f"{options.get('irl_quarter') or '3e trimestre'}.")
    else:
        rent_text = (f"J’ai pris connaissance du montant du loyer de {BLANK} (en toutes lettres), soit {BLANK} "
                     f"(en chiffres) par {BLANK}. Il sera révisé annuellement tous les {BLANK} selon la variation de "
                     f"l’indice de référence des loyers publié par l’INSEE au {BLANK}.")
    amount = (f"{words(limit)}, soit {euros(limit)}" if show("limit")
              else f"{BLANK} (en toutes lettres), soit {BLANK} (en chiffres)")
    lasting = duration if show("duration") else f"{BLANK} (indéterminée, ou déterminée : préciser jusqu’à quand)"
    lines = [
        Line("Acte de cautionnement", size=18, bold=True, align="center"),
        Line("Caution solidaire — article 22-1 de la loi n° 89-462 du 6 juillet 1989", size=9, align="center"),
        Line(HAND_SIGNED, bold=True, space_before=10),
        Line("L’original signé est remis au bailleur au plus tard le jour de la signature du bail : sans lui, le "
             "bail n’est pas signé.", bold=True),
        Line(f"Je {civility.agree(surety.gender, 'soussigné', 'soussignée')} {civility.addressed(surety.name, surety.gender)}, "
             f"{civility.agree(surety.gender, 'né', 'née')} le {BLANK} à {BLANK}, résidant à l’adresse suivante : "
             f"{surety.address if surety.address and show('address') else BLANK}, déclare me porter caution "
             f"solidaire de {debtors} pour les obligations "
             f"résultant du bail qui lui a été consenti par le bailleur {display_name(landlord, property_)}, "
             f"demeurant {landlord_address}, pour la location du logement situé {property_.address}"
             f"{f', à compter du {lease_doc._fr(start)}' if start else ''}.", space_before=12),
        Line(rent_text, space_before=8),
        Line("Cet engagement vaut pour le paiement, en cas de défaillance du locataire, des loyers, des indemnités "
             "d’occupation, des charges, des réparations et des dégradations locatives, des impôts et taxes, des "
             f"frais et dépens de procédure, des coûts des actes dus, dans la limite de {amount}, en principal et "
             "accessoires.", space_before=8),
        Line(f"Cet engagement est valable pour une durée {lasting}.", space_before=8),
        Line("Je reconnais avoir pris connaissance de l’avant-dernier alinéa de l’article 22-1 de la loi du 6 "
             "juillet 1989, selon lequel :", space_before=8),
        Line(ARTICLE_22_1, size=9.5),
        Line("Je reconnais également avoir pris connaissance de l’article 2297 du code civil, selon lequel :",
             space_before=8),
        Line(ARTICLE_2297, size=9.5),
        Line(f"À {BLANK}, le {BLANK}", space_before=16),
        Line("Signature de la caution, à la main :", bold=True, space_before=6),
        Line(" ", space_before=56),
        Line(surety.name),
        Line(f"Modèle officiel : {OFFICIAL_MODEL}", size=8, space_before=18),
    ]
    return render(lines, title=f"Acte de cautionnement — {surety.name}",
                  footer="Acte de cautionnement — à signer à la main — page {page} sur {pages}")
