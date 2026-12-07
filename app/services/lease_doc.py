"""Lease contracts (bail d'habitation, loi du 6 juillet 1989 modifiée ALUR) and amendments
(avenants) as PDF, from the lease and property data plus a short form.

It follows the structure of the standard lease (décret n° 2015-587 du 29 mai 2015): parties,
housing, dates and duration, rent and charges, deposit, guarantees, special clauses, annexes.
It is a starting point to reread, not legal advice.
"""

from __future__ import annotations

from datetime import date

from app.models import Property, Tenant, User
from app.services.identity import display_name, landlord_lines, tenant_address
from app.services.simple_pdf import Line, render

ANNEXES = [
    ("dpe", "Diagnostic de performance énergétique (DPE)"),
    ("erp", "État des risques (ERP)"),
    ("crep", "Constat de risque d’exposition au plomb (logement d’avant 1949)"),
    ("electricity", "État de l’installation intérieure d’électricité (plus de 15 ans)"),
    ("gas", "État de l’installation intérieure de gaz (plus de 15 ans)"),
    ("asbestos", "Repérage amiante (permis de construire avant le 1er juillet 1997)"),
    ("noise", "Diagnostic bruit (zone de bruit d’aérodrome)"),
    ("notice", "Notice d’information (arrêté du 29 mai 2015)"),
    ("inspection", "État des lieux d’entrée"),
    ("inventory", "Inventaire et état détaillé du mobilier (meublé)"),
    ("copro", "Extraits du règlement de copropriété"),
    ("guarantor", "Acte de cautionnement"),
]

DURATIONS = {"3y": "3 ans", "1y": "1 an", "9m": "9 mois (bail étudiant, non reconduit)", "6y": "6 ans (bailleur personne morale)"}


def _euros(cents: int) -> str:
    whole, rest = divmod(abs(cents), 100)
    return f"{whole:,}".replace(",", " ") + f",{rest:02d} €"


def _surface(value: float | None) -> str:
    return f"{value:g}".replace(".", ",") + " m²" if value else "…"


def _fr(day: date | None) -> str:
    return day.strftime("%d/%m/%Y") if day else "…"


def parse_form(form, property_: Property, tenant: Tenant) -> dict:
    furnished = str(form.get("furnished", "1" if property_.is_furnished else "0")) == "1"
    duration = str(form.get("duration", "1y" if furnished else "3y"))
    if duration not in DURATIONS:
        raise ValueError("Durée du bail invalide.")
    surface_raw = str(form.get("surface", "")).strip().replace(",", ".")
    try:
        surface = float(surface_raw) if surface_raw else property_.surface_m2
    except ValueError as exc:
        raise ValueError("Surface habitable invalide.") from exc
    if surface is not None and not 1 <= surface <= 2000:
        raise ValueError("Surface habitable invalide.")
    return {
        "furnished": furnished,
        "duration": duration,
        "surface": surface,
        "rooms": str(form.get("rooms", "")).strip()[:10],
        "description": str(form.get("description", "")).strip()[:3000],
        "charges_mode": "forfait" if str(form.get("charges_mode", "")) == "forfait" else "provision",
        "irl_quarter": str(form.get("irl_quarter", "")).strip()[:40],
        "previous_rent": str(form.get("previous_rent", "")).strip()[:40],
        "clauses": str(form.get("clauses", "")).strip()[:5000],
        "annexes": [key for key, _ in ANNEXES if form.get(f"annex_{key}")],
        "signed_at": str(form.get("signed_at", "")).strip()[:100],
    }


def lease_pdf(landlord: User, property_: Property, tenant: Tenant, options: dict, guarantors: list[str] = (),
              cotenants: list[str] = ()) -> bytes:
    kind = "meublé" if options["furnished"] else "nu (non meublé)"
    rent, charges = tenant.rent_cents, tenant.charges_cents
    h = lambda text: Line(text, size=12, bold=True, space_before=14)  # noqa: E731
    lines = [
        Line("Contrat de location", size=18, bold=True, align="center"),
        Line(f"Logement {kind} à usage de résidence principale", size=11, align="center"),
        Line("Loi n° 89-462 du 6 juillet 1989 modifiée — décret n° 2015-587 du 29 mai 2015", size=9, align="center"),
        h("I. Désignation des parties"),
        Line(f"Bailleur : {', '.join([display_name(landlord), *landlord_lines(landlord)])}"),
        Line(("Locataires : " if cotenants else "Locataire : ") + ", ".join([tenant.name, *cotenants])
             + (f" ({tenant.email})" if tenant.email and not cotenants else "")),
        h("II. Objet du contrat"),
        Line(f"Adresse du logement : {property_.address}" + (f", lot {property_.lot}" if property_.lot else "")
             + (f", étage {property_.floor}" if property_.floor else "")),
        Line(f"Surface habitable : {_surface(options['surface'])}"
             + (f" — nombre de pièces principales : {options['rooms']}" if options["rooms"] else "")),
    ]
    if options["description"]:
        lines.append(Line(f"Description, équipements et annexes privatives : {options['description']}"))
    lines += [
        h("III. Date de prise d’effet et durée du contrat"),
        Line(f"Prise d’effet : {_fr(tenant.lease_start)}. Durée : {DURATIONS[options['duration']]}"
             + ("." if options["duration"] == "9m" else ", reconduite tacitement dans les conditions prévues par la loi.")),
        h("IV. Conditions financières"),
        Line(f"Loyer mensuel hors charges : {_euros(rent)}."),
        Line(
            f"Charges récupérables : {_euros(charges)} par mois, "
            + ("forfait non régularisable." if options["charges_mode"] == "forfait"
               else "provision avec régularisation annuelle sur justificatifs.")
        ),
        Line(f"Total mensuel : {_euros(rent + charges)}, payable d’avance"
             + (f", au plus tard le {tenant.rent_due_day} de chaque mois." if tenant.rent_due_day else ".")),
        Line(
            "Révision annuelle du loyer à la date anniversaire du contrat selon l’indice de référence des loyers (IRL)"
            + (f", trimestre de référence : {options['irl_quarter']}." if options["irl_quarter"] else ".")
        ),
    ]
    if options["previous_rent"]:
        lines.append(Line(f"Loyer du précédent locataire (si départ depuis moins de 18 mois) : {options['previous_rent']}."))
    lines.append(Line(
        "Si le logement est situé en zone d’encadrement des loyers, le loyer de référence et le loyer de référence "
        "majoré sont indiqués en annexe ou ci-dessous."
    ))
    lines += [
        h("V. Dépôt de garantie"),
        Line(f"Montant : {_euros(tenant.deposit_cents)} (au plus {'deux mois' if options['furnished'] else 'un mois'} "
             "de loyer hors charges). Restitué dans le délai d’un mois après la remise des clés si l’état des lieux de "
             "sortie est conforme à celui d’entrée, de deux mois dans le cas contraire, déduction faite des sommes "
             "dues et justifiées."),
    ]
    if guarantors:
        lines += [h("VI. Garanties"), Line("Cautionnement de : " + ", ".join(guarantors) + " (acte de cautionnement annexé).")]
    lines += [
        h("VII. Clause de solidarité et clause résolutoire"),
        Line("S’il y a plusieurs locataires, ils sont tenus solidairement et indivisiblement du paiement du loyer et "
             "des charges. Le bail sera résilié de plein droit, deux mois après un commandement de payer demeuré "
             "infructueux, à défaut de paiement du loyer, des charges ou du dépôt de garantie, ou à défaut "
             "d’assurance contre les risques locatifs un mois après un commandement demeuré infructueux."),
        h("VIII. Obligations"),
        Line("Le locataire use paisiblement du logement, répond des dégradations, assure les risques locatifs et en "
             "justifie chaque année, et effectue l’entretien courant et les menues réparations. Le bailleur délivre "
             "un logement décent, en assure la jouissance paisible et les réparations autres que locatives."),
        Line("Congé : le locataire peut donner congé à tout moment avec un préavis de "
             + ("un mois." if options["furnished"] else "trois mois (un mois en zone tendue ou dans les cas prévus par la loi).")),
    ]
    if options["clauses"]:
        lines += [h("IX. Clauses particulières"), Line(options["clauses"])]
    if options["annexes"]:
        labels = dict(ANNEXES)
        lines += [h("Annexes jointes"), *[Line(f"• {labels[key]}") for key in options["annexes"]]]
    lines += [
        Line(f"Fait en deux exemplaires originaux, {options['signed_at'] or 'à …, le …'}.", space_before=18),
        Line("Le bailleur (« lu et approuvé »)                                        Le locataire (« lu et approuvé »)", space_before=10),
        Line(" ", space_before=40),
    ]
    return render(lines, title=f"Bail {property_.name} — {tenant.name}")


def amendment_pdf(landlord: User, property_: Property, tenant: Tenant, subject: str, text: str, effective: date | None) -> bytes:
    lines = [
        Line("Avenant au contrat de location", size=18, bold=True, align="center"),
        Line(f"Bail du {_fr(tenant.lease_start)} — {property_.address}", size=11, align="center"),
        Line("Entre les soussignés", bold=True, space_before=14),
        Line(f"Bailleur : {', '.join([display_name(landlord), *landlord_lines(landlord)])}"),
        Line(f"Locataire : {', '.join([tenant.name, *tenant_address(tenant, property_)])}"),
        Line(f"Objet : {subject}", bold=True, space_before=14),
        Line(text, space_before=6),
        Line(f"Date d’effet : {_fr(effective)}." if effective else "Date d’effet : à la signature.", space_before=10),
        Line("Les autres clauses du contrat de location demeurent inchangées.", space_before=10),
        Line("Fait en deux exemplaires originaux, à …, le …", space_before=18),
        Line("Le bailleur                                                                       Le locataire", space_before=10),
    ]
    return render(lines, title=f"Avenant — {subject}")
