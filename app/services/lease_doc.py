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

import calendar
import json
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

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
    ("visale", "Contrat de cautionnement Visale"),
    ("surface", "Mesure de la surface habitable"),
    ("repairs", "Liste des réparations locatives (décret n° 87-712 du 26 août 1987)"),
    ("charges_list", "Liste des charges récupérables (décret n° 87-713 du 26 août 1987)"),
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


def default_irl_quarter(start: date | None) -> str:
    """The IRL of the 3rd quarter last published at the start of the lease: INSEE publishes it in
    mid-October, so before the 15th of October the previous year's is the latest one."""
    if start is None:
        return "3e trimestre"
    year = start.year if (start.month, start.day) >= (10, 15) else start.year - 1
    return f"3e trimestre {year}"


# Text fields of the housing lease form: name → maximum length.
TEXT_FIELDS = {
    "rooms": 10, "description": 3000, "irl_quarter": 40, "irl_value": 20, "previous_rent": 40,
    "previous_rent_date": 40, "last_revision": 40, "clauses": 5000, "signed_at": 100,
    "tenant_birth": 150, "nationality": 60, "occupation": 120, "tenant_current_address": 300, "marital": 80,
    "fiscal_id": 40, "habitat": 20, "regime": 20, "lot": 40, "tantiemes": 40, "period": 60,
    "heating": 120, "hot_water": 120, "private_annexes": 300, "common_equipment": 300, "internet": 120,
    "charges_detail": 1000, "payment_method": 120, "energy_estimate": 80, "energy_year": 10, "visit_hours": 40,
}
FLAGS = ("tense_zone", "teom")
DEFAULT_ANNEXES = ("dpe", "erp", "notice", "inspection", "surface", "repairs", "charges_list")


def defaults(property_: Property, tenant: Tenant) -> dict:
    """The form values before anything is typed: from the property and the lease."""
    furnished = bool(property_.is_furnished)
    options = {key: "" for key in TEXT_FIELDS}
    options.update({
        "furnished": furnished, "duration": "1y" if furnished else "3y", "surface": property_.surface_m2,
        "charges_mode": "provision", "irl_quarter": default_irl_quarter(tenant.lease_start),
        "habitat": "collectif", "regime": "copropriété", "lot": property_.lot or "", "payment_method": "virement",
        "visit_hours": "17 h à 19 h", "tense_zone": bool(property_.rent_reference_cents or property_.rent_reference_max_cents),
        "teom": True, "annexes": [*DEFAULT_ANNEXES, *(("inventory",) if furnished else ())],
    })
    return options


def stored(tenant: Tenant) -> dict:
    try:
        value = json.loads(tenant.lease_options or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def load_options(property_: Property, tenant: Tenant) -> dict:
    """The defaults, overridden by what was last typed for this lease (draft and final agree)."""
    options = defaults(property_, tenant)
    for key, value in stored(tenant).items():
        if key in options and (value is None or type(value) is type(options[key]) or key == "surface"):
            options[key] = value
    return options


def remember(tenant: Tenant, options: dict) -> None:
    tenant.lease_options = json.dumps(options, ensure_ascii=False)


def _flag(form, key: str, default: bool) -> bool:
    value = form.get(key)
    return default if value is None else str(value) in ("1", "on", "true")


def parse_form(form, property_: Property, tenant: Tenant) -> dict:
    """The lease options: a field missing from the form keeps its saved or default value."""
    base = load_options(property_, tenant)
    furnished = str(form.get("furnished", "1" if base["furnished"] else "0")) == "1"
    duration = str(form.get("duration", base["duration"] if "furnished" not in form else ("1y" if furnished else "3y")))
    if duration not in DURATIONS:
        raise ValueError("Durée du bail invalide.")
    surface_raw = str(form.get("surface", "")).strip().replace(",", ".")
    try:
        surface = float(surface_raw) if surface_raw else base["surface"]
    except ValueError as exc:
        raise ValueError("Surface habitable invalide.") from exc
    if surface is not None and not 1 <= surface <= 2000:
        raise ValueError("Surface habitable invalide.")
    options = dict(base, furnished=furnished, duration=duration, surface=surface)
    for key, limit in TEXT_FIELDS.items():
        if key in form:
            options[key] = str(form.get(key, "")).strip()[:limit]
    for key in FLAGS:
        options[key] = _flag(form, key, base[key])
    if "charges_mode" in form:
        options["charges_mode"] = "forfait" if str(form.get("charges_mode")) == "forfait" else "provision"
    if "annexes_sent" in form or any(f"annex_{key}" in form for key, _ in ANNEXES):
        options["annexes"] = [key for key, _ in ANNEXES if form.get(f"annex_{key}")]
    return options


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


_UNITS = ["zéro", "un", "deux", "trois", "quatre", "cinq", "six", "sept", "huit", "neuf", "dix", "onze", "douze",
          "treize", "quatorze", "quinze", "seize", "dix-sept", "dix-huit", "dix-neuf"]
_TENS = {2: "vingt", 3: "trente", 4: "quarante", 5: "cinquante", 6: "soixante"}


def _below_100(n: int) -> str:
    if n < 20:
        return _UNITS[n]
    tens, unit = divmod(n, 10)
    if tens == 7:
        return "soixante et onze" if unit == 1 else "soixante-" + _UNITS[10 + unit]
    if tens == 9:
        return "quatre-vingt-" + _UNITS[10 + unit]
    if tens == 8:
        return "quatre-vingts" if unit == 0 else "quatre-vingt-" + _UNITS[unit]
    if unit == 0:
        return _TENS[tens]
    return _TENS[tens] + (" et un" if unit == 1 else "-" + _UNITS[unit])


def _below_1000(n: int, final: bool = True) -> str:
    """``final``: nothing follows (« deux cents ») or a noun does (« deux cents millions »);
    otherwise « mille » follows and « cent » / « quatre-vingt » stay invariable."""
    hundreds, rest = divmod(n, 100)
    text = _below_100(rest) if rest else ""
    if not final and text.endswith("quatre-vingts"):
        text = text[:-1]
    if not hundreds:
        return text
    head = "cent" if hundreds == 1 else _UNITS[hundreds] + " cent" + ("s" if final and not rest else "")
    return head + (" " + text if text else "")


def number_in_words(n: int) -> str:
    """A whole number in French words (traditional spelling): 1 280 → « mille deux cent quatre-vingts »."""
    if n == 0:
        return "zéro"
    millions, rest = divmod(n, 1_000_000)
    thousands, units = divmod(rest, 1000)
    parts = []
    if millions:
        parts.append(_below_1000(millions) + (" millions" if millions > 1 else " million"))
    if thousands:
        parts.append("mille" if thousands == 1 else _below_1000(thousands, final=False) + " mille")
    if units:
        parts.append(_below_1000(units))
    return " ".join(parts)


def euros_in_words(cents: int) -> str:
    """« quatre cent quarante euros et soixante-dix centimes »."""
    euros, rest = divmod(abs(cents), 100)
    if not euros and rest:
        return number_in_words(rest) + (" centimes" if rest > 1 else " centime")
    text = number_in_words(euros) + (" d’euros" if euros >= 1_000_000 and euros % 1_000_000 == 0
                                     else " euros" if euros > 1 else " euro")
    if rest:
        text += " et " + number_in_words(rest) + (" centimes" if rest > 1 else " centime")
    return text


def _amount(cents: int) -> str:
    return f"{euros_in_words(cents)} ({_euros(cents)})"


def first_period(tenant: Tenant) -> dict:
    """The first rent, in proportion to the days left in the month when the lease does not start
    on the 1st, and what the tenant pays at signing (that rent plus the deposit)."""
    start = tenant.lease_start
    days_in_month = calendar.monthrange(start.year, start.month)[1]
    days = days_in_month - start.day + 1

    def share(cents: int) -> int:
        return int((Decimal(cents) * days / days_in_month).quantize(Decimal(1), rounding=ROUND_HALF_UP))

    rent, charges = share(tenant.rent_cents), share(tenant.charges_cents or 0)
    return {
        "days": days, "days_in_month": days_in_month, "full": days == days_in_month,
        "end": date(start.year, start.month, days_in_month), "rent": rent, "charges": charges,
        "total": rent + charges, "deposit": tenant.deposit_cents or 0, "at_signing": rent + charges + (tenant.deposit_cents or 0),
    }


FURNITURE = (
    "literie comprenant couette ou couverture ; dispositif d’occultation de la lumière dans les chambres ; "
    "plaques de cuisson ; four ou four à micro-ondes ; réfrigérateur et congélateur ou compartiment à "
    "congélation d’une température inférieure ou égale à -6 °C ; vaisselle en nombre suffisant pour les repas ; "
    "ustensiles de cuisine ; table et sièges ; étagères de rangement ; luminaires ; matériel d’entretien ménager "
    "adapté aux caractéristiques du logement"
)
DRAFT_HEADER = "PROJET DE BAIL — document de travail à relire, ne pas signer"
FINAL_FOOTER = "Page {page} sur {pages} — Paraphes : bailleur ………   locataire(s) ………"


def lease_pdf(landlord: User, property_: Property, tenant: Tenant, options: dict, guarantors: list[str] = (),
              cotenants: list[str] = (), final: bool = True) -> bytes:
    """The housing lease. ``final=False`` prints the draft to send before signing: marked as a
    draft on every page, without signature blocks, with what the tenant prepares for the signing."""
    o = options
    get = lambda key, default="": o.get(key) or default  # noqa: E731
    furnished = o["furnished"]
    kind = "meublé" if furnished else "nu (non meublé)"
    rent, charges = tenant.rent_cents, tenant.charges_cents or 0
    numerals = iter(["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII", "XIII", "XIV"])
    h = lambda text: Line(f"{next(numerals)}. {text}", size=12, bold=True, space_before=14)  # noqa: E731
    sub = lambda text: Line(text, bold=True, space_before=8)  # noqa: E731
    people = [tenant.name, *cotenants]
    plural = len(people) > 1
    lines = [
        Line("Contrat de location", size=18, bold=True, align="center"),
        Line(f"Logement {kind} à usage de résidence principale", size=11, align="center"),
        Line("Loi n° 89-462 du 6 juillet 1989 modifiée — décret n° 2015-587 du 29 mai 2015", size=9, align="center"),
    ]
    if not final:
        lines.append(Line("Projet transmis pour relecture avant la signature : merci de signaler toute erreur ou question.",
                          size=10, align="center", space_before=6))

    # I. Parties
    lines += [h("Désignation des parties"), sub("Le bailleur"),
              Line(", ".join([display_name(landlord, property_), *landlord_lines(landlord, property_)])
                   + (f" — {landlord.email}" if landlord.email else "")),
              sub("Locataires : " + ", ".join(people) if plural else "Le locataire")]
    details = [tenant.name]
    if get("tenant_birth"):
        details.append(f"né(e) le {get('tenant_birth')}")
    for key, label in (("nationality", "nationalité"), ("occupation", "profession"), ("marital", "situation de famille")):
        if get(key):
            details.append(f"{label} : {get(key)}")
    if get("tenant_current_address"):
        details.append(f"demeurant actuellement {get('tenant_current_address')}")
    for value, label in ((tenant.phone, "téléphone"), (tenant.email, "e-mail")):
        if value:
            details.append(f"{label} : {value}")
    lines.append(Line(", ".join(details) + "."))
    for name in cotenants:
        lines.append(Line(f"{name}, colocataire."))
    if guarantors:
        lines.append(Line("Garanties : " + ", ".join(guarantors) + " (acte de cautionnement ou visa annexé)."))

    # II. Object
    lines += [h("Objet du contrat"), sub("A. Consistance du logement"),
              Line(f"Adresse : {property_.address}" + (f", étage {property_.floor}" if property_.floor else "") + "."
                   + (f" Identifiant fiscal du logement : {get('fiscal_id')}." if get("fiscal_id") else ""))]
    building = [f"Habitat {get('habitat', 'collectif')}", f"régime juridique de l’immeuble : {get('regime', 'copropriété')}"]
    if get("lot"):
        building.append(f"lot n° {get('lot')}" + (f" ({get('tantiemes')} tantièmes)" if get("tantiemes") else ""))
    if get("period"):
        building.append(f"période de construction : {get('period')}")
    lines.append(Line(", ".join(building) + "."))
    lines.append(Line(f"Surface habitable : {_surface(o['surface'])}"
                      + (f" — nombre de pièces principales : {o['rooms']}" if get("rooms") else "") + "."))
    if get("description"):
        lines.append(Line(f"Description, éléments d’équipement : {o['description']}"))
    if get("heating") or get("hot_water"):
        lines.append(Line("; ".join(part for part in (
            f"Chauffage : {get('heating')}" if get("heating") else "",
            f"eau chaude sanitaire : {get('hot_water')}" if get("hot_water") else "") if part) + "."))
    lines.append(Line("Le logement répond aux critères de décence (décret n° 2002-120 du 30 janvier 2002), dont le "
                      "niveau de performance énergétique minimal fixé par la loi."))
    lines += [sub("B. Destination des locaux"),
              Line("Usage exclusif d’habitation et de résidence principale du locataire. Aucune activité "
                   "professionnelle, commerciale ou artisanale ne peut y être exercée.")]
    if get("private_annexes") or get("common_equipment") or get("internet"):
        lines.append(sub("C. Locaux, équipements et technologies de l’information"))
        for key, label in (("private_annexes", "Locaux et équipements à usage privatif"),
                           ("common_equipment", "Parties et équipements communs"),
                           ("internet", "Accès aux technologies de l’information")):
            if get(key):
                lines.append(Line(f"{label} : {get(key)}."))
    if furnished:
        lines += [sub("Mobilier"),
                  Line("Le logement est loué meublé, avec au moins les éléments fixés par le décret n° 2015-981 du "
                       f"31 juillet 2015 : {FURNITURE}. L’inventaire détaillé est annexé au présent contrat.")]

    # III. Dates and duration
    lines += [h("Date de prise d’effet et durée du contrat"),
              Line(f"Prise d’effet : {_fr(tenant.lease_start)}. Durée : {DURATIONS[o['duration']]}"
                   + ("." if o["duration"] == "9m" else ", reconduite tacitement pour la même durée à défaut de congé.")),
              Line("Congé du locataire : à tout moment, avec un préavis de "
                   + ("un mois" if furnished or o["tense_zone"] else "trois mois (un mois dans les cas prévus par la loi)")
                   + ", par lettre recommandée avec accusé de réception, acte de commissaire de justice ou remise en "
                     "main propre contre récépissé."),
              Line("Congé du bailleur : pour la fin du bail, avec un préavis de "
                   + ("trois mois" if furnished else "six mois")
                   + ", motivé par la reprise du logement, sa vente ou un motif légitime et sérieux.")]

    # IV. Money
    lines += [h("Conditions financières"), sub("A. Loyer"),
              Line(f"Loyer mensuel hors charges : {_amount(rent)}.")]
    if o["tense_zone"]:
        lines.append(Line("Le logement est situé dans une zone d’urbanisation de plus de 50 000 habitants où le loyer "
                          "à la relocation est soumis au décret fixant annuellement le montant maximum d’évolution "
                          "des loyers."))
        if get("previous_rent"):
            lines.append(Line(f"Loyer du dernier locataire : {get('previous_rent')}"
                              + (f", versé jusqu’au {get('previous_rent_date')}" if get("previous_rent_date") else "")
                              + (f", dernière révision le {get('last_revision')}" if get("last_revision") else "") + "."))
    elif get("previous_rent"):
        lines.append(Line(f"Loyer du précédent locataire (départ depuis moins de 18 mois) : {get('previous_rent')}."))
    if property_.rent_reference_cents or property_.rent_reference_max_cents:
        parts = []
        if property_.rent_reference_cents:
            parts.append(f"loyer de référence : {_euros(property_.rent_reference_cents)} par m²")
        if property_.rent_reference_max_cents:
            parts.append(f"loyer de référence majoré : {_euros(property_.rent_reference_max_cents)} par m²")
        lines.append(Line("Logement situé en zone d’encadrement des loyers — " + ", ".join(parts) + " de surface habitable."))
    revision_day = (f"le {_day_month(tenant.revision_date)}" if tenant.revision_date else
                    f"le {_day_month(tenant.lease_start)}" if tenant.lease_start else "à la date anniversaire du contrat")
    lines += [sub("B. Révision du loyer"),
              Line(f"Le loyer est révisé chaque année {revision_day}, sans autre formalité qu’un courrier du "
                   "bailleur, en fonction de la variation de l’indice de référence des loyers (IRL) publié par "
                   f"l’INSEE. Indice de référence : IRL du {get('irl_quarter', default_irl_quarter(tenant.lease_start))}"
                   + (f", valeur {get('irl_value')}" if get("irl_value") else "")
                   + ". Chaque révision retient l’IRL du même trimestre publié en dernier lieu."),
              sub("C. Charges récupérables")]
    if o["charges_mode"] == "forfait":
        lines.append(Line(f"Forfait de charges mensuel : {_amount(charges)}, non régularisable, révisé chaque année "
                          "dans les mêmes conditions que le loyer."))
    else:
        lines.append(Line(f"Provision mensuelle pour charges : {_amount(charges)}, versée avec le loyer. Elle fait "
                          "l’objet d’une régularisation annuelle sur justificatifs : le complément éventuel est à la "
                          "charge du locataire, le trop-perçu lui est remboursé. La provision peut être ajustée lors "
                          "de chaque régularisation."))
    if get("charges_detail"):
        lines.append(Line(f"Elle couvre : {get('charges_detail')}."))
    if o["teom"]:
        lines.append(Line("La taxe d’enlèvement des ordures ménagères (TEOM), charge récupérable figurant sur l’avis de "
                          "taxe foncière, n’est pas comprise dans les charges ci-dessus : elle est demandée chaque année "
                          "au locataire, à partir du mois d’octobre, au prorata de sa durée d’occupation, sur "
                          "présentation de l’avis d’imposition."))
    due = tenant.rent_due_day or 1
    lines += [sub("D. Modalités de paiement"),
              Line(f"Total mensuel : {_amount(rent + charges)}, payable d’avance, au plus tard le "
                   f"{'1er' if due == 1 else due} de chaque mois, par {get('payment_method', 'virement')}. Une "
                   "quittance est envoyée gratuitement par e-mail au locataire qui en fait la demande.")]
    first = first_period(tenant) if tenant.lease_start else None
    if first:
        lines.append(sub("E. Premier versement"))
        if not first["full"]:
            lines.append(Line(f"Le bail prenant effet le {_fr(tenant.lease_start)}, le premier terme est calculé au "
                              f"prorata ({first['days']} jours sur {first['days_in_month']}), jusqu’au {_fr(first['end'])} :"))
        lines += [Line(f"Loyer : {_euros(first['rent'])} — charges : {_euros(first['charges'])} — total : "
                       f"{_euros(first['total'])}."),
                  Line(f"À verser à la signature, avec le dépôt de garantie de {_euros(first['deposit'])} : "
                       f"{_euros(first['at_signing'])}.", bold=True)]
    if get("energy_estimate"):
        lines += [sub("F. Dépenses d’énergie"),
                  Line(f"Montant estimé des dépenses annuelles d’énergie pour un usage standard : {get('energy_estimate')}"
                       + (f" (prix de référence {get('energy_year')})" if get("energy_year") else "") + ".")]

    # V. Deposit
    lines += [h("Dépôt de garantie"),
              Line(f"Montant : {_amount(tenant.deposit_cents or 0)} (au plus {'deux mois' if furnished else 'un mois'} "
                   "de loyer hors charges). Il ne porte pas intérêt. Il est restitué dans le délai d’un mois après la "
                   "remise des clés si l’état des lieux de sortie est conforme à celui d’entrée, de deux mois dans le "
                   "cas contraire, déduction faite des sommes dues et justifiées.")]

    # VI. Solidarity and termination
    lines += [h("Clause de solidarité et clause résolutoire"),
              Line("Les locataires et, le cas échéant, leurs garants sont tenus solidairement et indivisiblement de "
                   "l’exécution du bail." if plural else
                   "Le locataire et, le cas échéant, ses garants sont tenus solidairement de l’exécution du bail."),
              Line("Le bail sera résilié de plein droit : six semaines après un commandement de payer demeuré "
                   "infructueux, à défaut de paiement du loyer, des charges ou du dépôt de garantie ; un mois après "
                   "un commandement demeuré infructueux, à défaut d’assurance des risques locatifs ; en cas de "
                   "troubles de voisinage constatés par une décision de justice passée en force de chose jugée.")]

    # VII. Obligations
    lines += [h("Obligations des parties et conditions d’occupation"),
              Line("Le locataire paie le loyer et les charges aux termes convenus ; use paisiblement du logement "
                   "suivant sa destination ; répond des dégradations survenues pendant la location ; prend à sa charge "
                   "l’entretien courant et les réparations locatives (décret n° 87-712 du 26 août 1987) ; fait "
                   "entretenir chaque année les équipements qui l’exigent (chaudière, ramonage) ; signale sans délai "
                   "tout sinistre ou dégradation ; ne transforme pas les lieux sans accord écrit ; ne sous-loue pas, "
                   "même partiellement, et ne cède pas le bail sans accord écrit du bailleur."),
              Line("Il s’assure contre les risques locatifs (assurance habitation) et en remet l’attestation à la "
                   "remise des clés, puis chaque année à la demande du bailleur."),
              Line(f"Pendant le préavis ou en cas de vente, il laisse visiter le logement deux heures par jour ouvrable, "
                   f"de {get('visit_hours', '17 h à 19 h')}, sauf autre accord."),
              Line("Il respecte le règlement de copropriété ou de l’immeuble, la tranquillité du voisinage et ne "
                   "détient que des animaux domestiques ne causant ni dégât ni trouble. Il informe le bailleur de son "
                   "mariage ou de son PACS pour que le bail soit opposable au conjoint ou partenaire."),
              Line("Le bailleur délivre un logement décent en bon état d’usage et de réparation, en assure la "
                   "jouissance paisible et effectue les réparations autres que locatives.")]

    # VIII. Notices by e-mail
    lines += [h("Notifications"),
              Line("Les parties acceptent que les échanges courants (avis d’échéance, quittances, régularisation des "
                   "charges, révision du loyer) se fassent par e-mail aux adresses indiquées. Les congés et mises en "
                   "demeure restent adressés par lettre recommandée, acte de commissaire de justice ou remise en main "
                   "propre contre récépissé.")]
    if get("clauses"):
        lines += [h("Clauses particulières"), Line(o["clauses"])]
    lines += [h("Informations du locataire"),
              Line("L’état des risques annexé indique, le cas échéant, les sinistres ayant donné lieu à indemnisation "
                   "au titre des catastrophes naturelles ou technologiques. Les diagnostics annexés sont communiqués à "
                   "titre d’information.")]
    if o["annexes"]:
        labels = dict(ANNEXES)
        lines += [h("Annexes"), *[Line(f"• {labels[key]}") for key in o["annexes"] if key in labels]]

    if final:
        lines += [
            Line(f"Fait en {len(people) + 1} exemplaires originaux, {get('signed_at').rstrip('.') or 'à …, le …'}.",
                 space_before=18),
            Line("Chaque partie fait précéder sa signature de la mention manuscrite « Lu et approuvé ».", size=9),
            Line("Le bailleur", bold=True, space_before=12),
            Line(display_name(landlord, property_)),
            *signature_svc.pdf_lines(landlord),
            Line(" ", space_before=24),
        ]
        for name in people:
            lines += [Line("Le locataire", bold=True, space_before=14), Line(name), Line(" ", space_before=44)]
        return render(lines, title=f"Bail {property_.name} — {tenant.name}", footer=FINAL_FOOTER)

    lines += [Line("À prévoir pour la signature", size=13, bold=True, space_before=18)]
    if first:
        lines.append(Line(f"• Virement à faire au moment de la signature : {_euros(first['at_signing'])} (dépôt de "
                          f"garantie {_euros(first['deposit'])} + premier loyer charges comprises {_euros(first['total'])})."))
    lines += [
        Line("• Attestation d’assurance habitation à remettre au plus tard à la remise des clés."),
        Line(f"• Contrat d’électricité (et de gaz le cas échéant) à souscrire à votre nom à compter du "
             f"{_fr(tenant.lease_start)}, avec le relevé des compteurs de l’état des lieux d’entrée."),
        Line("• Pièce d’identité de chaque signataire et, le cas échéant, acte de cautionnement signé ou visa Visale."),
        Line("Le bail définitif, identique à ce projet sauf corrections convenues, sera signé en autant "
             "d’exemplaires que de parties.", space_before=8),
    ]
    return render(lines, title=f"Projet de bail {property_.name} — {tenant.name}", header=DRAFT_HEADER)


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
