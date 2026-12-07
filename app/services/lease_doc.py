"""Lease contracts (bail d'habitation, loi du 6 juillet 1989 modifiée ALUR) and amendments
(avenants) as PDF, from the lease and property data plus a short form.

It follows the structure of the standard lease (décret n° 2015-587 du 29 mai 2015): parties,
housing, dates and duration, rent and charges, deposit, guarantees, special clauses, annexes.
A parking space or a cellar rented on its own is not a home: the loi de 1989 does not apply and
the contract follows the Code civil (articles 1709 and following), with a duration, a notice
period, a deposit and an indexation agreed freely. ``parking_lease_pdf`` prints that contract.

It is a starting point to reread, not legal advice.
"""

from __future__ import annotations

from datetime import date

from app.models import Property, PropertyKind, Tenant, User
from app.services.bookings import MONTHS
from app.services.identity import display_name, landlord_lines, tenant_address
from app.services import signature as signature_svc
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


PARKING_DURATIONS = {
    "indefinite": "durée indéterminée",
    "1y": "un an, renouvelé tacitement par périodes d’un an",
    "3y": "trois ans, renouvelé tacitement par périodes d’un an",
}
NOTICES = {"1": "un mois", "2": "deux mois", "3": "trois mois"}
INDEXES = {
    "none": "",
    "ilc": "indice des loyers commerciaux (ILC)",
    "irl": "indice de référence des loyers (IRL)",
    "icc": "indice du coût de la construction (ICC)",
}


def is_standalone(property_: Property) -> bool:
    """A parking or a cellar rented on its own: Code civil contract, not a housing lease."""
    return property_.kind in (PropertyKind.PARKING, PropertyKind.CELLAR)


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


def parse_parking_form(form) -> dict:
    duration = str(form.get("duration", "indefinite"))
    notice = str(form.get("notice", "1"))
    index = str(form.get("index", "none"))
    if duration not in PARKING_DURATIONS or notice not in NOTICES or index not in INDEXES:
        raise ValueError("Durée, préavis ou indice invalide.")
    return {
        "duration": duration,
        "notice": notice,
        "index": index,
        "spot": str(form.get("spot", "")).strip()[:100],
        "vehicle": str(form.get("vehicle", "")).strip()[:100],
        "access": str(form.get("access", "")).strip()[:200],
        "description": str(form.get("description", "")).strip()[:3000],
        "clauses": str(form.get("clauses", "")).strip()[:5000],
        "signed_at": str(form.get("signed_at", "")).strip()[:100],
    }


def parking_lease_pdf(landlord: User, property_: Property, tenant: Tenant, options: dict,
                      guarantors: list[str] = (), cotenants: list[str] = ()) -> bytes:
    cellar = property_.kind == PropertyKind.CELLAR
    thing = "la cave" if cellar else "l’emplacement"
    rent, charges = tenant.rent_cents, tenant.charges_cents
    numbers = iter(range(1, 20))
    h = lambda text: Line(f"{next(numbers)}. {text}", size=12, bold=True, space_before=14)  # noqa: E731
    lines = [
        Line("Contrat de location", size=18, bold=True, align="center"),
        Line("d’une cave" if cellar else "d’un emplacement de stationnement", size=11, align="center"),
        Line("Articles 1709 et suivants du Code civil — location non soumise à la loi du 6 juillet 1989",
             size=9, align="center"),
        h("Parties"),
        Line(f"Bailleur : {', '.join([display_name(landlord, property_), *landlord_lines(landlord, property_)])}"),
        Line(("Locataires : " if cotenants else "Locataire : ")
             + ", ".join([tenant.name, *cotenants, *tenant_address(tenant, property_)])
             + (f" ({tenant.email})" if tenant.email and not cotenants else "")),
        h("Objet"),
        Line(f"Le bailleur loue au locataire {thing} situé{'e' if cellar else ''} {property_.address}"
             + (f", lot {property_.lot}" if property_.lot else "")
             + (f", {'cave' if cellar else 'place'} n° {options['spot']}" if options["spot"] else "")
             + (f", niveau {property_.floor}" if property_.floor else "") + "."),
    ]
    if options["description"]:
        lines.append(Line(options["description"]))
    if cellar:
        lines.append(Line("La cave est destinée exclusivement au rangement d’objets personnels. Il est interdit d’y "
                          "habiter, d’y exercer une activité ou d’y entreposer des produits inflammables ou dangereux."))
    else:
        lines.append(Line(
            "L’emplacement est destiné exclusivement au stationnement d’un véhicule"
            + (f" ({options['vehicle']})" if options["vehicle"] else "")
            + ". Il est interdit d’y entreposer des objets, des produits inflammables ou dangereux, d’y effectuer "
              "des réparations autres que de simple entretien ou d’y laisser un véhicule hors d’usage."
        ))
    if options["access"]:
        lines.append(Line(f"Moyens d’accès remis : {options['access']}. Ils seront restitués en fin de location."))
    lines += [
        h("Durée"),
        Line(f"Le contrat prend effet le {_fr(tenant.lease_start)} pour une "
             + ("" if options["duration"] == "indefinite" else "durée de ")
             + PARKING_DURATIONS[options["duration"]] + "."),
        Line(f"Chaque partie peut y mettre fin à tout moment par lettre recommandée avec accusé de réception, "
             f"remise en main propre contre récépissé ou acte de commissaire de justice, avec un préavis de "
             f"{NOTICES[options['notice']]}." if options["duration"] == "indefinite" else
             f"Chaque partie peut donner congé pour la fin d’une période, avec un préavis de "
             f"{NOTICES[options['notice']]}, par lettre recommandée avec accusé de réception, remise en main propre "
             "contre récépissé ou acte de commissaire de justice."),
        h("Loyer et charges"),
        Line(f"Loyer mensuel : {_euros(rent)}"
             + (f", charges : {_euros(charges)} par mois, soit {_euros(rent + charges)}." if charges else ".")),
        Line("Payable d’avance" + (f", au plus tard le {tenant.rent_due_day} de chaque mois." if tenant.rent_due_day else ".")),
    ]
    if options["index"] != "none":
        when = f"le {_day_month(tenant.revision_date)}" if tenant.revision_date else "à la date anniversaire du contrat"
        lines.append(Line(f"Le loyer est révisé chaque année {when} selon l’"
                          f"{INDEXES[options['index']]}, le dernier indice publié à la signature servant de référence."))
    else:
        lines.append(Line("Le loyer n’est pas indexé."))
    lines += [
        h("Dépôt de garantie"),
        Line(f"Montant : {_euros(tenant.deposit_cents)}. Il ne porte pas intérêt et est restitué dans un délai de deux "
             "mois après la restitution des moyens d’accès, déduction faite des sommes dues et justifiées."
             if tenant.deposit_cents else "Aucun dépôt de garantie n’est demandé."),
    ]
    if guarantors:
        lines += [h("Garanties"), Line("Cautionnement de : " + ", ".join(guarantors) + " (acte de cautionnement annexé).")]
    lines += [
        h("Obligations et résiliation"),
        Line("Le locataire use des lieux paisiblement et conformément à leur destination, respecte le règlement de "
             "copropriété ou de l’immeuble, répond des dégradations, assure les risques liés à la location et en "
             "justifie à première demande. La sous-location et la cession du contrat sont interdites sans accord "
             "écrit du bailleur."),
        Line("À défaut de paiement d’un seul terme de loyer à son échéance ou d’exécution d’une clause du contrat, "
             "et un mois après une mise en demeure restée sans effet, le contrat sera résilié de plein droit."),
    ]
    if options["clauses"]:
        lines += [h("Clauses particulières"), Line(options["clauses"])]
    lines += [
        Line(f"Fait en deux exemplaires originaux, {options['signed_at'].rstrip('.') or 'à …, le …'}.", space_before=18),
        Line("Le bailleur (« lu et approuvé »)                                        Le locataire (« lu et approuvé »)", space_before=10),
        *signature_svc.pdf_lines(landlord),
        Line(" ", space_before=40),
    ]
    return render(lines, title=f"Bail {property_.name} — {tenant.name}")


def _day_month(day) -> str:
    return f"{'1er' if day.day == 1 else day.day} {MONTHS[day.month - 1]}"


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
        Line(f"Bailleur : {', '.join([display_name(landlord, property_), *landlord_lines(landlord, property_)])}"),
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
            "Révision annuelle du loyer "
            + (f"le {_day_month(tenant.revision_date)} de chaque année" if tenant.revision_date
               else "à la date anniversaire du contrat")
            + " selon l’indice de référence des loyers (IRL)"
            + (f", trimestre de référence : {options['irl_quarter']}." if options["irl_quarter"] else ".")
        ),
    ]
    if options["previous_rent"]:
        lines.append(Line(f"Loyer du précédent locataire (si départ depuis moins de 18 mois) : {options['previous_rent']}."))
    if property_.rent_reference_cents or property_.rent_reference_max_cents:
        parts = []
        if property_.rent_reference_cents:
            parts.append(f"loyer de référence : {_euros(property_.rent_reference_cents)} par m²")
        if property_.rent_reference_max_cents:
            parts.append(f"loyer de référence majoré : {_euros(property_.rent_reference_max_cents)} par m²")
        lines.append(Line("Logement situé en zone d’encadrement des loyers — " + ", ".join(parts) + " de surface habitable."))
    else:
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
        *signature_svc.pdf_lines(landlord),
        Line(" ", space_before=40),
    ]
    return render(lines, title=f"Bail {property_.name} — {tenant.name}")


def amendment_pdf(landlord: User, property_: Property, tenant: Tenant, subject: str, text: str, effective: date | None) -> bytes:
    lines = [
        Line("Avenant au contrat de location", size=18, bold=True, align="center"),
        Line(f"{'Location du' if is_standalone(property_) else 'Bail du'} {_fr(tenant.lease_start)} — {property_.address}",
             size=11, align="center"),
        Line("Entre les soussignés", bold=True, space_before=14),
        Line(f"Bailleur : {', '.join([display_name(landlord, property_), *landlord_lines(landlord, property_)])}"),
        Line(f"Locataire : {', '.join([tenant.name, *tenant_address(tenant, property_)])}"),
        Line(f"Objet : {subject}", bold=True, space_before=14),
        Line(text, space_before=6),
        Line(f"Date d’effet : {_fr(effective)}." if effective else "Date d’effet : à la signature.", space_before=10),
        Line("Les autres clauses du contrat de location demeurent inchangées.", space_before=10),
        Line("Fait en deux exemplaires originaux, à …, le …", space_before=18),
        Line("Le bailleur                                                                       Le locataire", space_before=10),
        *signature_svc.pdf_lines(landlord),
    ]
    return render(lines, title=f"Avenant — {subject}")
