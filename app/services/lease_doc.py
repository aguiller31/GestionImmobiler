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
from app.services import template_vars
from app.services.simple_pdf import Line, mark, render
from app.services.formatting import s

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
    ("rental_permit", "Autorisation préalable de mise en location ou récépissé de déclaration (si la commune l’exige)"),
    ("neighbour_rents", "Références aux loyers habituellement constatés dans le voisinage"),
    ("repairs", "Liste des réparations locatives (décret n° 87-712 du 26 août 1987)"),
    ("charges_list", "Liste des charges récupérables (décret n° 87-713 du 26 août 1987)"),
]

DURATIONS = {"3y": "3 ans", "1y": "1 an", "9m": "9 mois (bail étudiant, non reconduit)", "6y": "6 ans (bailleur personne morale)",
             "mob": "Bail mobilité (1 à 10 mois, meublé, non reconduit)"}
# The reasons that allow a bail mobilité (titre Ier ter of the loi de 1989, service-public.gouv.fr F34759).
MOBILITY_REASONS = ("formation professionnelle", "études supérieures", "contrat d’apprentissage", "stage",
                    "engagement volontaire dans le cadre d’un service civique", "mutation professionnelle",
                    "mission temporaire dans le cadre de son activité professionnelle")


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
    "fiscal_id": 40, "habitat": 20, "regime": 20, "lot": 40, "tantiemes": 40, "tantiemes_total": 12, "period": 60,
    "heating": 120, "hot_water": 120, "private_annexes": 300, "common_equipment": 300, "internet": 120,
    "charges_detail": 1000, "payment_method": 120, "energy_estimate": 80, "energy_year": 10, "visit_hours": 40,
    "furniture_list": 2000, "teom_amount": 80, "teom_date": 40, "dpe_class": 2, "max_occupants": 3, "works": 1000,
    "mobility_months": 2, "mobility_reason": 120, "rent_complement": 500, "works_increase": 500,
    "works_decrease": 500, "savings_contribution": 500,
}
# Suggestions to tick next to a free field: name → (several can be ticked, values). What is ticked
# is printed before what is typed (services: ``field``).
SUGGESTIONS = {
    "nationality": (False, ("française", "belge", "suisse", "italienne", "espagnole", "portugaise", "allemande",
                            "marocaine", "algérienne", "tunisienne")),
    "occupation": (False, ("étudiant(e)", "apprenti(e)", "salarié(e)", "fonctionnaire", "travailleur indépendant",
                           "intérimaire", "retraité(e)", "demandeur d’emploi")),
    "rooms": (False, ("1", "2", "3", "4", "5", "6")),
    "max_occupants": (False, ("1", "2", "3", "4", "5", "6")),
    "energy_year": (False, ("2021", "2023", "2024", "2025", "2026")),
    "marital": (False, ("célibataire", "marié(e)", "pacsé(e)", "en concubinage", "divorcé(e)", "veuf(ve)")),
    "period": (False, ("avant 1949", "de 1949 à 1974", "de 1975 à 1989", "de 1989 à 2005", "depuis 2005")),
    "tantiemes_total": (False, ("1 000", "10 000", "100 000")),
    "dpe_class": (False, ("A", "B", "C", "D", "E", "F", "G")),
    "teom_date": (False, ("1er octobre", "15 octobre", "1er novembre", "1er décembre", "1er janvier")),
    "heating": (True, ("individuel", "collectif", "électrique", "gaz", "fioul", "bois ou granulés", "pompe à chaleur",
                       "réseau de chaleur", "plancher chauffant")),
    "hot_water": (True, ("individuelle", "collective", "ballon électrique", "chaudière gaz", "chauffe-eau thermodynamique",
                         "solaire")),
    "private_annexes": (True, ("cave", "parking", "garage", "box", "jardin privatif", "terrasse", "balcon", "loggia",
                               "grenier", "cour", "local vélos privatif",
                               "place de stationnement extérieure", "abri de jardin", "véranda", "combles")),
    "common_equipment": (True, ("ascenseur", "interphone", "digicode", "local vélos", "local poubelles", "espaces verts",
                                "aire de jeux", "laverie", "gardiennage", "antenne TV collective", "boîte aux lettres",
                                "parking collectif", "portail automatique", "vidéosurveillance", "piscine collective",
                                "local à skis", "chaufferie collective")),
    "internet": (True, ("fibre optique", "ADSL ou VDSL", "câble", "prise TV", "raccordement antenne collective",
                        "antenne parabolique collective", "box internet fournie (meublé)")),
    "description": (True, ("cuisine équipée", "cuisine aménagée", "salle d’eau avec douche", "salle de bains avec baignoire",
                           "WC séparés", "double vitrage", "volets roulants", "volets roulants électriques", "placards",
                           "dressing", "parquet", "carrelage", "moquette", "climatisation", "climatisation réversible",
                           "cheminée", "poêle à bois ou à granulés", "VMC", "détecteur de fumée", "interphone ou visiophone",
                           "porte blindée", "alarme", "cellier", "buanderie", "mezzanine", "ascenseur privatif",
                           "borne de recharge", "panneaux solaires", "accès PMR", "logement traversant")),
    "furniture_list": (True, ("lit", "canapé ou canapé-lit", "armoire ou penderie", "commode", "bureau", "chaises",
                              "table basse", "lave-linge", "sèche-linge", "lave-vaisselle", "télévision", "aspirateur",
                              "fer à repasser", "table à repasser", "bouilloire", "cafetière", "grille-pain", "linge de lit",
                              "linge de toilette", "matelas", "oreillers", "couette", "rideaux ou stores", "miroir",
                              "étendoir à linge", "poubelle", "four", "micro-ondes", "hotte", "congélateur",
                              "robot de cuisine", "mobilier de jardin")),
    "charges_detail": (True, ("eau froide", "eau chaude", "chauffage collectif", "ascenseur", "électricité des parties communes",
                              "entretien des parties communes", "espaces verts", "gardiennage", "taxe de balayage",
                              "contrat d’entretien de la chaudière", "vidange de la fosse septique",
                              "entretien de l’ascenseur", "électricité de l’ascenseur", "produits d’entretien des parties "
                              "communes", "désinsectisation et dératisation des parties communes",
                              "entretien des extincteurs", "entretien de la VMC collective", "relevé des compteurs",
                              "entretien de l’interphone et du digicode", "taxe d’assainissement")),
    "payment_method": (False, ("virement", "virement permanent", "prélèvement", "chèque")),
    "visit_hours": (False, ("17 h et 19 h", "18 h et 20 h", "12 h et 14 h", "10 h et 12 h", "14 h et 16 h")),
    "works": (True, ("peintures refaites", "sols refaits", "cuisine rénovée", "salle de bains rénovée",
                     "fenêtres remplacées (double vitrage)", "installation électrique mise aux normes",
                     "chauffe-eau remplacé", "chaudière remplacée", "isolation des combles", "isolation des murs",
                     "ventilation (VMC) installée", "détecteur de fumée installé", "volets remplacés", "porte d’entrée remplacée",
                     "toiture refaite", "plomberie refaite", "radiateurs remplacés", "pompe à chaleur installée",
                     "mise en conformité de la décence")),
    "clauses": (True, (
        "Les vélos et poussettes sont rangés dans le local prévu à cet effet.",
        "Les encombrants sont déposés en déchetterie et non dans les parties communes.",
        "Le locataire sort et rentre les conteneurs de déchets les jours de collecte.",
        "Le locataire relève les compteurs avec le bailleur à l’entrée et à la sortie.",
        "Le locataire prévient le bailleur de toute absence de plus d’un mois, pour la surveillance du logement.",
        "Le locataire purge les radiateurs et entretient les joints des sanitaires.",
        "Le locataire détartre les robinets, pommeaux de douche et le ballon d’eau chaude accessible.",
        "Le locataire aère quotidiennement le logement pour prévenir l’humidité et la condensation.",
        "Le locataire laisse accessibles les compteurs et vannes d’arrêt.",
        "Le locataire remplace les ampoules, fusibles, interrupteurs et prises détériorés.",
        "Le locataire graisse les gonds et charnières et remplace les sangles et cordons des volets et stores.",
        "Le locataire signale au bailleur toute présence de nuisibles (insectes, rongeurs).",
        "Le locataire remet à son départ toutes les clés, badges et télécommandes, y compris les doubles qu’il a fait faire.",
        "Le linge n’est pas étendu aux fenêtres ni aux balcons côté rue si le règlement de copropriété l’interdit.",
        "Les barbecues au charbon sont interdits sur le balcon si le règlement de copropriété l’interdit.",
        "Le locataire coupe l’eau et le chauffage avec prudence (hors gel) lors d’une absence prolongée.",
        "Le stationnement se fait uniquement sur l’emplacement attribué.",
    )),
}
# How the household waste tax (TEOM, a recoverable charge: décret n° 87-713) is claimed; no date is
# set by law, the landlord chooses.
TEOM_MODES = {
    "date": "Chaque année à une date fixe, avec le justificatif",
    "notice": "Dès réception de l’avis de taxe foncière",
    "regularisation": "Avec la régularisation annuelle des charges",
    "provisions": "Comprise dans les provisions mensuelles, régularisée chaque année",
}
# Optional clauses, taken from the example leases: name → (label on the form, checked by default).
CLAUSE_FLAGS = {
    "inventory_annex": ("Mobilier détaillé dans l’inventaire annexé, qui fait partie intégrante du bail : le bail "
                        "cite seulement les meubles indiqués ci-dessus (ou aucun)", False),
    "no_drilling": ("Ne pas percer le carrelage ni la faïence, laisser dégagées les bouches de ventilation (VMC)", True),
    "boiler": ("Entretien annuel de la chaudière par un professionnel, attestation remise chaque année", False),
    "chimney": ("Ramonage des conduits de fumée (cheminée, poêle), attestation remise", False),
    "heat_pump": ("Entretien périodique de la pompe à chaleur ou de la climatisation par un professionnel", False),
    "garden": ("Entretien du jardin par le locataire (tonte, taille des haies, désherbage)", False),
    "gutters": ("Dégorgement des gouttières et descentes d’eaux pluviales accessibles", False),
    "pool": ("Entretien courant de la piscine (nettoyage, produits) par le locataire", False),
    "snow": ("Maison : déneigement et propreté du trottoir devant le logement", False),
    "septic": ("Assainissement individuel : vidange de la fosse récupérable sur le locataire", False),
    "sublet_allowed": ("Sous-location autorisée (accord écrit du bailleur, loyer au m² plafonné)", False),
    "domiciliation": ("Domiciliation de l’entreprise du locataire au logement", False),
    "roommate_insurance": ("Colocation : le bailleur peut souscrire l’assurance pour le compte des colocataires (coût récupéré)", False),
    "electronic_registered": ("Accord des parties pour la lettre recommandée électronique", False),
    "mixed_use": ("Usage mixte : habitation principale et exercice d’une activité professionnelle (hors commerce)", False),
}
FLAGS = ("tense_zone", "teom", "first_letting", *CLAUSE_FLAGS)
# The kinds of home: « equipped » is an unfurnished lease with some furniture (not all the
# items of décret 2015-981): the loi de 1989 for unfurnished homes applies (title I), not 25-4.
KINDS = {"0": "Nu (non meublé)", "1": "Meublé (mobilier du décret 2015-981)", "2": "Nu avec quelques meubles (non meublé au sens de la loi)"}
DEFAULT_ANNEXES = ("dpe", "erp", "notice", "inspection", "surface", "repairs", "charges_list")


# The fields that describe the home rather than one lease: kept on the property (« Descriptif pour
# le bail »), they fill every lease of the property, and editing them in a lease updates the property.
PROPERTY_FIELDS = ("rooms", "habitat", "regime", "tantiemes", "tantiemes_total", "period", "fiscal_id", "heating",
                   "hot_water", "private_annexes", "common_equipment", "internet", "dpe_class", "max_occupants",
                   "description", "furniture_list")


def property_details(property_: Property) -> dict:
    """The property's description for its leases: {field: text, "picks": {field: [ticked]}}."""
    try:
        value = json.loads(property_.lease_details or "{}")
    except ValueError:
        return {"picks": {}}
    if not isinstance(value, dict):
        return {"picks": {}}
    details = {key: value[key] for key in PROPERTY_FIELDS if isinstance(value.get(key), str)}
    picks = value.get("picks") if isinstance(value.get("picks"), dict) else {}
    details["picks"] = {key: list(items) for key, items in picks.items() if key in PROPERTY_FIELDS and isinstance(items, list)}
    return details


def _with_property_details(options: dict, property_: Property) -> dict:
    details = property_details(property_)
    if len(details) == 1 and not details["picks"]:
        return options  # nothing typed on the property yet: keep the lease's own values
    for key in PROPERTY_FIELDS:
        if key in details:
            options[key] = details[key]
    picks = {key: value for key, value in (options.get("picks") or {}).items() if key not in PROPERTY_FIELDS}
    options["picks"] = {**picks, **details["picks"]}
    return options


def save_property_details(property_: Property, options: dict) -> None:
    """Keep the home's part of the lease options on the property (lot included)."""
    details = {key: str(options.get(key) or "") for key in PROPERTY_FIELDS}
    details["picks"] = {key: value for key, value in (options.get("picks") or {}).items() if key in PROPERTY_FIELDS}
    property_.lease_details = json.dumps(details, ensure_ascii=False)
    if options.get("lot") is not None and str(options["lot"]).strip() != (property_.lot or ""):
        property_.lot = str(options["lot"]).strip()[:100] or None


def _allowed(prefs: dict | None, picks: dict | None = None) -> dict:
    """The suggestions to accept: this user's (services/user_templates.py), plus what is ticked."""
    suggestions = (prefs or {}).get("suggestions") or SUGGESTIONS
    picks = picks or {}
    return {key: (multi, (*values, *(value for value in picks.get(key, ()) if value not in values)))
            for key, (multi, values) in suggestions.items()}


def parse_property_details(form, property_: Property, prefs: dict | None = None) -> dict:
    """The « Descriptif pour le bail » form of the property: same fields and checks as in the lease."""
    options = {key: "" for key in PROPERTY_FIELDS}
    options.update(property_details(property_))
    options["lot"] = property_.lot or ""
    for key in (*PROPERTY_FIELDS, "lot"):
        if key in form:
            options[key] = str(form.get(key, "")).strip()[:TEXT_FIELDS[key]]
    if options.get("habitat") not in ("collectif", "individuel", ""):
        raise ValueError("Type d’habitat invalide.")
    if options.get("regime") not in ("copropriété", "monopropriété", ""):
        raise ValueError("Régime juridique invalide.")
    picks = {}
    allowed = _allowed(prefs, options.get("picks"))
    for key in PROPERTY_FIELDS:
        if key not in allowed:
            continue
        multi, values = allowed[key]
        chosen = [value for value in values if value in form.getlist(f"{key}__pick")]
        if chosen:
            picks[key] = chosen if multi else chosen[:1]
    options["picks"] = picks
    _check_shares(options)
    return options


def _check_shares(options: dict) -> None:
    for key in ("tantiemes", "tantiemes_total"):
        value = str(options.get(key) or "").replace(" ", "").replace("\u202f", "")
        if key == "tantiemes_total" and not value and options["picks"].get(key):
            value = options["picks"][key][0].replace(" ", "")
        if value and not value.isdigit():
            raise ValueError("Tantièmes : un nombre entier, sans lettres.")
        options[key] = value
    if options["picks"].get("tantiemes_total"):
        options["picks"] = {k: v for k, v in options["picks"].items() if k != "tantiemes_total"}
    if options["tantiemes"] and options["tantiemes_total"] and int(options["tantiemes"]) > int(options["tantiemes_total"]):
        raise ValueError("Tantièmes : la quote-part dépasse le total.")


def defaults(property_: Property, tenant: Tenant, prefs: dict | None = None) -> dict:
    """The form values before anything is typed: from the property and the lease, the optional
    clauses ticked as the user chose (``prefs``, services/user_templates.lease_prefs)."""
    flag_defaults = (prefs or {}).get("flag_defaults") or {}
    furnished = bool(property_.is_furnished)
    options = {key: "" for key in TEXT_FIELDS}
    options.update({
        "furnished": furnished, "duration": "1y" if furnished else "3y", "surface": property_.surface_m2,
        "charges_mode": "provision", "irl_quarter": default_irl_quarter(tenant.lease_start),
        "habitat": "collectif", "regime": "copropriété", "lot": property_.lot or "", "works": "Néant", "equipped": False, "first_letting": False, "tense_zone": bool(property_.rent_reference_cents or property_.rent_reference_max_cents),
        "teom": True, **{key: flag_defaults.get(key, default) for key, (_, default) in CLAUSE_FLAGS.items()}, "teom_mode": "date",
        "picks": {"payment_method": ["virement"], "visit_hours": ["17 h et 19 h"], "teom_date": ["1er novembre"]}, "annexes": [*DEFAULT_ANNEXES, *(("inventory",) if furnished else ())],
        # Guarantor (normalized name) → parts of their forms left blank (services/surety_docs.py).
        "surety_blank": {},
        # The user's own optional clauses ticked (services/user_templates.own_clauses): key →
        # {label, text}, the text kept as it was when ticked.
        "own_clauses": {item["key"]: {"label": item["label"], "text": item["text"]}
                        for item in (prefs or {}).get("own_clauses") or [] if item.get("on")},
        # « Dossier du bail »: annex → document id, "generated" or "" where it differs from the
        # file found by itself (services/lease_bundle.py).
        "bundle": {},
        # « Liste des charges récupérables » printed by the app: sections left out, notes, own
        # précision (services/charges_list.py).
        "charges_list": {},
    })
    return _with_property_details(options, property_)


def stored(tenant: Tenant) -> dict:
    try:
        value = json.loads(tenant.lease_options or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def load_options(property_: Property, tenant: Tenant, prefs: dict | None = None) -> dict:
    """The defaults, overridden by what was last typed for this lease (draft and final agree)."""
    options = defaults(property_, tenant, prefs)
    saved = stored(tenant)
    if saved and "own_clauses" not in saved:  # a lease filled before: own clauses not ticked by themselves
        options["own_clauses"] = {}
    for key, value in saved.items():
        if key in options and (value is None or type(value) is type(options[key]) or key == "surface"):
            options[key] = value
    # The home's description comes from the property, whatever an older lease kept.
    return _with_property_details(options, property_)


def remember(tenant: Tenant, options: dict) -> None:
    tenant.lease_options = json.dumps(options, ensure_ascii=False)


def teom_day(options: dict) -> tuple[int, int]:
    """(day, month) of the yearly TEOM claim in « date » mode; 1st November when unreadable."""
    import re

    from app.services.bookings import MONTHS as NAMES

    match = re.match(r"\s*(\d{1,2})(?:er)?\s+(\w+)", field(options, "teom_date") or "")
    if match and match.group(2).lower() in NAMES and 1 <= int(match.group(1)) <= 28:
        return int(match.group(1)), NAMES.index(match.group(2).lower()) + 1
    return 1, 11


def teom_phrase(options: dict) -> str:
    """When the tenant is asked for the TEOM, for the e-mails and the signing steps."""
    mode = options.get("teom_mode", "date")
    if mode == "notice":
        return "dès réception de l’avis de taxe foncière, avec son justificatif"
    if mode in ("regularisation", "provisions"):
        return "avec la régularisation annuelle des charges, sur justificatif"
    return f"chaque année au {field(options, 'teom_date') or '1er novembre'}, avec son justificatif"


def field(options: dict, key: str) -> str:
    """A free field with the suggestions ticked for it, ticked first. « Néant » typed is dropped
    when something is ticked."""
    picks = list((options.get("picks") or {}).get(key, ()))
    typed = str(options.get(key) or "").strip()
    if key in SUGGESTIONS and not SUGGESTIONS[key][0]:
        return typed or (picks[0] if picks else "")  # one choice: what is typed replaces the ticked one
    if typed in picks:
        typed = ""
    if picks and typed.lower().rstrip(".") == "néant":
        typed = ""
    if key == "clauses":
        return " ".join([*picks, typed]).strip()
    return ", ".join(part.rstrip(".") for part in [*picks, typed] if part)


_FRACTIONS = {1000: "millièmes", 10000: "dix-millièmes", 100000: "cent-millièmes"}


def share_text(part: str, total: str) -> str:
    """Tantièmes in figures and in words: « 120/10 000es (cent vingt dix-millièmes) »."""
    if not part:
        return ""
    if not part.isdigit():
        return f"{part} tantièmes"
    figures = f"{int(part):,}".replace(",", " ")
    if not total or not total.isdigit():
        return f"{figures} tantièmes ({number_in_words(int(part))})"
    whole = f"{int(total):,}".replace(",", " ")
    words = _FRACTIONS.get(int(total))
    in_words = f"{number_in_words(int(part))} {words}" if words else \
        f"{number_in_words(int(part))} sur {number_in_words(int(total))}"
    return f"{figures}/{whole}es ({in_words})"


def _flag(form, key: str, default: bool) -> bool:
    value = form.get(key)
    return default if value is None else str(value) in ("1", "on", "true")


def parse_form(form, property_: Property, tenant: Tenant, prefs: dict | None = None) -> dict:
    """The lease options: a field missing from the form keeps its saved or default value. The
    suggestions accepted are the user's (``prefs``) and those already ticked."""
    base = load_options(property_, tenant, prefs)
    kind = str(form.get("furnished", "1" if base["furnished"] else "2" if base["equipped"] else "0"))
    if kind not in KINDS:
        raise ValueError("Type de logement invalide.")
    furnished, equipped = kind == "1", kind == "2"
    duration = str(form.get("duration", base["duration"] if "furnished" not in form else ("1y" if furnished else "3y")))
    if duration not in DURATIONS:
        raise ValueError("Durée du bail invalide.")
    if duration == "mob" and not furnished:
        raise ValueError("Le bail mobilité ne concerne que les logements meublés.")
    if duration == "mob" and tenant.deposit_cents:
        raise ValueError("Bail mobilité : aucun dépôt de garantie ne peut être exigé, mettez le dépôt à 0.")
    surface_raw = str(form.get("surface", "")).strip().replace(",", ".")
    try:
        surface = float(surface_raw) if surface_raw else base["surface"]
    except ValueError as exc:
        raise ValueError("Surface habitable invalide.") from exc
    if surface is not None and not 1 <= surface <= 2000:
        raise ValueError("Surface habitable invalide.")
    options = dict(base, furnished=furnished, equipped=equipped, duration=duration, surface=surface)
    for key, limit in TEXT_FIELDS.items():
        if key in form:
            options[key] = str(form.get(key, "")).strip()[:limit]
    for key in FLAGS:
        options[key] = _flag(form, key, base[key])
    if "own_clauses_sent" in form:
        before = base.get("own_clauses") or {}
        offered = {item["key"]: item for item in (prefs or {}).get("own_clauses") or []}
        options["own_clauses"] = {
            key: before[key] if key in before else {"label": offered[key]["label"], "text": offered[key]["text"]}
            for key in [*offered, *(key for key in before if key not in offered)]
            if form.get(f"own__{key}") and (key in before or key in offered)}
    if "picks_sent" in form:
        picks = {}
        for key, (multi, values) in _allowed(prefs, base.get("picks")).items():
            chosen = [value for value in values if value in form.getlist(f"{key}__pick")] if hasattr(form, "getlist") \
                else [value for value in values if value in (form.get(f"{key}__pick") or [])]
            if chosen:
                picks[key] = chosen if multi else chosen[:1]
        options["picks"] = picks
    _check_shares(options)
    if options["rent_complement"] and field(options, "dpe_class").upper() in ("F", "G"):
        raise ValueError("Complément de loyer impossible pour un logement classé F ou G au DPE.")
    months = options["mobility_months"]
    if months and (not months.isdigit() or not 1 <= int(months) <= 10):
        raise ValueError("Bail mobilité : durée de 1 à 10 mois.")
    if "teom_mode" in form:
        mode = str(form.get("teom_mode"))
        if mode not in TEOM_MODES:
            raise ValueError("Mode de paiement de la TEOM invalide.")
        options["teom_mode"] = mode
    if "charges_mode" in form:
        options["charges_mode"] = "forfait" if str(form.get("charges_mode")) == "forfait" else "provision"
    if "annexes_sent" in form or any(f"annex_{key}" in form for key, _ in ANNEXES):
        options["annexes"] = [key for key, _ in ANNEXES if form.get(f"annex_{key}")]
    if options["inventory_annex"] and (furnished or equipped) and "inventory" not in options["annexes"]:
        options["annexes"] = [*options["annexes"], "inventory"]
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
        lines += [h("Clauses particulières"), Line(template_vars.lease_text(options["clauses"], tenant, options, property_))]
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
              cotenants: list[str] = (), final: bool = True, signing: dict | None = None) -> bytes:
    """The housing lease. ``final=False`` prints the draft to send before signing: marked as a
    draft on every page, without signature blocks, with what the tenant prepares for the signing."""
    o = options
    get = lambda key, default="": field(o, key) or default  # noqa: E731
    furnished = o["furnished"]
    equipped = bool(o.get("equipped")) and not furnished
    mobility = furnished and o["duration"] == "mob"
    flag = lambda key: bool(o.get(key))  # noqa: E731
    kind = "meublé" if furnished else "nu (non meublé)"
    rent, charges = tenant.rent_cents, tenant.charges_cents or 0
    numerals = iter(["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII", "XIII", "XIV"])
    h = lambda text: Line(f"{next(numerals)}. {text}", size=12, bold=True, space_before=14)  # noqa: E731
    sub = lambda text: Line(text, bold=True, space_before=8)  # noqa: E731
    people = [tenant.name, *cotenants]
    plural = len(people) > 1
    lines = [
        Line("Contrat de location" + (" — bail mobilité" if mobility else ""), size=18, bold=True, align="center"),
        Line(f"Logement {kind} à usage de résidence principale", size=11, align="center"),
        Line("Loi n° 89-462 du 6 juillet 1989 modifiée, titre Ier" + (" ter" if mobility else " bis" if furnished else "")
             + " — décret n° 2015-587 du 29 mai 2015", size=9, align="center"),
    ]
    if not final:
        lines.append(Line("Projet transmis pour relecture avant la signature : merci de signaler toute erreur ou question.",
                          size=10, align="center", space_before=6))
        lines.append(Line(mark("Surligné en orange") + " : ce qui sera complété le jour de la signature.",
                          size=9, align="center"))

    # I. Parties
    lines += [h("Désignation des parties"), sub("Le bailleur"),
              Line(", ".join([display_name(landlord, property_), *landlord_lines(landlord, property_)])
                   + (f" — {landlord.email}" if landlord.email else "")),
              sub("Locataires : " + ", ".join(people) if plural else "Le locataire")]
    from app.services import civility  # noqa: PLC0415

    gender = civility.gender_of(tenant)
    details = [civility.addressed(tenant.name, gender)]
    if get("tenant_birth"):
        details.append(f"{civility.agree(gender, 'né', 'née')} le {get('tenant_birth')}")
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
        if any(not name.startswith("Visale") for name in guarantors):
            lines.append(Line("L’acte de cautionnement est signé à la main par la caution, avant la signature du bail.",
                              bold=True))

    # II. Object
    lines += [h("Objet du contrat"), sub("A. Consistance du logement"),
              Line(f"Adresse : {property_.address}" + (f", étage {property_.floor}" if property_.floor else "") + "."
                   + (f" Identifiant fiscal du logement : {get('fiscal_id')}." if get("fiscal_id") else ""))]
    building = [f"Habitat {get('habitat', 'collectif')}", f"régime juridique de l’immeuble : {get('regime', 'copropriété')}"]
    if get("lot"):
        building.append(f"lot n° {get('lot')}" + (f" ({share_text(o.get('tantiemes', ''), o.get('tantiemes_total', ''))})"
                                                   if o.get("tantiemes") else ""))
    if get("period"):
        building.append(f"période de construction : {get('period')}")
    lines.append(Line(", ".join(building) + "."))
    lines.append(Line(f"Surface habitable : {_surface(o['surface'])}"
                      + (f" — nombre de pièces principales : {get('rooms')}" if get("rooms") else "") + "."))
    if get("description"):
        lines.append(Line(f"Description, éléments d’équipement : {get('description').rstrip('.')}."))
    if get("heating") or get("hot_water"):
        lines.append(Line("; ".join(part for part in (
            f"Chauffage : {get('heating')}" if get("heating") else "",
            f"eau chaude sanitaire : {get('hot_water')}" if get("hot_water") else "") if part) + "."))
    if get("max_occupants"):
        lines.append(Line(f"Le logement est équipé pour recevoir {get('max_occupants')} personne{s(int(get('max_occupants')) if str(get('max_occupants')).isdigit() else 2)} au maximum."))
    lines.append(Line("Le logement répond aux critères de décence (décret n° 2002-120 du 30 janvier 2002). Rappel : en "
                      "France métropolitaine, le niveau de performance minimal correspond à la classe F du DPE depuis "
                      "le 1er janvier 2025, E à compter du 1er janvier 2028 et D à compter du 1er janvier 2034."
                      + (f" Classe DPE du logement : {get('dpe_class').upper()}." if get("dpe_class") else "")))
    lines.append(sub("B. Destination des locaux"))
    if flag("mixed_use"):
        lines.append(Line("Usage mixte professionnel et d’habitation : le logement est la résidence principale du "
                          "locataire, qui peut y exercer une activité professionnelle, à l’exclusion de toute activité "
                          "commerciale ou artisanale et de la réception de clientèle contraire au règlement de "
                          "l’immeuble. Le locataire fait son affaire des autorisations et assurances qu’elle requiert."))
    else:
        lines.append(Line("Usage exclusif d’habitation et de résidence principale du locataire. Aucune activité "
                          "professionnelle, commerciale ou artisanale ne peut y être exercée."))
    if get("private_annexes") or get("common_equipment") or get("internet"):
        lines.append(sub("C. Locaux, équipements et technologies de l’information"))
        for key, label in (("private_annexes", "Locaux et équipements à usage privatif"),
                           ("common_equipment", "Parties et équipements communs"),
                           ("internet", "Accès aux technologies de l’information")):
            if get(key):
                lines.append(Line(f"{label} : {get(key)}."))
    annexed = flag("inventory_annex")
    if equipped:
        lines += [sub("Mobilier mis à disposition"),
                  Line("Le bailleur laisse à la disposition du locataire le mobilier "
                       + (f"comprenant notamment : {get('furniture_list')}. Le détail complet figure dans l’inventaire"
                          if get("furniture_list") else "décrit dans l’inventaire")
                       + " annexé au présent contrat, établi contradictoirement à la remise des clés et signé par les "
                       "parties, qui fait partie intégrante du bail ; en cas de différence, cet inventaire prévaut."
                       if annexed else
                       "Le bailleur laisse à la disposition du locataire le mobilier suivant"
                       + (f" : {get('furniture_list')}." if get("furniture_list") else ", décrit dans l’état des lieux.")),
                  Line("Ce mobilier ne comprend pas l’ensemble des éléments exigés par le décret n° 2015-981 du 31 "
                       "juillet 2015 : la location n’est pas une location meublée au sens de l’article 25-4 de la loi "
                       "du 6 juillet 1989 et reste soumise aux règles de la location nue (titre Ier). Le locataire en a "
                       "la garde, l’entretient et le restitue en fin de bail dans l’état de l’état des lieux d’entrée, "
                       "sauf usure normale.")]
    if furnished and annexed:
        lines += [sub("Mobilier"),
                  Line("Le logement est loué meublé, avec au moins les éléments fixés par le décret n° 2015-981 du 31 "
                       "juillet 2015."
                       + (f" Il comprend notamment : {get('furniture_list')}." if get("furniture_list") else "")
                       + " Le mobilier et les équipements fournis sont décrits"
                       + (" en détail" if get("furniture_list") else "")
                       + " dans l’inventaire et état détaillé du mobilier (article 25-5 de la loi), établi "
                       "contradictoirement à la remise des clés, signé par les parties et annexé au présent contrat, "
                       "dont il fait partie intégrante : il a la même valeur que s’il était reproduit ici et, en cas de "
                       "différence, il prévaut.")]
    elif furnished:
        lines += [sub("Mobilier"),
                  Line("Le logement est loué meublé, avec au moins les éléments fixés par le décret n° 2015-981 du "
                       f"31 juillet 2015 : {FURNITURE}."
                       + (f" Mobilier fourni : {get('furniture_list')}." if get("furniture_list") else "")
                       + " L’inventaire détaillé est annexé au présent contrat.")]

    # III. Dates and duration
    if mobility:
        months = get("mobility_months", "…")
        lines += [h("Date de prise d’effet et durée du contrat"),
                  Line(f"Prise d’effet : {_fr(tenant.lease_start)}. Durée : {months} mois. Le bail mobilité, d’une "
                       "durée de un à dix mois, n’est ni renouvelable ni reconduit ; il peut être prolongé une fois par "
                       "avenant, sans que la durée totale dépasse dix mois. À son terme, un nouveau bail ne peut être "
                       "conclu entre les mêmes parties que sous le régime du bail meublé (titre Ier bis).", bold=True),
                  Line("Motif du bail mobilité (titre Ier ter de la loi) : le locataire justifie, à la date de prise "
                       f"d’effet, être en {get('mobility_reason', '……………………………')}."),
                  Line("Congé du locataire : à tout moment, avec un préavis d’un mois, par lettre recommandée avec "
                       "accusé de réception, acte de commissaire de justice ou remise en main propre contre récépissé. "
                       "Le bailleur ne peut pas donner congé en cours de bail.")]
    else:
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
    if o.get("first_letting"):
        lines.append(Line("Loyer du précédent locataire : sans objet, première location du logement depuis son "
                          "acquisition par le bailleur."))
    if o["tense_zone"]:
        lines.append(Line("Le logement est situé dans une zone d’urbanisation de plus de 50 000 habitants où le loyer "
                          "à la relocation est soumis au décret fixant annuellement le montant maximum d’évolution "
                          "des loyers."))
        if get("previous_rent") and not o.get("first_letting"):
            lines.append(Line(f"Loyer du dernier locataire : {get('previous_rent')}"
                              + (f", versé jusqu’au {get('previous_rent_date')}" if get("previous_rent_date") else "")
                              + (f", dernière révision le {get('last_revision')}" if get("last_revision") else "") + "."))
    elif get("previous_rent") and not o.get("first_letting"):
        lines.append(Line(f"Loyer du précédent locataire (départ depuis moins de 18 mois) : {get('previous_rent')}."))
    if property_.rent_reference_cents or property_.rent_reference_max_cents:
        parts = []
        if property_.rent_reference_cents:
            parts.append(f"loyer de référence : {_euros(property_.rent_reference_cents)} par m²")
        if property_.rent_reference_max_cents:
            parts.append(f"loyer de référence majoré : {_euros(property_.rent_reference_max_cents)} par m²")
        lines.append(Line("Logement situé en zone d’encadrement des loyers — " + ", ".join(parts) + " de surface habitable."))
    if get("rent_complement"):
        lines.append(Line(f"Complément de loyer : {get('rent_complement').rstrip('.')}. Il est justifié par des "
                          "caractéristiques de localisation ou de confort déterminantes ; le locataire peut le contester "
                          "devant la commission départementale de conciliation dans le délai d’un an à compter de la "
                          "signature du bail."))
    revision_day = (f"le {_day_month(tenant.revision_date)}" if tenant.revision_date else
                    f"le {_day_month(tenant.lease_start)}" if tenant.lease_start else "à la date anniversaire du contrat")
    irl = f"IRL du {get('irl_quarter', default_irl_quarter(tenant.lease_start))}" + (
        f" (valeur {get('irl_value')})" if get("irl_value") else "")
    if mobility:
        lines += [sub("B. Révision du loyer"),
                  Line("Le loyer d’un bail mobilité ne peut pas être révisé en cours de bail."),
                  sub("C. Charges récupérables")]
    else:
        lines += [sub("B. Révision du loyer"),
              Line(f"Le loyer est révisé de plein droit chaque année {revision_day}, en fonction de la variation "
                   "de l’indice de référence des loyers (IRL) publié par l’INSEE, ou de l’indice qui lui serait "
                   "substitué. La révision prend effet à cette date sur simple courrier du bailleur ; la variation "
                   "retenue est celle de l’IRL du même trimestre sur un an, le dernier publié à la date de révision."),
              Line(f"Trimestre de référence pour la révision : {irl}.", bold=True),
              sub("C. Charges récupérables")]
    if mobility:
        lines.append(Line(f"Forfait de charges mensuel : {_amount(charges)}, non régularisable (bail mobilité), sans être manifestement disproportionné au regard des charges dues."))
    elif o["charges_mode"] == "forfait":
        lines.append(Line(f"Forfait de charges mensuel : {_amount(charges)}, non régularisable, révisé chaque année "
                          "dans les mêmes conditions que le loyer."))
    else:
        lines += [Line(f"Provision mensuelle pour charges : {_amount(charges)}, versée avec le loyer."),
                  Line("Régularisation annuelle en fonction des dépenses réelles : le complément éventuel est à la "
                       "charge du locataire, le trop-perçu lui est remboursé.", bold=True),
                  Line("Le décompte par nature de charges est adressé au locataire un mois avant la régularisation et "
                       "les justificatifs sont tenus à sa disposition pendant six mois. La provision peut être ajustée "
                       "à chaque régularisation en fonction des dépenses de l’année écoulée.")]
    if get("charges_detail"):
        lines.append(Line(f"Elle couvre : {get('charges_detail')}."))
    if o["teom"] and not mobility and o["charges_mode"] != "forfait":
        mode = o.get("teom_mode", "date")
        claim = {
            "date": "Taxe d’enlèvement des ordures ménagères (TEOM) à payer en plus du loyer et des charges : le "
                    "bailleur en adresse chaque année le justificatif (avis de taxe foncière) au "
                    f"{get('teom_date', '1er novembre')}.",
            "notice": "Taxe d’enlèvement des ordures ménagères (TEOM) à payer en plus du loyer et des charges : le "
                      "bailleur en adresse le justificatif (avis de taxe foncière) chaque année, dès sa réception.",
            "regularisation": "Taxe d’enlèvement des ordures ménagères (TEOM) à payer en plus du loyer et des "
                              "charges : elle est réclamée chaque année avec la régularisation des charges, sur "
                              "justificatif (avis de taxe foncière).",
            "provisions": "Taxe d’enlèvement des ordures ménagères (TEOM) comprise dans la provision mensuelle pour "
                          "charges : elle est régularisée chaque année avec les charges, sur justificatif (avis de "
                          "taxe foncière).",
        }[mode]
        lines += [Line(claim, bold=True),
                  Line("Charge récupérable, elle est due au prorata de la durée d’occupation de l’année"
                       + (" et payable à réception du justificatif." if mode in ("date", "notice") else ".")
                       + (f" Pour information, montant de la dernière année : {get('teom_amount')}." if get("teom_amount") else ""))]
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
                  Line(f"À verser à la signature : {_euros(first['total'])}." if mobility else
                       f"À verser à la signature, avec le dépôt de garantie de {_euros(first['deposit'])} : "
                       f"{_euros(first['at_signing'])}.", bold=True)]
    if get("energy_estimate"):
        lines += [sub("F. Dépenses d’énergie"),
                  Line(f"Montant estimé des dépenses annuelles d’énergie pour un usage standard : {get('energy_estimate')}"
                       + (f" (prix de référence {get('energy_year')})" if get("energy_year") else "") + ".")]

    lines += [h("Travaux"),
              Line("Travaux d’amélioration ou de mise en conformité avec les caractéristiques de décence effectués "
                   f"depuis la fin du dernier contrat de location : {get('works', 'néant').rstrip('.')}.")]
    if get("works_increase"):
        lines.append(Line("Majoration du loyer en cours de bail consécutive à des travaux d’amélioration réalisés par "
                          f"le bailleur, convenue par la présente clause expresse : {get('works_increase').rstrip('.')}."))
    if get("works_decrease"):
        lines.append(Line("Diminution de loyer en cours de bail consécutive à des travaux réalisés par le locataire, "
                          f"convenue par la présente clause expresse : {get('works_decrease').rstrip('.')}."))
    if get("savings_contribution") and not furnished:
        lines.append(Line("Contribution du locataire au partage des économies de charges après des travaux "
                          "d’économie d’énergie réalisés par le bailleur : "
                          f"{get('savings_contribution').rstrip('.')}. Elle figure distinctement sur l’avis d’échéance "
                          "et la quittance, pendant au plus quinze ans, et n’est due qu’une fois les travaux achevés."))

    # Deposit
    if mobility:
        lines += [h("Dépôt de garantie"),
                  Line("Aucun dépôt de garantie ne peut être exigé pour un bail mobilité.")]
    else:
        lines += [h("Dépôt de garantie"),
              Line(f"Montant : {_amount(tenant.deposit_cents or 0)} (au plus {'deux mois' if furnished else 'un mois'} "
                   "de loyer hors charges). Il ne porte pas intérêt. Il est restitué dans le délai d’un mois après la "
                   "remise des clés si l’état des lieux de sortie est conforme à celui d’entrée, de deux mois dans le "
                   "cas contraire, déduction faite des sommes dues et justifiées."
                   + (" En colocation, il est restitué en une fois au départ du dernier colocataire, sauf accord "
                      "écrit des parties pour un remboursement partiel au départ de l’un d’eux." if plural else ""))]
    lines += [h("Honoraires de location"),
              Line("Sans objet : le contrat est conclu directement entre les parties, sans intermédiaire rémunéré.")]

    # VI. Solidarity and termination
    lines += [h("Clause de solidarité et clause résolutoire"),
              Line("Le bail mobilité ne comporte pas de clause de solidarité entre les colocataires ou leurs "
                   "cautions : chacun répond de sa part." if plural and mobility else
                   "Les locataires et, le cas échéant, leurs garants sont tenus solidairement et indivisiblement de "
                   "l’exécution du bail." if plural else
                   "Le locataire et, le cas échéant, ses garants sont tenus solidairement de l’exécution du bail."),
              *([Line("Lorsqu’un colocataire donne congé, sa solidarité et celle de sa caution prennent fin à la date "
                      "d’effet du congé si un nouveau colocataire figure au bail, et au plus tard six mois après cette "
                      "date (article 8-1 de la loi). L’engagement de chaque caution identifie le colocataire qu’elle "
                      "garantit.")] if plural and not mobility else []),
              Line("Le présent contrat sera résilié de plein droit (article 24 de la loi du 6 juillet 1989) dans "
                   "les cas suivants :"),
              Line("• défaut de paiement : six semaines après un commandement de payer demeuré infructueux, à défaut "
                   "de paiement aux termes convenus de tout ou partie du loyer, des provisions ou de la régularisation "
                   "des charges ;", bold=True),
              *([] if mobility else [Line("• dépôt de garantie non versé : six semaines après un commandement de "
                                          "payer demeuré infructueux ;", bold=True)]),
              Line("• défaut d’assurance : un mois après un commandement demeuré infructueux, si le locataire ne "
                   "justifie pas d’une assurance contre les risques locatifs à la signature du bail, puis chaque année "
                   "à la demande du bailleur ;", bold=True),
              Line("• troubles de voisinage : dès qu’une décision de justice passée en force de chose jugée constate "
                   "le manquement du locataire à son obligation d’user paisiblement des locaux loués.", bold=True),
              Line("Mentions légales : le commandement est signifié par un commissaire de justice ; il reproduit la "
                   "présente clause et l’article 24 de la loi du 6 juillet 1989, rappelle la faculté pour le locataire "
                   "de saisir le fonds de solidarité pour le logement et, pour un bailleur personne physique ou une "
                   "société civile familiale, il est signalé à la commission de coordination des actions de "
                   "prévention des expulsions locatives (CCAPEX) lorsque les seuils fixés par arrêté préfectoral sont "
                   "atteints. Le bailleur assigne ensuite le locataire devant le juge pour faire constater l’acquisition "
                   "de la clause. Le locataire peut, dès réception du commandement, régler sa dette ou demander au juge "
                   "des délais de paiement, qui suspendent les effets de la clause tant qu’ils sont respectés. Pour le "
                   "défaut d’assurance, le bailleur peut aussi souscrire une assurance pour le compte du locataire et "
                   "lui en répercuter le coût, majoré dans la limite légale (article 7 de la loi).", size=9.5),
              Line("Une fois la clause acquise, le locataire doit libérer les lieux ; à défaut, son expulsion peut "
                   "être ordonnée par le juge des référés. Une offre de paiement ou d’exécution après l’expiration des "
                   "délais ne fait pas obstacle à la résiliation. Un paiement par chèque ne vaut règlement qu’après "
                   "encaissement. La clause est stipulée dans l’intérêt exclusif du bailleur, qui peut seul s’en "
                   "prévaloir.", size=9.5)]

    # VII. Obligations
    lines += [h("Obligations des parties et conditions d’occupation"),
              Line("Le locataire paie le loyer et les charges aux termes convenus ; use paisiblement du logement "
                   "suivant sa destination ; répond des dégradations survenues pendant la location ; prend à sa charge "
                   "l’entretien courant et les réparations locatives (décret n° 87-712 du 26 août 1987) ; fait "
                   "entretenir chaque année les équipements qui l’exigent (chaudière, ramonage) ; signale sans délai "
                   "tout sinistre ou dégradation ; ne transforme pas les lieux sans accord écrit ; ne sous-loue pas, "
                   "même partiellement, et ne cède pas le bail sans accord écrit du bailleur."),
              Line("Il occupe personnellement le logement à titre de résidence principale, au moins huit mois par an, "
                   "laisse exécuter les travaux urgents, d’entretien et d’amélioration des parties communes ou "
                   "privatives (article 7 de la loi)"
                   + ("." if furnished else " et entretient le détecteur de fumée installé par le bailleur.")
                   + (" Il répond aussi des dégradations du mobilier et signale sans délai toute panne des appareils "
                      "fournis ; leur usure normale est à la charge du bailleur, une panne due à un mauvais usage à la "
                      "sienne." if furnished or equipped else "")),
              Line("Il s’assure contre les risques locatifs (assurance habitation) pendant toute la durée du bail et en "
                   "remet l’attestation à la signature du bail, puis chaque année à la demande du bailleur."
                   + (" En colocation, le bailleur peut souscrire cette assurance pour le compte des colocataires, "
                      "le montant de la prime, éventuellement majoré, étant récupérable par douzième avec le loyer "
                      "(article 8-1 de la loi)." if plural and flag("roommate_insurance") else "")),
              Line("Il laisse visiter les lieux loués deux heures par jour pendant les jours ouvrables, en vue de la "
                   "vente ou de la relocation. L’horaire de visite est défini par accord entre les parties ; à "
                   f"défaut d’accord, les visites ont lieu entre {get('visit_hours', '17 h et 19 h').replace(' à ', ' et ')}."),
              Line("Il n’utilise aucun appareil de chauffage à combustion (pétrole, gaz en bouteille) sans accord écrit "
                   "du bailleur, ne modifie pas les installations d’électricité, de gaz et d’eau, et ne jette dans les "
                   "canalisations aucun objet de nature à les obstruer."
                   + (" Il ne perce ni le carrelage ni la faïence et laisse dégagées les bouches de ventilation (VMC)."
                      if flag("no_drilling") else "")),
              *[Line(text) for key, text in (
                  ("boiler", "Il fait entretenir chaque année la chaudière par un professionnel et en remet "
                             "l’attestation au bailleur."),
                  ("chimney", "Il fait ramoner les conduits de fumée (cheminée, poêle) selon le règlement sanitaire "
                              "départemental et en remet l’attestation au bailleur."),
                  ("heat_pump", "Il fait entretenir périodiquement la pompe à chaleur ou la climatisation par un "
                                "professionnel et en remet l’attestation au bailleur."),
                  ("garden", "Il entretient le jardin privatif : tonte de la pelouse, taille des haies et arbustes, "
                             "désherbage, ramassage des feuilles."),
                  ("gutters", "Il dégorge les conduits de descentes d’eaux pluviales, chéneaux et gouttières "
                              "accessibles."),
                  ("pool", "Il assure l’entretien courant de la piscine : nettoyage, produits de traitement, "
                           "surveillance du niveau d’eau."),
                  ("snow", "Il assure le déneigement et la propreté du trottoir devant le logement, selon la "
                           "réglementation municipale."),
                  ("septic", "Le logement relève d’un assainissement individuel : le locataire en assure l’entretien "
                             "courant et le coût de la vidange de la fosse est une charge récupérable."),
                  ("sublet_allowed", "Par dérogation, le bailleur accepte le principe d’une sous-location : le "
                                     "locataire lui soumet par écrit le prix demandé, qui ne peut excéder au mètre "
                                     "carré celui du présent bail, et remet au sous-locataire l’accord écrit du "
                                     "bailleur et une copie du bail."),
                  ("domiciliation", "Le locataire peut domicilier au logement le siège de l’entreprise dont il est le "
                                    "représentant légal, sans y recevoir de clientèle ni de marchandises."),
              ) if flag(key)],
              Line("Il respecte le règlement de copropriété ou de l’immeuble, la tranquillité du voisinage et ne "
                   "détient que des animaux domestiques ne causant ni dégât ni trouble ; la détention d’un chien de "
                   "première catégorie (chien d’attaque, code rural et de la pêche maritime) est interdite. Il informe le bailleur de son "
                   "mariage ou de son PACS pour que le bail soit opposable au conjoint ou partenaire."),
              Line("Le bailleur délivre un logement décent en bon état d’usage et de réparation, en assure la "
                   "jouissance paisible et effectue les réparations autres que locatives."
                   + (" En location meublée, il assure aussi l’entretien et le remplacement du détecteur de fumée."
                      if furnished else ""))]

    # VIII. Notices by e-mail
    lines += [h("Notifications"),
              Line("Les parties acceptent que les échanges courants (avis d’échéance, quittances, régularisation des "
                   "charges, révision du loyer) se fassent par e-mail aux adresses indiquées. Les congés et mises en "
                   "demeure restent adressés par lettre recommandée, acte de commissaire de justice ou remise en main "
                   "propre contre récépissé."
                   + (" Chaque partie accepte de recevoir les lettres recommandées par voie électronique (articles "
                      "L. 100 et suivants du code des postes et des communications électroniques), à l’adresse e-mail "
                      "indiquée." if flag("electronic_registered") else "")
                   + " Pour l’exécution du bail, le bailleur élit domicile à son adresse "
                   "ci-dessus et le locataire dans les lieux loués.")]
    own = [template_vars.lease_text(item.get("text", ""), tenant, options, property_)
           for item in (o.get("own_clauses") or {}).values() if isinstance(item, dict)]
    clauses = template_vars.lease_text(get("clauses"), tenant, options, property_) if get("clauses") else ""
    own = [text for text in own if text]
    if own or clauses:
        lines += [h("Clauses particulières"), *(Line(text) for text in own), *([Line(clauses)] if clauses else [])]
    lines += [h("Informations du locataire"),
              Line("L’état des risques annexé indique, le cas échéant, les sinistres ayant donné lieu à indemnisation "
                   "au titre des catastrophes naturelles ou technologiques. Les diagnostics annexés sont communiqués à "
                   "titre d’information."
                   + (" Le dossier technique amiante des parties communes est tenu à la disposition du locataire auprès "
                      "du syndic." if get("regime") == "copropriété" else ""))]
    if o["annexes"]:
        labels = dict(ANNEXES)
        lines += [h("Annexes"), *[Line(f"• {labels[key]}") for key in o["annexes"] if key in labels]]

    if final:
        sureties = [name for name in guarantors if not name.startswith("Visale")]
        lines += [
            Line(f"Fait en {len(people) + len(sureties) + 1} exemplaires originaux, {get('signed_at').rstrip('.') or 'à …, le …'}.",
                 space_before=18),
            Line("Chaque partie fait précéder sa signature de la mention manuscrite « Lu et approuvé ».", size=9),
            Line("Le bailleur", bold=True, space_before=12),
            Line(display_name(landlord, property_)),
            *signature_svc.pdf_lines(landlord),
            Line(" ", space_before=24),
        ]
        for name in people:
            lines += [Line("Le locataire", bold=True, space_before=14), Line(name), Line(" ", space_before=44)]
        for name in sureties:
            lines += [Line("La caution (acte de cautionnement annexé)", bold=True, space_before=14), Line(name),
                      Line(" ", space_before=44)]
        return render(lines, title=f"Bail {property_.name} — {tenant.name}", footer=FINAL_FOOTER)

    sureties = [name for name in guarantors if not name.startswith("Visale")]
    lines += [Line(f"Fait en {len(people) + len(sureties) + 1} exemplaires originaux, "
                   + mark(get("signed_at").rstrip(".") or "à …, le …") + " (lieu et date de l’acte).", space_before=18),
              Line("Chaque partie paraphe chaque page et fait précéder sa signature de la mention « Lu et approuvé ».",
                   size=9),
              Line("À prévoir pour la signature", size=14, bold=True, new_page=True),
              Line("Surligné en jaune : indispensable, sans quoi le bail n’est pas signé.", size=9,
                   highlight="yellow", space_before=4),
              Line(mark("Surligné en orange") + " : complété le jour de la signature.", size=9)]
    if signing:
        strong = signing.get("strong", ())
        lines += [Line(f"• {item}", bold=item in strong, highlight="yellow" if item in strong else None, space_before=3)
                  for item in signing["items"]]
        day = lambda step: step.replace("relevé des compteurs", mark("relevé des compteurs")).replace(  # noqa: E731
            "remise des clés", mark("remise des clés")).replace("date et signature", mark("date") + " et signature")
        lines += [Line("Déroulé de la signature", size=13, bold=True, space_before=14),
                  *[Line(f"{number}. {day(step)}", space_before=2) for number, step in enumerate(signing["steps"], start=1)]]
    else:
        if first:
            lines.append(Line(f"• Virement à faire au moment de la signature : {_euros(first['at_signing'])} (dépôt de "
                              f"garantie {_euros(first['deposit'])} + premier loyer charges comprises {_euros(first['total'])})."))
        lines += [
            Line("• Attestation d’assurance habitation obligatoire le jour de la signature du bail.", bold=True,
                 highlight="yellow"),
            Line(f"• Contrat d’électricité (et de gaz le cas échéant) à souscrire à votre nom à compter du "
                 f"{_fr(tenant.lease_start)}, avec le relevé des compteurs de l’état des lieux d’entrée."),
            Line("• Pièce d’identité de chaque signataire et, le cas échéant, acte de cautionnement signé ou visa Visale."),
        ]
    lines.append(Line("Le bail définitif, identique à ce projet sauf corrections convenues, sera signé en autant "
                      "d’exemplaires que de parties.", space_before=8))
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
