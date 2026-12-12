"""The variables a text of « Mes modèles » can use (services/text_template.py).

Each variable has a name typed in braces (« {loyer} »), a description and a group shown in the
list of variables, and a way to read its value from a letter (services/letters.Context and the
letter's options) or from a lease (services/lease_doc options). The letter's own options, built-in
or added by the user, are variables too: « Ton » is ``{ton}``, « Réponse attendue sous »
``{reponse_attendue_sous}``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Callable

from app.services.formatting import euros, number_fr
from app.services.text_template import Choice, Raw, name_key

KIND_LABELS = {"apartment": "Logement", "parking": "Parking", "cellar": "Cave", "other": "Autre"}
TENANT_STATES = {"future": "à venir", "current": "en place", "former": "parti"}
RECIPIENTS = {"candidate": "candidat", "tenant": "locataire", "contact": "contact", "other": "autre", "": "aucun"}


@dataclass(frozen=True)
class Var:
    name: str
    label: str
    group: str
    read: Callable
    example: str = ""


def money(cents: int | None) -> Raw | None:
    return None if cents is None else Raw(f"{euros(cents)} €", cents / 100)


def day(value: date | None) -> Raw | None:
    return None if value is None else Raw(value.strftime("%d/%m/%Y"), value.toordinal())


def _kind(property_) -> Choice | None:
    if property_ is None:
        return None
    key = getattr(property_.kind, "value", property_.kind)
    return Choice(key, KIND_LABELS.get(key, key))


def tenant_state(tenant, today: date) -> Choice | None:
    if tenant is None:
        return None
    if tenant.lease_start and tenant.lease_start > today:
        key = "future"
    elif tenant.lease_end and tenant.lease_end < today:
        key = "former"
    else:
        key = "current"
    return Choice(key, TENANT_STATES[key])


# ---------------------------------------------------------------------------------------------
# Letters


def _recipient(ctx) -> Choice:
    key = "candidate" if ctx.candidate is not None else "tenant" if ctx.tenant is not None else \
        "contact" if ctx.contact is not None else "other" if ctx.by_hand else ""
    return Choice(key, RECIPIENTS[key])


def _situations(ctx) -> list[Choice]:
    from app.services import candidate_docs  # noqa: PLC0415

    if ctx.candidate is None:
        return []
    return [Choice(key, candidate_docs.OCCUPATIONS[key]) for key in candidate_docs.occupations_of(ctx.candidate)]


def _guarantee(ctx) -> Choice | None:
    from app.services.candidates import GUARANTEES  # noqa: PLC0415

    if ctx.candidate is None:
        return None
    key = ctx.candidate.guarantee or ""
    return Choice(key, GUARANTEES.get(key, key))


def _status(ctx) -> Choice | None:
    from app.services.candidates import STATUSES  # noqa: PLC0415

    if ctx.candidate is None:
        return None
    return Choice(ctx.candidate.status, STATUSES.get(ctx.candidate.status, ctx.candidate.status))


def _ratio(ctx) -> Raw | None:
    candidate = ctx.candidate
    cost = (ctx.terms.get("rent_cents") or 0) + (ctx.terms.get("charges_cents") or 0)
    if candidate is None or not candidate.income_cents or not cost:
        return None
    income = candidate.income_cents + sum(getattr(person, "income_cents", 0) or 0 for person in ctx.guarantors)
    ratio = income / cost
    return Raw(f"{ratio:.1f}".replace(".", ","), round(ratio, 2))


def _civility(ctx) -> str:
    from app.services.civility import title  # noqa: PLC0415

    return title(ctx.gender)


def _gender(ctx) -> str:
    from app.services.civility import label  # noqa: PLC0415

    return label(ctx.gender).lower()


def _landlord_name(ctx) -> str:
    from app.services.identity import display_name  # noqa: PLC0415

    return display_name(ctx.landlord, ctx.property_)


def _landlord_email(ctx) -> str:
    from app.services.identity import gmail_address  # noqa: PLC0415

    return ctx.landlord.email or gmail_address(ctx.landlord) or ""


def _address(ctx) -> str:
    from app.services.rent_mail import premises_line  # noqa: PLC0415

    return premises_line(ctx.property_) if ctx.property_ else ""


def _rent_total(ctx) -> Raw | None:
    rent = ctx.terms.get("rent_cents")
    return None if rent is None else money(rent + (ctx.terms.get("charges_cents") or 0))


LETTER_VARS: tuple[Var, ...] = (
    Var("prénom", "Prénom du destinataire (nom entier pour une agence, une société)", "Destinataire",
        lambda c, v: c.first_name, "Léa"),
    Var("nom", "Nom complet du destinataire", "Destinataire", lambda c, v: c.recipient_name, "Léa Martin"),
    Var("email", "E-mail du destinataire", "Destinataire", lambda c, v: c.email or "", "lea@example.org"),
    Var("civilité", "« Madame » ou « Monsieur » selon le genre du contact (vide s’il n’est pas renseigné ou « Autre »)",
        "Destinataire", lambda c, v: _civility(c), "Madame"),
    Var("nom_civilité", "« Madame Martin », ou le nom seul si le genre n’est pas renseigné", "Destinataire",
        lambda c, v: c.called, "Madame Martin"),
    Var("genre", "Genre du contact : femme, homme, autre ou non renseigné", "Destinataire",
        lambda c, v: _gender(c), "femme"),
    Var("destinataire", "Qui reçoit le courrier : candidat, locataire, contact, autre", "Destinataire",
        lambda c, v: _recipient(c), "candidat"),
    Var("statut", "Où en est le candidat : Nouveau, Visite prévue, Visité, Dossier complet, Retenu, Non retenu, Désisté",
        "Candidat", lambda c, v: _status(c), "Visité"),
    Var("situation", "Situations du candidat (plusieurs possibles) : CDI / fonctionnaire, CDD, Étudiant…",
        "Candidat", lambda c, v: _situations(c), "Étudiant"),
    Var("garantie", "Garantie du candidat : Aucune, Garant, Visale, Autre", "Candidat", lambda c, v: _guarantee(c), "Garant"),
    Var("garant", "Le candidat a un garant (oui / non)", "Candidat",
        lambda c, v: bool(c.guarantors) or bool(c.candidate and c.candidate.guarantee == "person"), "oui"),
    Var("nb_garants", "Nombre de garants enregistrés", "Candidat", lambda c, v: len(c.guarantors), "1"),
    Var("garants", "Noms des garants", "Candidat", lambda c, v: [person.name for person in c.guarantors], "Paul Martin"),
    Var("revenus", "Revenus mensuels nets du candidat", "Candidat",
        lambda c, v: money(c.candidate.income_cents) if c.candidate and c.candidate.income_cents else None, "1 800,00 €"),
    Var("taux", "Revenus (garants compris) divisés par le loyer charges comprises", "Candidat", lambda c, v: _ratio(c), "3,2"),
    Var("pieces_manquantes", "Pièces encore attendues (courrier « pièces reçues »)", "Candidat",
        lambda c, v: list(c.docs.get("missing") or []), "RIB"),
    Var("pieces_recues", "Pièces déjà reçues (courrier « pièces reçues »)", "Candidat",
        lambda c, v: list(c.docs.get("received") or []), "Pièce d’identité"),
    Var("dossier_complet", "Toutes les pièces comptées sont reçues (oui / non)", "Candidat",
        lambda c, v: bool(c.docs) and not c.docs.get("missing"), "non"),
    Var("statut_locataire", "Locataire : à venir, en place ou parti", "Locataire",
        lambda c, v: tenant_state(c.tenant, c.today), "en place"),
    Var("date_entree", "Début du bail du locataire", "Locataire",
        lambda c, v: day(c.tenant.lease_start) if c.tenant else None, "01/09/2026"),
    Var("date_fin", "Fin du bail du locataire, si elle est connue", "Locataire",
        lambda c, v: day(c.tenant.lease_end) if c.tenant else None, "31/08/2029"),
    Var("colocataires", "Les autres colocataires", "Locataire", lambda c, v: list(c.cotenants), "Hugo Bernard"),
    Var("bien", "Nom du bien", "Bien", lambda c, v: c.property_.name if c.property_ else "", "Studio Capitole"),
    Var("adresse", "Adresse du bien", "Bien", lambda c, v: _address(c), "12 rue du Taur, 31000 Toulouse"),
    Var("type_bien", "Logement, Parking, Cave ou Autre", "Bien", lambda c, v: _kind(c.property_), "Logement"),
    Var("meuble", "Le logement est meublé (oui / non)", "Bien",
        lambda c, v: bool(c.lease.get("furnished")) if c.lease else bool(c.property_ and c.property_.is_furnished), "oui"),
    Var("surface", "Surface habitable en m²", "Bien",
        lambda c, v: Raw(f"{number_fr(c.property_.surface_m2)} m²", c.property_.surface_m2)
        if c.property_ and c.property_.surface_m2 else None, "28 m²"),
    Var("loyer", "Loyer hors charges", "Bien", lambda c, v: money(c.terms.get("rent_cents")), "528,17 €"),
    Var("charges", "Charges mensuelles", "Bien", lambda c, v: money(c.terms.get("charges_cents")), "40,00 €"),
    Var("loyer_cc", "Loyer charges comprises", "Bien", lambda c, v: _rent_total(c), "568,17 €"),
    Var("depot", "Dépôt de garantie", "Bien", lambda c, v: money(c.terms.get("deposit_cents")), "520,00 €"),
    Var("date_debut", "Début du bail proposé ou en cours", "Bien", lambda c, v: day(c.terms.get("lease_start")),
        "01/09/2026"),
    Var("mon_nom", "Votre nom (ou celui de la société du bien)", "Vous", lambda c, v: _landlord_name(c), "Claire Fabre"),
    Var("mon_telephone", "Votre téléphone", "Vous", lambda c, v: c.landlord.phone or "", "06 45 78 12 90"),
    Var("mon_email", "Votre e-mail", "Vous", lambda c, v: _landlord_email(c), "claire@example.org"),
    Var("aujourdhui", "Date du jour", "Vous", lambda c, v: day(c.today), "09/12/2026"),
)
# A condition showing how each variable is tested, for the guide of « Mes modèles ».
TESTS = {
    "prénom": "{si prénom}Bonjour {prénom},{sinon}Bonjour,{fin}",
    "destinataire": "{si destinataire = locataire}…{fin}",
    "civilité": "{si civilité}Bonjour {nom_civilité},{sinon}Madame, Monsieur,{fin}",
    "genre": "{si genre = femme}née{sinon}{si genre = homme}né{sinon}né(e){fin}{fin}",
    "statut": "{si statut = Visité}…{fin}",
    "situation": "{si situation contient étudiant}…{fin}",
    "garantie": "{si garantie = Visale}…{fin}",
    "garant": "{si non garant}…{fin}",
    "nb_garants": "{si nb_garants >= 2}…{fin}",
    "revenus": "{si revenus < 1500}…{fin}",
    "taux": "{si taux < 3}…{fin}",
    "pieces_manquantes": "{si pieces_manquantes contient RIB}…{fin}",
    "dossier_complet": "{si dossier_complet}…{sinon}Il manque : {pieces_manquantes}.{fin}",
    "statut_locataire": "{si statut_locataire = en place}…{fin}",
    "date_entree": "{si date_entree < 01/01/2025}…{fin}",
    "date_fin": "{si date_fin}…{fin}",
    "colocataires": "{si colocataires}et {colocataires}{fin}",
    "type_bien": "{si type_bien = Parking}…{fin}",
    "meuble": "{si meuble}…{sinon}…{fin}",
    "surface": "{si surface < 20}…{fin}",
    "loyer": "{si loyer > 600}…{fin}",
    "loyer_cc": "{si loyer_cc >= 700}…{fin}",
    "depot": "{si non depot}Aucun dépôt de garantie.{fin}",
    "date_debut": "{si date_debut >= 01/09/2026}…{fin}",
    "mon_telephone": "{si mon_telephone}Tél. {mon_telephone}{fin}",
}

# Filled by services/letters.py when the text is written: the opening and the closing lines.
MESSAGE_VARS = (
    ("salutation", "« Bonjour Léa, » selon le ton", "Message"),
    ("signature", "Formule de fin, votre nom et vos coordonnées", "Message"),
    ("texte_application", "Le texte que l’application aurait écrit (sans salutation ni signature)", "Message"),
    ("phrases", "Vos phrases cochées dans le courrier", "Message"),
)


def option_name(opt, taken: set[str]) -> str:
    """The variable of a letter option: its label (« Réponse attendue sous » → reponse_attendue_sous),
    or its key when two options share a label."""
    name = name_key(opt.label) or opt.key
    if name in taken:
        name = name_key(opt.key)
    taken.add(name)
    return name


def option_value(opt, value):
    labels = dict(opt.choices)
    if opt.type == "flag":
        return bool(value)
    if opt.type == "choice":
        return Choice(str(value or ""), labels.get(value, str(value or "")))
    if opt.type == "multi":
        return [Choice(key, labels.get(key, key)) for key in (value or [])]
    if opt.type == "date":
        return day(value) if isinstance(value, date) else None
    if opt.type == "amount":
        return money(value) if isinstance(value, int) else None
    return str(value or "")


def letter_catalogue(options: list) -> list[tuple[str, str, str]]:
    """(name, description, group) of every variable of a letter kind, options included."""
    rows = [(var.name, var.label, var.group) for var in LETTER_VARS]
    rows += list(((name, label, group) for name, label, group in MESSAGE_VARS))
    taken = {name_key(name) for name, _, _ in rows}
    for opt in options:
        if opt.key == "phrases":
            continue
        rows.append((option_name(opt, taken), f"Option « {opt.label} »"
                     + (" : " + ", ".join(label for _, label in opt.choices[:8]) if opt.choices else ""),
                     "Options du courrier"))
    return rows


def letter_values(ctx, values: dict, options: list) -> dict:
    result = {var.name: var.read(ctx, values) for var in LETTER_VARS}
    taken = {name_key(var.name) for var in LETTER_VARS} | {name_key(name) for name, _, _ in MESSAGE_VARS}
    for opt in options:
        if opt.key == "phrases":
            continue
        result[option_name(opt, taken)] = option_value(opt, values.get(opt.key))
    return result


# ---------------------------------------------------------------------------------------------
# Lease (clauses typed by the user)


LEASE_VARS: tuple[Var, ...] = (
    Var("locataire", "Nom du locataire", "Bail", lambda t, o, p: t.name, "Léa Martin"),
    Var("civilité", "« Madame » ou « Monsieur » selon le genre du contact du locataire (vide sinon)", "Bail",
        lambda t, o, p: _tenant_civility(t), "Madame"),
    Var("genre", "Genre du locataire : femme, homme, autre ou non renseigné", "Bail",
        lambda t, o, p: _tenant_gender(t), "femme"),
    Var("bien", "Nom du bien", "Bail", lambda t, o, p: p.name, "Studio Capitole"),
    Var("type_bien", "Logement, Parking, Cave ou Autre", "Bail", lambda t, o, p: _kind(p), "Logement"),
    Var("meuble", "Location meublée (oui / non)", "Bail", lambda t, o, p: bool(o.get("furnished")), "oui"),
    Var("duree", "Durée du bail", "Bail", lambda t, o, p: _duration(o), "3 ans"),
    Var("loyer", "Loyer hors charges", "Bail", lambda t, o, p: money(t.rent_cents), "528,17 €"),
    Var("charges", "Charges mensuelles", "Bail", lambda t, o, p: money(t.charges_cents), "40,00 €"),
    Var("depot", "Dépôt de garantie", "Bail", lambda t, o, p: money(t.deposit_cents), "520,00 €"),
    Var("date_debut", "Début du bail", "Bail", lambda t, o, p: day(t.lease_start), "01/09/2026"),
    Var("surface", "Surface habitable en m²", "Bail",
        lambda t, o, p: Raw(f"{number_fr(o.get('surface'))} m²", o.get("surface")) if o.get("surface") else None, "28 m²"),
    Var("zone_tendue", "Logement en zone tendue (oui / non)", "Bail", lambda t, o, p: bool(o.get("tense_zone")), "non"),
)


def _tenant_civility(tenant) -> str:
    from app.services.civility import gender_of, title  # noqa: PLC0415

    return title(gender_of(tenant))


def _tenant_gender(tenant) -> str:
    from app.services.civility import gender_of, label  # noqa: PLC0415

    return label(gender_of(tenant)).lower()


def _duration(options: dict) -> str:
    from app.services.lease_doc import DURATIONS, PARKING_DURATIONS  # noqa: PLC0415

    key = options.get("duration", "")
    return DURATIONS.get(key) or PARKING_DURATIONS.get(key) or ""


def guide_rows(variables) -> list[tuple[str, list[tuple[str, str, str, str]]]]:
    """(group, [(name, description, example, test)]) for the guide of « Mes modèles »."""
    groups: list[tuple[str, list]] = []
    for var in variables:
        if not groups or groups[-1][0] != var.group:
            groups.append((var.group, []))
        groups[-1][1].append((var.name, var.label, var.example, TESTS.get(var.name, "")))
    return groups


def lease_catalogue() -> list[tuple[str, str, str]]:
    return [(var.name, var.label, var.group) for var in LEASE_VARS]


def lease_values(tenant, options: dict, property_) -> dict:
    return {var.name: var.read(tenant, options, property_) for var in LEASE_VARS}


def lease_text(text: str, tenant, options: dict, property_) -> str:
    """Special clauses with variables and conditions (« {si meuble}…{fin} »); a text that is not a
    valid template (braces typed for themselves) is printed as typed."""
    from app.services import text_template  # noqa: PLC0415

    if "{" not in text and "[" not in text:
        return text
    try:
        return text_template.render(text, lease_values(tenant, options, property_))
    except text_template.TemplateError:
        return text
