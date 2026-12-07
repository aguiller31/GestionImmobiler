"""What the tenants and their guarantors fill in and sign before the lease is signed: the
information sheet (fiche de renseignements) of each tenant and each guarantor, and the
guarantor's deed (acte de cautionnement). Both are prefilled with what is known from the lease,
its guarantees and the retained candidate; the rest is left blank to be written by hand.

The deed follows article 22-1 of the loi du 6 juillet 1989 (rent and revision terms reproduced,
explicit knowledge of the commitment, reproduction of its penultimate paragraph, a copy of the
lease given to the guarantor) and article 2297 of the Code civil (the guarantor writes the
amount guaranteed in figures and in words). It is a starting point to reread, not legal advice.
No social security number is asked: it is not among the documents a landlord may request.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlmodel import Session, select

from app.models import Candidate, CandidateGuarantor, Contact, LeaseGuarantee, Property, Tenant, User
from app.services import lease_doc
from app.services.identity import display_name, landlord_lines
from app.services.simple_pdf import Line, render
from app.services.text import normalize

BLANK = "……………………………"
WRITE_LINE = "_" * 80
CERTIFY = "« Lu et approuvé, je certifie la pleine exactitude des informations ci-dessus »"
HAND_SIGNED = ("L’acte de cautionnement doit être signé à la main par la caution (signature manuscrite sur "
               "papier, ni signature électronique ni copie), avant la signature du bail.")
# Months covered by default when no amount guaranteed is set: the lease's first term.
TERM_MONTHS = {"3y": 36, "1y": 12, "9m": 9, "6y": 72}
ARTICLE_22_1 = (
    "« Lorsque le cautionnement d’obligations résultant d’un contrat de location conclu en application du présent "
    "titre ne comporte aucune indication de durée ou lorsque la durée du cautionnement est stipulée indéterminée, "
    "la caution peut le résilier unilatéralement. La résiliation prend effet au terme du contrat de location, "
    "qu’il s’agisse du contrat initial ou d’un contrat reconduit ou renouvelé, au cours duquel le bailleur reçoit "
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


def candidate_of(session: Session, tenant: Tenant) -> Candidate | None:
    return session.exec(select(Candidate).where(Candidate.tenant_id == tenant.id)).first()


def sureties(session: Session, tenant: Tenant) -> list[Surety]:
    """The guarantors of the lease (« Garanties » of the lease), completed by those given in the
    retained candidate's file (same name), and the candidate's guarantors not yet on the lease."""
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
            limit_cents=row.limit_cents, ends_on=row.ends_on))
    found += [Surety(key=f"c{person.id}", name=person.name, email=person.email, phone=person.phone,
                     income_cents=person.income_cents, relation=person.relation) for person in by_name.values()]
    return found


def find(session: Session, tenant: Tenant, key: str) -> Surety:
    for surety in sureties(session, tenant):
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
               options.get("occupation"), candidate.income_cents if candidate else None, True)]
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
            _field("Date et lieu de naissance", options.get("tenant_birth") if main else None),
            _field("Nationalité", options.get("nationality") if main else None),
            _field("Adresse actuelle", address),
            _field("Téléphone", phone),
            _field("E-mail", email),
            _section("Situation familiale"),
            _field("Situation de famille", options.get("marital") if main else None),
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
    for surety in sureties(session, tenant):
        lines += [
            Line("Fiche de renseignements de la caution", size=16, bold=True, align="center", new_page=True),
            intro,
            Line(f"Caution de : {', '.join([tenant.name, *cotenants])}"
                 + (f" — lien : {surety.relation}" if surety.relation else ""), size=9, align="center", space_before=4),
            Line("À remplir et signer par la caution avant la signature du bail, avec l’acte de cautionnement "
                 "signé à la main.", size=9, bold=True, align="center", space_before=4),
            _section("Identité"),
            _field("Nom et prénom(s)", surety.name),
            _field("Date et lieu de naissance", None),
            _field("Nationalité", None),
            _field("Adresse", surety.address),
            _field("Téléphone", surety.phone),
            _field("E-mail", surety.email),
            _section("Situation familiale"),
            _field("Situation de famille", None),
            _field("Nombre d’enfants à charge", None),
            _section("Situation professionnelle"),
            _field("Emploi occupé ou situation (salarié en CDI, indépendant, retraité…)", None),
            _field("Date d’embauche", None),
            _field("Employeur (nom, adresse, téléphone)", None),
            _section("Ressources mensuelles"),
            _field("Revenus nets mensuels", lease_doc._euros(surety.income_cents) if surety.income_cents else None),
            _field("Autres revenus (à préciser)", None),
            Line("La caution certifie l’exactitude des informations ci-dessus ; une fausse déclaration ou "
                 "l’omission d’une information importante engage sa responsabilité.", size=9, space_before=10),
            *_signature_block("de la caution"),
        ]
    return render(lines, title=f"Fiches de renseignements — {tenant.name}")


def default_limit(tenant: Tenant, options: dict) -> int:
    """Rent and charges over the lease's first term, when no amount guaranteed is set."""
    months = TERM_MONTHS.get(options.get("duration") or "", 12 if options.get("furnished") else 36)
    return (tenant.rent_cents + (tenant.charges_cents or 0)) * months


def surety_act_pdf(landlord: User, property_: Property, tenant: Tenant, options: dict, surety: Surety,
                   cotenants: list[str] = ()) -> bytes:
    """The deed of joint and several guarantee (caution solidaire) of one guarantor."""
    euros, words = lease_doc._euros, lease_doc.euros_in_words
    debtors = " et ".join([tenant.name, *cotenants])
    themselves = "eux-mêmes" if cotenants else "lui-même"
    rent, charges = tenant.rent_cents, tenant.charges_cents or 0
    limit = surety.limit_cents or default_limit(tenant, options)
    start = tenant.lease_start
    revision = f"{start.day:02d}/{start.month:02d}" if start else "…"
    landlord_address = ", ".join(landlord_lines(landlord, property_)[:2])
    duration = (f"une durée déterminée, jusqu’au {lease_doc._fr(surety.ends_on)}" if surety.ends_on
                else "une durée indéterminée")
    lines = [
        Line("Acte de cautionnement solidaire", size=18, bold=True, align="center"),
        Line("Article 22-1 de la loi n° 89-462 du 6 juillet 1989 — articles 2288 et suivants du Code civil",
             size=9, align="center"),
        Line(HAND_SIGNED, bold=True, space_before=10),
        Line("La caution écrit elle-même la mention prévue plus bas (montant en chiffres et en lettres), puis date "
             "et signe. L’original est remis au bailleur au plus tard le jour de la signature du bail : sans lui, le "
             "bail n’est pas signé.", bold=True),
        Line(f"Je soussigné(e) {surety.name}, né(e) le {BLANK} à {BLANK}, demeurant "
             f"{surety.address or BLANK},", space_before=12),
        Line(f"déclare me porter caution solidaire de {debtors}, pour les obligations résultant du contrat de "
             f"location qui lui est consenti par {display_name(landlord, property_)}"
             + (f", demeurant {landlord_address}," if landlord_address else ",")
             + f" pour le logement situé {property_.address}, à compter du {lease_doc._fr(start)}."),
        Line("Loyer et conditions de sa révision, tels qu’ils figurent au contrat de location", bold=True, space_before=10),
        Line(f"Le loyer mensuel est de {words(rent)} ({euros(rent)}) hors charges"
             + (f", auquel s’ajoute une provision pour charges de {words(charges)} ({euros(charges)}), avec "
                "régularisation annuelle en fonction des dépenses réelles" if charges else "")
             + (", ainsi que la taxe d’enlèvement des ordures ménagères" if options.get("teom") else "") + "."),
        Line(f"Il est révisé chaque année le {revision} selon la variation de l’indice de référence des loyers (IRL) "
             f"publié par l’INSEE ; trimestre de référence : IRL du {options.get('irl_quarter') or '3e trimestre'}."),
        Line("Étendue de l’engagement", bold=True, space_before=10),
        Line(f"Je m’engage, dans la limite de {words(limit)} ({euros(limit)}), à payer au bailleur, sur mes revenus "
             f"et sur mes biens, ce que lui doit le locataire en cas de défaillance de celui-ci : loyers, charges, "
             "taxes, indemnités d’occupation, réparations locatives et dégradations, frais de procédure dus en "
             "vertu du bail et de ses renouvellements. Je renonce aux bénéfices de discussion et de division : le "
             "bailleur peut me demander le paiement sans poursuivre d’abord le locataire."),
        Line(f"Cet engagement est pris pour {duration}. Je reconnais avoir pris connaissance de l’avant-dernier "
             f"alinéa de l’article 22-1 de la loi du 6 juillet 1989 : {ARTICLE_22_1}"),
        Line("Je reconnais avoir reçu un exemplaire du contrat de location et avoir une parfaite connaissance de la "
             "nature et de l’étendue de mon engagement."),
        Line("Mention à écrire de la main de la caution", bold=True, new_page=True),
        Line(f"« En me portant caution solidaire de {debtors}, dans la limite de la somme de {euros(limit)} "
             f"({words(limit)}) couvrant le paiement du principal, des intérêts et, le cas échéant, des pénalités ou "
             f"intérêts de retard, je m’engage à rembourser au bailleur les sommes dues sur mes revenus et mes biens "
             f"si {debtors} n’y satisf{'ont' if cotenants else 'ait'} pas {themselves}. En renonçant au bénéfice de discussion, je m’oblige "
             f"solidairement avec {debtors} et ne peux exiger que le bailleur poursuive d’abord le locataire. »",
             size=9.5),
        *[Line(WRITE_LINE, space_before=12) for _ in range(10)],
        Line("Fait à " + BLANK + ", le " + BLANK, space_before=14),
        Line("Signature de la caution, à la main, précédée de « Lu et approuvé » :", bold=True, space_before=6),
        Line(" ", space_before=60),
        Line("Le bailleur remet à la caution un exemplaire du contrat de location.", size=9),
    ]
    return render(lines, title=f"Acte de cautionnement — {surety.name}",
                  footer="Acte de cautionnement — à signer à la main — page {page} sur {pages}")
