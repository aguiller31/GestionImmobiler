"""« Courriers »: messages to candidates and tenants written from ticked options.

Three kinds of letters are generated here:

- ``accept``: the candidate is chosen; next steps (signing, what to bring, payment);
- ``refuse``: the candidate is not chosen, with a neutral reason only (no discriminatory
  ground can be given, article 1 of the loi du 6 juillet 1989);
- ``notice``: the landlord ends the lease (« congé »): reprise, vente or motif légitime et
  sérieux for a home (articles 15 and 25-8 of the loi du 6 juillet 1989), the end of a parking or
  cellar contract (Code civil), or a reminder of the end of a bail mobilité or a 9-month student
  lease, which end by themselves. The formal letter is a PDF; the e-mail announces it humanly.

Each letter keeps its options as JSON: the text is generated again whenever they change, until
the user retouches it by hand (``Letter.subject`` / ``Letter.body``). A template is a letter
without recipient; its options (and its retouched text, with placeholders) start new letters.
Lease templates (``kind == "lease"``) hold the options of the lease form (services/lease_doc.py).
"""

from __future__ import annotations

import calendar
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlmodel import Session, select

from app.models import Candidate, Letter, Property, PropertyKind, PropertyMember, Tenant, User
from app.services.charges import parse_amount
from app.services.formatting import euros
from app.timeutil import utcnow

KINDS = {
    "accept": "Accepter un dossier",
    "refuse": "Refuser un dossier",
    "notice": "Donner congé",
}
KIND_HINTS = {
    "accept": "Le candidat est retenu : la suite (signature, pièces à prévoir, paiement).",
    "refuse": "Un refus courtois, avec un motif neutre ou sans motif.",
    "notice": "Reprise, vente ou motif légitime ; fin d’un contrat de parking ; rappel de fin de bail.",
}
STATUSES = {"draft": "Brouillon", "sent": "Envoyé"}
TONES = (("warm", "Chaleureux"), ("sober", "Sobre"))
CLOSINGS = (("auto", "Selon le ton"), ("Bien à vous", "Bien à vous"), ("Bien cordialement", "Bien cordialement"),
            ("Cordialement", "Cordialement"), ("Belle journée à vous", "Belle journée à vous"))
# Placeholders of a text retouched by hand, replaced for each recipient.
PLACEHOLDERS = {"[prénom]": "first_name", "[nom]": "full_name", "[bien]": "property_name", "[adresse]": "address"}
# Options that belong to one recipient: not kept in a template.
PERSONAL_KEYS = {"start_date", "signing_date", "end_date", "beneficiary_name", "beneficiary_address", "price",
                 "acquired_on", "facts", "motive_detail", "conditions_detail"}
WEEKDAYS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
MONTHS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
          "novembre", "décembre")
# Lease template: lease form options that describe a tenant or one lease, not kept.
LEASE_TEMPLATE_SKIP = {"tenant_birth", "nationality", "occupation", "tenant_current_address", "marital", "fiscal_id",
                       "previous_rent", "previous_rent_date", "last_revision", "signed_at", "irl_quarter", "irl_value",
                       "mobility_reason", "mobility_months", "surety_blank", "surface", "lot", "tantiemes",
                       "tantiemes_total", "rooms", "description", "dpe_class", "energy_estimate", "energy_year"}


# ---------------------------------------------------------------------------------------------
# Dates


def add_months(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def long_date(day: date, weekday: bool = False) -> str:
    """« 1er décembre 2027 », with the weekday when asked (« mardi 25 novembre 2025 »)."""
    text = f"{'1er' if day.day == 1 else day.day} {MONTHS[day.month - 1]} {day.year}"
    return f"{WEEKDAYS[day.weekday()]} {text}" if weekday else text


def _fr(day: date | None) -> str:
    return day.strftime("%d/%m/%Y") if day else ""


# ---------------------------------------------------------------------------------------------
# Context: who writes, to whom, about what


@dataclass
class Context:
    landlord: User
    property_: Property | None = None
    tenant: Tenant | None = None
    candidate: Candidate | None = None
    guarantors: list = field(default_factory=list)
    cotenants: list[str] = field(default_factory=list)
    lease: dict = field(default_factory=dict)  # lease form options of the tenant
    terms: dict = field(default_factory=dict)  # rent, charges, deposit, start offered to a candidate
    today: date = field(default_factory=date.today)

    @property
    def standalone(self) -> bool:
        return self.property_ is not None and self.property_.kind in (PropertyKind.PARKING, PropertyKind.CELLAR)

    @property
    def kind_value(self) -> str:
        return getattr(self.property_.kind, "value", self.property_.kind) if self.property_ else ""

    @property
    def recipient_name(self) -> str:
        person = self.candidate or self.tenant
        return (person.name or "").strip() if person else ""

    @property
    def first_name(self) -> str:
        return self.recipient_name.split(" ")[0] if self.recipient_name else ""

    @property
    def email(self) -> str | None:
        person = self.candidate or self.tenant
        return person.email if person else None


def context(session: Session, landlord: User, letter: Letter, today: date | None = None) -> Context:
    from app.services import candidates as candidates_svc  # noqa: PLC0415
    from app.services import lease_doc  # noqa: PLC0415
    from app.services.cotenants import names as cotenant_names  # noqa: PLC0415

    ctx = Context(landlord=landlord, today=today or date.today())
    ctx.property_ = session.get(Property, letter.property_id) if letter.property_id else None
    ctx.tenant = session.get(Tenant, letter.tenant_id) if letter.tenant_id else None
    ctx.candidate = session.get(Candidate, letter.candidate_id) if letter.candidate_id else None
    if ctx.candidate is not None:
        ctx.guarantors = candidates_svc.guarantors_of(session, ctx.candidate.id)
        if ctx.candidate.tenant_id and ctx.tenant is None:
            ctx.tenant = session.get(Tenant, ctx.candidate.tenant_id)
    if ctx.property_ is not None:
        if ctx.tenant is not None:
            ctx.terms = {"rent_cents": ctx.tenant.rent_cents, "charges_cents": ctx.tenant.charges_cents,
                         "deposit_cents": ctx.tenant.deposit_cents, "lease_start": ctx.tenant.lease_start}
        else:
            ctx.terms = candidates_svc.lease_defaults(session, ctx.property_)
    if ctx.tenant is not None and ctx.property_ is not None:
        ctx.cotenants = [name for name in cotenant_names(session, ctx.tenant, ctx.today) if name != ctx.tenant.name]
        if not ctx.standalone:
            ctx.lease = lease_doc.load_options(ctx.property_, ctx.tenant)
    return ctx


def regime(ctx: Context) -> str:
    """How the lease can end: standalone (Code civil), mobility, student, furnished, unfurnished."""
    if ctx.standalone:
        return "standalone"
    duration = ctx.lease.get("duration", "")
    if duration == "mob":
        return "mobility"
    if duration == "9m":
        return "student"
    furnished = ctx.lease.get("furnished")
    if furnished is None and ctx.property_ is not None:
        furnished = bool(ctx.property_.is_furnished)
    return "furnished" if furnished else "unfurnished"


NOTICE_MONTHS = {"furnished": 3, "unfurnished": 6}


def lease_end(ctx: Context, on_or_after: date | None = None) -> date | None:
    """The first end of the lease (term, or renewal term) whose notice can still be given:
    6 months before for a home rented empty, 3 months furnished; the end of a bail mobilité or
    a student lease; for a parking, the day the notice of the contract runs out."""
    tenant = ctx.tenant
    if tenant is None:
        return None
    kind = regime(ctx)
    today = on_or_after or ctx.today
    if tenant.lease_end and kind in ("mobility", "student"):
        return tenant.lease_end
    start = tenant.lease_start
    if kind == "mobility":
        months = int(ctx.lease.get("mobility_months") or 10) if str(ctx.lease.get("mobility_months") or "").isdigit() else 10
        return add_months(start, months) - timedelta(days=1)
    if kind == "student":
        return add_months(start, 9) - timedelta(days=1)
    if kind == "standalone":
        return None
    years = 6 if ctx.lease.get("duration") == "6y" else 3 if kind == "unfurnished" else 1
    notice = NOTICE_MONTHS[kind]
    for period in range(1, 60):
        end = add_months(start, 12 * years * period) - timedelta(days=1)
        if add_months(end, -notice) >= today:
            return end
    return None


def deadline(ctx: Context, end: date) -> date | None:
    """The day the notice must be received at the latest (none for a parking: contract notice)."""
    kind = regime(ctx)
    return add_months(end, -NOTICE_MONTHS[kind]) if kind in NOTICE_MONTHS else None


# ---------------------------------------------------------------------------------------------
# Options: what can be ticked, by kind and situation


@dataclass(frozen=True)
class Opt:
    key: str
    label: str
    type: str  # choice, multi, flag, text, longtext, date, amount
    choices: tuple = ()
    default: object = None
    show: str | None = None  # « reason=sale,reprise »: shown only for these values
    hint: str | None = None
    limit: int = 300
    group: str = ""


def _closing_opts(warm_default: str = "warm") -> list[Opt]:
    return [
        Opt("tone", "Ton", "choice", TONES, warm_default, group="Style"),
        Opt("closing", "Formule de fin", "choice", CLOSINGS, "auto", group="Style"),
    ]


def _accept_opts(ctx: Context) -> list[Opt]:
    standalone = ctx.standalone
    guarantee = ctx.candidate.guarantee if ctx.candidate else None
    keys = ["id", "car_insurance"] if standalone else ["insurance", "id", "info_sheet"]
    if ctx.guarantors:
        keys.append("surety")
    if guarantee == "visale":
        keys.append("visale")
    keys.append("rib")
    bring = [(key, BRING[key][0], key in BRING_DEFAULT) for key in keys]
    places = (("home", "au logement"), ("mine", "chez moi"), ("remote", "à distance (signature électronique)")) \
        if not standalone else (("home", "sur place"), ("mine", "chez moi"))
    after = [("energy", "ouvrir l’électricité à son nom", True), ("inspection", "état des lieux puis remise des clés", True)] \
        if not standalone else [("keys", "remise des clés, badges et télécommandes", True)]
    return [
        *_closing_opts(),
        Opt("show_terms", "Rappeler loyer, charges et dépôt", "flag", default=True, group="La location"),
        Opt("start_date", "Début du bail", "date", default=(ctx.terms.get("lease_start") or None), group="La location"),
        Opt("signing", "Signature du bail", "choice",
            (("ask", "Je demande ses disponibilités"), ("propose", "Je propose une date")), "ask", group="La signature"),
        Opt("signing_date", "Date proposée", "date", show="signing=propose", group="La signature"),
        Opt("signing_time", "Heure", "choice", (("", "—"), ("9 h", "9 h"), ("10 h", "10 h"), ("14 h", "14 h"),
                                                 ("17 h", "17 h"), ("18 h", "18 h"), ("19 h", "19 h")), "18 h",
            show="signing=propose", group="La signature"),
        Opt("signing_place", "Lieu", "choice", places, "home", group="La signature"),
        Opt("draft_lease", "J’envoie le projet de bail avant, pour relecture", "flag", default=True, group="La signature"),
        Opt("payment", "Dépôt et premier loyer", "choice",
            (("before", "par virement avant la signature"), ("on_day", "le jour de la signature"), ("none", "ne pas en parler")),
            "before", group="La signature"),
        Opt("bring", "À prévoir pour la signature", "multi", tuple((key, label) for key, label, _ in bring),
            [key for key, _, on in bring if on], group="La signature"),
        Opt("after", "Ensuite", "multi", tuple((key, label) for key, label, _ in after),
            [key for key, _, on in after if on], group="La signature"),
        Opt("reply_within", "Réponse attendue sous", "choice", (("", "pas de délai"), ("48 heures", "48 heures"),
                                                                 ("3 jours", "3 jours"), ("une semaine", "une semaine")),
            "3 jours", group="Réponse"),
        Opt("firm", "Préciser que, sans réponse, je proposerai le bien à quelqu’un d’autre", "flag", default=False,
            show="reply_within=48 heures,3 jours,une semaine", group="Réponse"),
        Opt("call", "Inviter à m’appeler pour toute question", "flag", default=True, group="Réponse"),
        Opt("personal", "Un mot personnel (facultatif)", "longtext", limit=600, group="Réponse"),
    ]


# What to bring to the signing: (checkbox label, words of the e-mail).
BRING = {
    "insurance": ("attestation d’assurance habitation", "votre attestation d’assurance habitation, à votre nom, valable à partir du début du bail"),
    "id": ("pièce d’identité", "une pièce d’identité"),
    "car_insurance": ("attestation d’assurance du véhicule", "l’attestation d’assurance de votre véhicule"),
    "info_sheet": ("fiche de renseignements remplie", "la fiche de renseignements, remplie et signée"),
    "surety": ("acte de cautionnement signé par le garant", "l’acte de cautionnement signé à la main par votre garant (l’original)"),
    "visale": ("visa Visale certifié", "votre visa Visale certifié"),
    "rib": ("RIB", "un RIB"),
}
BRING_DEFAULT = {"insurance", "id", "surety", "visale"}

REFUSE_REASONS = (
    ("other", "j’ai retenu un autre dossier"),
    ("rented", "le bien n’est plus disponible"),
    ("incomplete", "le dossier est resté incomplet"),
    ("balance", "loyer trop élevé par rapport aux revenus"),
    ("none", "sans motif"),
)


def _refuse_opts(ctx: Context) -> list[Opt]:
    candidate = ctx.candidate
    visited = bool(candidate and (candidate.status in ("visited", "file") or
                                  (candidate.visit_at and candidate.visit_at <= datetime.now())))
    thanks = (("visit", "pour la visite"), ("file", "pour le dossier"))
    return [
        *_closing_opts(),
        Opt("reason", "Motif", "choice", REFUSE_REASONS, "other", group="Motif",
            hint="Uniquement des motifs neutres : un refus ne peut jamais reposer sur l’origine, le sexe, la situation "
                 "de famille, l’âge, l’état de santé, le handicap… (article 1er de la loi du 6 juillet 1989)."),
        Opt("thanks", "Remercier", "multi", thanks, ["visit", "file"] if visited else ["file"], group="Le message"),
        Opt("after", "Ajouter", "multi", (
            ("wish", "souhait de trouver vite un logement"),
            ("keep", "proposer de le recontacter si un autre bien se libère"),
            ("visale", "conseil : la garantie Visale, gratuite, renforce un dossier"),
            ("data", "ses informations seront effacées sous trois mois"),
        ), ["wish", "data", "visale"], group="Le message",
            hint="Le conseil Visale n’apparaît qu’avec le motif « loyer trop élevé »."),
        Opt("personal", "Un mot personnel (facultatif)", "longtext", limit=600, group="Le message"),
    ]


BENEFICIARIES = (
    ("self", "moi-même"), ("spouse", "mon conjoint"), ("pacs", "mon partenaire de PACS"),
    ("partner", "mon concubin (depuis au moins un an)"), ("parent", "mon père ou ma mère"),
    ("child", "mon enfant"), ("in_law_parent", "un parent de mon conjoint"), ("in_law_child", "un enfant de mon conjoint"),
)
RELATIONS = {"spouse": "mon conjoint", "pacs": "mon partenaire de PACS", "partner": "mon concubin",
             "parent": "mon ascendant", "child": "mon descendant", "in_law_parent": "ascendant de mon conjoint",
             "in_law_child": "descendant de mon conjoint"}
MOTIVES = {
    "region": "un retour dans la région",
    "work": "un rapprochement de son lieu de travail",
    "studies": "la poursuite d’études à proximité",
    "retirement": "le départ à la retraite",
    "separation": "une séparation",
    "family": "un logement plus adapté à la famille",
}
GROUNDS = {
    "late": "des retards de paiement du loyer répétés",
    "unpaid": "des loyers restés impayés",
    "insurance": "l’absence d’attestation d’assurance habitation malgré mes demandes",
    "neighbours": "des troubles de voisinage répétés",
    "damage": "des dégradations du logement",
    "sublet": "une sous-location sans mon accord écrit",
}
SALE_CONDITIONS = {
    "cash": "prix payable comptant le jour de la signature de l’acte authentique",
    "notary": "frais d’acte à la charge de l’acquéreur",
    "no_agency": "vente sans commission d’agence",
}


def _notice_opts(ctx: Context) -> list[Opt]:
    kind = regime(ctx)
    end = lease_end(ctx)
    common_mail = [
        Opt("delivery", "Remise de la lettre", "choice", (
            ("lrar", "recommandé avec accusé de réception"), ("bailiff", "par commissaire de justice"),
            ("hand", "en main propre contre émargement")), "lrar", group="Envoi"),
    ]
    personal = Opt("personal", "Un mot personnel dans l’e-mail (facultatif)", "longtext", limit=600, group="L’e-mail")
    if kind == "standalone":
        return [
            *_closing_opts("sober"),
            Opt("notice_months", "Préavis prévu au contrat", "choice", (("1", "un mois"), ("2", "deux mois"), ("3", "trois mois")),
                "1", group="Fin du contrat"),
            Opt("end_date", "Fin de la location", "date", default=add_months(ctx.today, 1), group="Fin du contrat"),
            Opt("motive_detail", "Raison, si vous souhaitez la donner (facultatif)", "longtext", limit=600, group="Fin du contrat"),
            *common_mail,
            Opt("mail", "Dans l’e-mail", "multi", (("thank", "remercier pour la location"), ("keys", "rappeler de rendre clés et badges"),
                                                    ("call", "proposer d’en parler")), ["thank", "keys", "call"], group="L’e-mail"),
            personal,
        ]
    if kind in ("mobility", "student"):
        return [
            *_closing_opts(),
            Opt("end_date", "Fin du bail", "date", default=end, group="Fin du bail"),
            Opt("mail", "Dans l’e-mail", "multi", (("exit", "proposer de fixer l’état des lieux de sortie"),
                                                    ("deposit", "rappeler le délai de restitution du dépôt"),
                                                    ("thank", "remercier pour la location"), ("call", "proposer d’en parler")),
                ["exit", "deposit", "thank", "call"], group="L’e-mail"),
            personal,
        ]
    sale_hint = ("La lettre vaut offre de vente au locataire, valable les deux premiers mois du préavis."
                 if kind == "unfurnished" else "Location meublée : pas de droit de préemption du locataire.")
    return [
        *_closing_opts(),
        Opt("reason", "Motif du congé", "choice", (("reprise", "reprise pour habiter"), ("sale", "vente du logement"),
                                                   ("legitimate", "motif légitime et sérieux")), "reprise", group="Motif"),
        Opt("end_date", "Fin du bail", "date", default=end, group="Motif",
            hint=f"Le congé doit être reçu au moins {NOTICE_MONTHS[kind]} mois avant cette date."),
        Opt("beneficiary", "Le logement sera habité par", "choice", BENEFICIARIES, "self", show="reason=reprise", group="Reprise"),
        Opt("beneficiary_name", "Nom du bénéficiaire", "text", limit=150, show="reason=reprise", group="Reprise"),
        Opt("beneficiary_address", "Son adresse actuelle", "text", limit=300, show="reason=reprise", group="Reprise"),
        Opt("motive", "Raison de la reprise", "multi", tuple(MOTIVES.items()), [], show="reason=reprise", group="Reprise",
            hint="Le bailleur doit pouvoir justifier du caractère réel et sérieux de la reprise."),
        Opt("motive_detail", "Précisions (facultatif)", "longtext", limit=600, show="reason=reprise", group="Reprise"),
        Opt("price", "Prix de vente", "amount", show="reason=sale", group="Vente", hint=sale_hint),
        Opt("conditions", "Conditions", "multi", tuple(SALE_CONDITIONS.items()), ["cash", "notary"], show="reason=sale", group="Vente"),
        Opt("conditions_detail", "Autres conditions (facultatif)", "longtext", limit=600, show="reason=sale", group="Vente"),
        Opt("grounds", "Manquements", "multi", tuple(GROUNDS.items()), [], show="reason=legitimate", group="Motif légitime"),
        Opt("facts", "Les faits, avec leurs dates (relances, courriers…)", "longtext", limit=1500, show="reason=legitimate",
            group="Motif légitime"),
        *common_mail,
        Opt("notice_info", "Joindre la notice d’information sur les obligations du bailleur et les recours du locataire",
            "flag", default=True, show="reason=reprise,sale", group="Envoi",
            hint="Notice prévue par l’arrêté du 13 décembre 2017, à joindre au congé pour vente ou pour reprise."),
        Opt("protected", "Le locataire a plus de 65 ans et des ressources modestes", "choice",
            (("no", "non"), ("yes", "oui"), ("unknown", "je ne sais pas")), "no", group="Vérifications"),
        Opt("bought_occupied", "J’ai acheté le logement déjà loué", "flag", default=False, group="Vérifications"),
        Opt("acquired_on", "Date d’achat", "date", show="bought_occupied=1", group="Vérifications"),
        Opt("mail", "Dans l’e-mail", "multi", (
            ("thank", "remercier pour la location"), ("help", "proposer une attestation de bon paiement"),
            ("early", "il peut partir plus tôt et ne paiera que jusqu’à son départ"),
            ("exit", "proposer de fixer l’état des lieux de sortie"), ("call", "proposer d’en parler")),
            ["thank", "help", "early", "exit", "call"], group="L’e-mail"),
        personal,
    ]


def opts(kind: str, ctx: Context) -> list[Opt]:
    return {"accept": _accept_opts, "refuse": _refuse_opts, "notice": _notice_opts}[kind](ctx)


def groups(kind: str, ctx: Context) -> list[tuple[str, list[Opt]]]:
    result: list[tuple[str, list[Opt]]] = []
    for opt in opts(kind, ctx):
        if result and result[-1][0] == opt.group:
            result[-1][1].append(opt)
        else:
            result.append((opt.group, [opt]))
    return result


def stored(letter: Letter) -> dict:
    try:
        value = json.loads(letter.options or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _date_value(value) -> date | None:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def values(letter: Letter, ctx: Context) -> dict:
    """The options of a letter: its saved values over the defaults of its situation."""
    saved = stored(letter)
    result = {}
    for opt in opts(letter.kind, ctx):
        value = saved.get(opt.key, opt.default)
        if opt.type == "date":
            value = _date_value(value) or _date_value(opt.default)
        elif opt.type == "multi":
            known = {key for key, _ in opt.choices}
            value = [item for item in (value if isinstance(value, list) else []) if item in known]
        elif opt.type == "choice":
            known = [key for key, _ in opt.choices]
            value = value if value in known else opt.default
        elif opt.type == "flag":
            value = bool(value)
        elif opt.type == "amount":
            value = value if isinstance(value, int) else None
        else:
            value = str(value or "")
        result[opt.key] = value
    return result


def parse(kind: str, ctx: Context, form) -> dict:
    """The options typed or ticked in the editor form."""
    result: dict = {}
    for opt in opts(kind, ctx):
        if opt.type == "multi":
            chosen = form.getlist(opt.key) if hasattr(form, "getlist") else form.get(opt.key, [])
            known = [key for key, _ in opt.choices]
            result[opt.key] = [key for key in known if key in chosen]
        elif opt.type == "flag":
            result[opt.key] = bool(form.get(opt.key))
        elif opt.type == "date":
            raw = str(form.get(opt.key, "")).strip()
            if raw and _date_value(raw) is None:
                raise ValueError(f"{opt.label} : date invalide.")
            result[opt.key] = raw or None
        elif opt.type == "amount":
            raw = str(form.get(opt.key, "")).strip()
            result[opt.key] = parse_amount(raw, opt.label.lower()) if raw else None
        elif opt.type == "choice":
            value = str(form.get(opt.key, opt.default or ""))
            if value not in [key for key, _ in opt.choices]:
                raise ValueError(f"{opt.label} : choix inconnu.")
            result[opt.key] = value
        else:
            result[opt.key] = str(form.get(opt.key, "")).strip()[:opt.limit]
    return result


# ---------------------------------------------------------------------------------------------
# Text


@dataclass
class Output:
    subject: str
    body: str
    letter_title: str | None = None
    letter: list[str] = field(default_factory=list)  # paragraphs of the formal letter (PDF)
    hand_receipt: bool = False
    attachments: list[str] = field(default_factory=list)  # what to add by hand (notice…)


def _place(ctx: Context) -> str:
    """« mon appartement « Studio » », « ma place de parking « P12 » »…"""
    from app.services.candidate_docs import place  # noqa: PLC0415

    return place(ctx.property_) if ctx.property_ else "mon logement"


def _what(ctx: Context) -> str:
    kind = ctx.kind_value
    return {"parking": "l’emplacement de stationnement", "cellar": "la cave", "house": "la maison"}.get(kind, "le logement")


def _address(ctx: Context) -> str:
    from app.services.rent_mail import premises_line  # noqa: PLC0415

    return premises_line(ctx.property_) if ctx.property_ else ""


def _greeting(ctx: Context, values_: dict) -> str:
    name = ctx.first_name if values_.get("tone") == "warm" else ctx.recipient_name
    return f"Bonjour {name}," if name else "Bonjour,"


def _signature(ctx: Context, values_: dict) -> str:
    from app.services.identity import display_name, gmail_address  # noqa: PLC0415

    closing = values_.get("closing") or "auto"
    if closing == "auto":
        closing = "Bien à vous" if values_.get("tone") == "warm" else "Bien cordialement"
    landlord = ctx.landlord
    lines = [f"{closing},", "", display_name(landlord, ctx.property_)]
    if landlord.phone:
        lines.append(f"Tél. {landlord.phone}")
    email = landlord.email or gmail_address(landlord)
    if email:
        lines.append(email)
    return "\n".join(lines)


def _join(items: list[str]) -> str:
    items = [item for item in items if item]
    if len(items) < 2:
        return "".join(items)
    return ", ".join(items[:-1]) + " et " + items[-1]


def _accept(ctx: Context, v: dict) -> Output:
    warm = v["tone"] == "warm"
    place, standalone = _place(ctx), ctx.standalone
    what = "la place" if ctx.kind_value == "parking" else "la cave" if ctx.kind_value == "cellar" else "le logement"
    visited = ctx.candidate is not None and ctx.candidate.visit_at is not None and ctx.candidate.visit_at <= datetime.now()
    paragraphs = []
    if warm:
        paragraphs.append(f"Bonne nouvelle : après avoir étudié les dossiers, j’ai le plaisir de vous annoncer que "
                          f"votre candidature est retenue pour {place}.")
        if visited:
            paragraphs[-1] += " Merci encore pour la visite et pour votre dossier, clair et complet."
    else:
        paragraphs.append(f"J’ai le plaisir de vous informer que votre candidature pour {place} est retenue.")
    terms = ctx.terms
    if v["show_terms"] and terms.get("rent_cents"):
        rent, charges, deposit = terms.get("rent_cents") or 0, terms.get("charges_cents") or 0, terms.get("deposit_cents") or 0
        text = f"Pour rappel, le loyer est de {euros(rent)} € hors charges"
        text += (f", plus {euros(charges)} € de charges, soit {euros(rent + charges)} € par mois" if charges else " par mois")
        text += f" ; le dépôt de garantie est de {euros(deposit)} €." if deposit else "."
        if v["start_date"]:
            text += f" Le bail commencerait le {long_date(v['start_date'])}."
        paragraphs.append(text)
    elif v["start_date"]:
        paragraphs.append(f"Le bail commencerait le {long_date(v['start_date'])}.")
    places = {"home": "au logement" if not standalone else "sur place", "mine": "chez moi",
              "remote": "à distance, par signature électronique"}
    where = places.get(v["signing_place"], "")
    if v["signing"] == "propose" and v["signing_date"]:
        when = long_date(v["signing_date"], weekday=True) + (f" à {v['signing_time']}" if v["signing_time"] else "")
        text = f"Je vous propose de signer le bail le {when}, {where}. Cela vous convient-il ?"
    else:
        text = (f"Pour la signature du bail ({where}), pouvez-vous m’indiquer vos disponibilités "
                "dans les prochains jours ?")
    if v["draft_lease"]:
        text += " Je vous enverrai d’ici là le projet de bail, pour que vous puissiez le relire tranquillement."
    paragraphs.append(text)
    bring = [BRING[key][1] for key in v["bring"] if key in BRING]
    if bring:
        paragraphs.append("Pour ce jour-là, merci de prévoir :\n" + "\n".join(f"- {item}" for item in bring))
    deposit = terms.get("deposit_cents") or 0
    first = "le dépôt de garantie et le premier loyer" if deposit else "le premier loyer"
    if v["payment"] == "before":
        paragraphs.append(f"{first[0].upper()}{first[1:]} sont à régler par virement avant la signature ; "
                          "je vous transmettrai mes coordonnées bancaires." if deposit else
                          "Le premier loyer est à régler par virement avant la signature ; je vous transmettrai mes coordonnées bancaires.")
    elif v["payment"] == "on_day":
        paragraphs.append(f"{first[0].upper()}{first[1:]} {'sont' if deposit else 'est'} à régler le jour de la signature.")
    after = []
    if "inspection" in v["after"]:
        after.append("Nous ferons l’état des lieux d’entrée dans la foulée, puis je vous remettrai les clés.")
    if "keys" in v["after"]:
        after.append("Je vous remettrai alors les clés, badges et télécommandes.")
    if "energy" in v["after"]:
        start = f" à partir du {long_date(v['start_date'])}" if v["start_date"] else ""
        after.append(f"Pensez à ouvrir un contrat d’électricité à votre nom{start}, avec le relevé des compteurs du jour de l’entrée.")
    if after:
        paragraphs.append(" ".join(after))
    reply = []
    if v["reply_within"]:
        reply.append(f"Pouvez-vous me confirmer votre accord d’ici {v['reply_within']} ?")
        if v["firm"]:
            reply.append(f"Sans réponse de votre part dans ce délai, je proposerai {what} à une autre personne.")
    if v["call"]:
        reply.append("N’hésitez pas à m’appeler si vous avez la moindre question." if warm
                     else "Je reste à votre disposition pour toute question.")
    if reply:
        paragraphs.append(" ".join(reply))
    if v["personal"]:
        paragraphs.append(v["personal"])
    if warm:
        paragraphs.append("Au plaisir de vous accueillir !")
    name = ctx.property_.name if ctx.property_ else ""
    subject = f"Votre candidature est retenue — {name}" if warm else f"Votre dossier de location — {name}"
    return Output(subject, _compose(ctx, v, paragraphs))


def _refuse(ctx: Context, v: dict) -> Output:
    warm = v["tone"] == "warm"
    place = _place(ctx)
    paragraphs = []
    thanks = v["thanks"]
    if "visit" in thanks and "file" in thanks:
        paragraphs.append(f"Merci pour l’intérêt que vous avez porté à {place}, pour le temps pris pour la visite et pour votre dossier.")
    elif "visit" in thanks:
        paragraphs.append(f"Merci pour l’intérêt que vous avez porté à {place} et pour le temps pris pour la visite.")
    elif "file" in thanks:
        paragraphs.append(f"Merci pour l’intérêt que vous avez porté à {place} et pour votre dossier.")
    reason = {
        "other": "J’ai reçu plusieurs candidatures et j’ai finalement retenu un autre dossier.",
        "rented": {"parking": "La place n’est malheureusement plus disponible : elle vient d’être louée.",
                   "cellar": "La cave n’est malheureusement plus disponible : elle vient d’être louée.",
                   "house": "La maison n’est malheureusement plus disponible : elle vient d’être louée."}.get(
                       ctx.kind_value, "Le logement n’est malheureusement plus disponible : il vient d’être loué."),
        "incomplete": "Faute d’avoir pu réunir à temps toutes les pièces du dossier, je ne peux pas donner suite à votre candidature.",
        "balance": "Après étude, le montant du loyer me paraît trop lourd au regard des ressources indiquées dans votre dossier ; "
                   "je ne peux donc pas donner une suite favorable à votre candidature.",
        "none": "Je ne suis malheureusement pas en mesure de donner une suite favorable à votre candidature.",
    }[v["reason"]]
    paragraphs.append(reason + (" Je sais que ce n’est pas la réponse que vous espériez." if warm else ""))
    extra = []
    if "visale" in v["after"] and v["reason"] == "balance":
        extra.append("Un conseil si cela peut vous aider : la garantie Visale d’Action Logement, gratuite, rassure "
                     "beaucoup de propriétaires et renforce un dossier (visale.fr).")
    if "keep" in v["after"]:
        extra.append("Si un autre de mes biens se libère prochainement, puis-je revenir vers vous ?")
    if "data" in v["after"]:
        extra.append("Je ne conserve aucun de vos documents, et vos coordonnées seront effacées d’ici trois mois.")
    if extra:
        paragraphs.append(" ".join(extra))
    if v["personal"]:
        paragraphs.append(v["personal"])
    if "wish" in v["after"]:
        paragraphs.append("Je vous souhaite sincèrement de trouver très vite le logement qui vous convient."
                          if warm else "Je vous souhaite de trouver rapidement un logement.")
    name = ctx.property_.name if ctx.property_ else ""
    return Output(f"Votre candidature — {name}", _compose(ctx, v, paragraphs))


def _relation_phrase(v: dict) -> str:
    who = v["beneficiary"]
    name = v["beneficiary_name"]
    if who == "self":
        return "pour l’habiter moi-même à titre de résidence principale"
    label = dict(BENEFICIARIES)[who]
    return f"pour qu’il soit habité, à titre de résidence principale, par {name or '…'}, {label}"


def _notice(ctx: Context, v: dict) -> Output:
    """The formal letter (PDF paragraphs) and the e-mail that announces it."""
    kind = regime(ctx)
    warm = v["tone"] == "warm"
    tenant = ctx.tenant
    end = v.get("end_date")
    end_text = long_date(end) if end else "…"
    address = _address(ctx)
    start = long_date(tenant.lease_start) if tenant and tenant.lease_start else "…"
    mail = v.get("mail", [])
    paragraphs: list[str] = []
    letter: list[str] = []
    attachments: list[str] = []
    name = ctx.property_.name if ctx.property_ else ""
    if kind in ("mobility", "student"):
        what = "bail mobilité" if kind == "mobility" else "bail étudiant de neuf mois"
        paragraphs.append(f"Comme prévu à votre {what}, signé pour {_what(ctx)} au {address}, votre location prendra fin "
                          f"le {end_text}. Ce bail n’est pas reconduit : il s’arrête de lui-même à cette date, sans autre formalité.")
        if "exit" in mail:
            paragraphs.append("Pouvez-vous me dire quel jour vous arrangerait pour l’état des lieux de sortie et la remise des clés, "
                              "dans les derniers jours de la location ?")
        if "deposit" in mail and tenant is not None and tenant.deposit_cents:
            paragraphs.append(_deposit_sentence(tenant))
        _mail_end(paragraphs, mail, warm, v, kind)
        return Output(f"Fin de votre bail le {_fr(end)} — {name}", _compose(ctx, v, paragraphs))
    if kind == "standalone":
        months = {"1": "un mois", "2": "deux mois", "3": "trois mois"}[v["notice_months"]]
        letter.append(f"Par la présente, je mets fin au contrat de location de {_what(ctx)} situé{'e' if ctx.kind_value == 'cellar' else ''} "
                      f"{address}, conclu le {start}, en respectant le préavis de {months} prévu au contrat. "
                      f"La location prendra fin le {end_text}.")
        if v["motive_detail"]:
            letter.append(v["motive_detail"])
        letter.append("Je vous remercie de libérer les lieux à cette date et de me remettre l’ensemble des clés, badges et "
                      "télécommandes qui vous ont été confiés.")
        paragraphs.append(f"Je vous écris pour vous prévenir que je mets fin à la location de {_what(ctx)} ({address}) : "
                          f"en respectant le préavis de {months} prévu au contrat, elle prendra fin le {end_text}. "
                          + _delivery_sentence(v["delivery"]))
        if v["motive_detail"]:
            paragraphs.append(v["motive_detail"])
        if "keys" in mail:
            paragraphs.append("Pensez à me rendre les clés, badges et télécommandes à cette date ; nous conviendrons ensemble du moment.")
        _mail_end(paragraphs, mail, warm, v, kind)
        title = f"Fin du contrat de location de {_what(ctx)}"
        return Output(f"Fin de la location — {name}", _compose(ctx, v, paragraphs), title, letter,
                      hand_receipt=v["delivery"] == "hand")
    article = "15" if kind == "unfurnished" else "25-8"
    reason = v["reason"]
    basis = f"conformément à l’article {article} de la loi n° 89-462 du 6 juillet 1989"
    letter.append(f"Par la présente, {basis}, je vous donne congé du logement que vous louez au {address}, en vertu du "
                  f"bail conclu le {start}, pour le terme du bail fixé au {end_text}.")
    if reason == "reprise":
        text = f"Ce congé est motivé par ma décision de reprendre le logement {_relation_phrase(v)}"
        if v["beneficiary"] != "self" and v["beneficiary_address"]:
            text += f", demeurant actuellement {v['beneficiary_address']}"
        text += "."
        motives = [MOTIVES[key] for key in v["motive"]]
        if motives:
            text += f" Cette reprise s’explique par {_join(motives)}."
        letter.append(text)
        if v["motive_detail"]:
            letter.append(v["motive_detail"])
    elif reason == "sale":
        price = v["price"]
        text = "Ce congé est motivé par ma décision de vendre le logement."
        if kind == "unfurnished":
            from app.services.lease_doc import euros_in_words  # noqa: PLC0415

            conditions = [SALE_CONDITIONS[key] for key in v["conditions"]]
            if v["conditions_detail"]:
                conditions.append(v["conditions_detail"])
            text += (" Vous bénéficiez d’un droit de préemption : la présente lettre vaut offre de vente à votre profit, "
                     f"au prix de {euros(price) + ' €' if price else '… €'}"
                     + (f" ({euros_in_words(price)})" if price else "")
                     + (f", aux conditions suivantes : {' ; '.join(conditions)}" if conditions else "") + ". "
                     "Cette offre est valable pendant les deux premiers mois du délai de préavis. Si vous l’acceptez, "
                     "vous disposerez d’un délai de deux mois à compter de l’envoi de votre réponse pour réaliser la vente, "
                     "porté à quatre mois si vous recourez à un prêt.")
        letter.append(text)
    else:
        grounds = [GROUNDS[key] for key in v["grounds"]]
        letter.append("Ce congé est fondé sur un motif légitime et sérieux : "
                      + (_join(grounds) if grounds else "…") + ".")
        if v["facts"]:
            letter.append(v["facts"])
    letter.append(f"Vous devrez avoir libéré les lieux au plus tard le {end_text}. Pendant le préavis, vous pouvez quitter "
                  "le logement plus tôt : vous ne serez alors redevable du loyer et des charges que pour le temps où vous "
                  "l’aurez réellement occupé.")
    letter.append("Nous conviendrons ensemble d’une date pour l’état des lieux de sortie et la remise des clés. "
                  + (_deposit_sentence(tenant) if tenant is not None and tenant.deposit_cents else ""))
    if v.get("notice_info") and reason in ("reprise", "sale"):
        letter.append("Vous trouverez jointe à ce courrier la notice d’information relative aux obligations du bailleur et "
                      "aux voies de recours et d’indemnisation du locataire.")
        attachments.append("la notice d’information (arrêté du 13 décembre 2017)")
    # The e-mail: the news first, humanly, then what happens next.
    who = {"self": "pour y habiter", "spouse": "pour que mon conjoint s’y installe", "pacs": "pour que mon partenaire s’y installe",
           "partner": "pour que mon compagnon ou ma compagne s’y installe", "parent": "pour y loger un de mes parents",
           "child": "pour y loger mon enfant", "in_law_parent": "pour y loger un parent de mon conjoint",
           "in_law_child": "pour y loger un enfant de mon conjoint"}
    if reason == "reprise":
        news = f"j’ai pris la décision de reprendre le logement {who.get(v['beneficiary'], '')} à la fin de votre bail, le {end_text}"
    elif reason == "sale":
        news = f"j’ai pris la décision de vendre le logement à la fin de votre bail, le {end_text}"
    else:
        news = f"je mets fin à votre bail à son terme, le {end_text}"
    if warm and reason != "legitimate":
        paragraphs.append(f"Je tenais à vous l’annoncer moi-même, avant le courrier officiel : {news}.")
    else:
        paragraphs.append(f"Je vous informe que {news}.")
    paragraphs[-1] += " " + _delivery_sentence(v["delivery"])
    if reason == "sale" and kind == "unfurnished":
        paragraphs.append("Ce courrier vaut aussi offre de vente : si l’achat du logement vous intéresse, vous êtes prioritaire "
                          "pendant les deux premiers mois du préavis.")
    if reason == "legitimate":
        grounds = [GROUNDS[key] for key in v["grounds"]]
        if grounds:
            paragraphs.append(f"Cette décision fait suite à {_join(grounds)}, dont nous avons déjà parlé.")
    elif warm:
        paragraphs.append("Je sais que ce n’est jamais une nouvelle agréable. Cette décision n’a rien à voir avec vous : "
                          "elle tient à ma situation.")
    if "early" in mail:
        paragraphs.append("Si vous trouvez un logement avant cette date, vous pourrez partir plus tôt : vous ne paierez "
                          "le loyer et les charges que jusqu’à votre départ.")
    if "help" in mail and reason != "legitimate":
        paragraphs.append("Pour faciliter vos recherches, je peux vous fournir une attestation de bon paiement des loyers : "
                          "il suffit de me la demander.")
    if "exit" in mail:
        paragraphs.append("Nous fixerons ensemble, le moment venu, la date de l’état des lieux de sortie et de la remise des clés.")
    _mail_end(paragraphs, mail, warm, v, kind, reason)
    title = {"reprise": "Congé pour reprise", "sale": "Congé pour vente", "legitimate": "Congé pour motif légitime et sérieux"}[reason]
    return Output(f"{title} — {name}", _compose(ctx, v, paragraphs), title, letter,
                  hand_receipt=v["delivery"] == "hand", attachments=attachments)


def _deposit_sentence(tenant: Tenant) -> str:
    return (f"Le dépôt de garantie de {euros(tenant.deposit_cents)} € vous sera restitué dans un délai d’un mois à compter "
            "de la remise des clés si l’état des lieux de sortie est conforme à celui d’entrée, de deux mois dans le cas "
            "contraire, déduction faite des sommes restant dues le cas échéant.")


def _delivery_sentence(delivery: str) -> str:
    return {"lrar": "Vous recevrez dans les prochains jours le courrier officiel, en recommandé avec accusé de réception.",
            "bailiff": "Le courrier officiel vous sera remis par un commissaire de justice.",
            "hand": "Je vous remettrai le courrier officiel en main propre, contre signature."}[delivery]


def _mail_end(paragraphs: list[str], mail: list[str], warm: bool, v: dict, kind: str, reason: str = "") -> None:
    if "thank" in mail and reason != "legitimate":
        paragraphs.append("Merci pour le soin que vous avez apporté au logement et pour la qualité de nos échanges."
                          if kind not in ("standalone",) else "Merci pour cette location sans souci.")
    if v.get("personal"):
        paragraphs.append(v["personal"])
    if "call" in mail:
        paragraphs.append("Je reste disponible pour en parler, par téléphone ou de vive voix, si vous le souhaitez."
                          if warm else "Je reste à votre disposition pour toute question.")


def _compose(ctx: Context, v: dict, paragraphs: list[str]) -> str:
    return "\n\n".join([_greeting(ctx, v), *paragraphs, _signature(ctx, v)])


def generate(letter: Letter, ctx: Context, values_: dict | None = None) -> Output:
    v = values_ if values_ is not None else values(letter, ctx)
    output = {"accept": _accept, "refuse": _refuse, "notice": _notice}[letter.kind](ctx, v)
    if letter.subject:
        output.subject = fill(letter.subject, ctx, v)
    if letter.body:
        output.body = fill(letter.body, ctx, v)
    return output


# ---------------------------------------------------------------------------------------------
# Placeholders of hand-retouched texts


def _placeholder_values(ctx: Context, v: dict) -> dict[str, str]:
    return {"first_name": ctx.first_name, "full_name": ctx.recipient_name,
            "property_name": ctx.property_.name if ctx.property_ else "", "address": _address(ctx)}


def fill(text: str, ctx: Context, v: dict) -> str:
    known = _placeholder_values(ctx, v)
    for placeholder, key in PLACEHOLDERS.items():
        if known[key]:
            text = text.replace(placeholder, known[key])
    return text


def generalize(text: str, ctx: Context) -> str:
    """The reverse of ``fill`` (longest values first), for a text kept in a template."""
    known = _placeholder_values(ctx, {})
    pairs = sorted(((known[key], placeholder) for placeholder, key in PLACEHOLDERS.items() if known[key]),
                   key=lambda pair: -len(pair[0]))
    for value, placeholder in pairs:
        text = re.sub(rf"(?<!\w){re.escape(value)}(?!\w)", placeholder, text)
    return text


# ---------------------------------------------------------------------------------------------
# Checks shown next to the options


def checks(letter: Letter, ctx: Context, v: dict) -> list[tuple[str, str]]:
    """(level « error », « warning » or « info », text)."""
    result: list[tuple[str, str]] = []
    if letter.is_template:
        return result
    if ctx.candidate is None and ctx.tenant is None:
        result.append(("warning", "Choisissez le destinataire."))
        return result
    if not ctx.email:
        result.append(("warning", f"{ctx.recipient_name} n’a pas d’adresse e-mail : copiez le texte ou imprimez-le."))
    if letter.kind == "refuse":
        result.append(("info", "Un refus ne doit jamais reposer sur un motif discriminatoire : origine, sexe, situation de "
                               "famille, grossesse, apparence, nom, lieu de résidence, état de santé, handicap, âge, "
                               "opinions… Les motifs proposés ici sont neutres."))
    if letter.kind != "notice":
        return result
    kind = regime(ctx)
    end = v.get("end_date")
    if kind == "mobility":
        result.append(("info", "Un bail mobilité ne peut pas être résilié par le bailleur avant son terme et n’est jamais "
                               "reconduit : ce message rappelle simplement la date de fin."))
        return result
    if kind == "student":
        result.append(("info", "Le bail étudiant de neuf mois prend fin de lui-même à son terme : ce message rappelle la date "
                               "de fin, aucun congé n’est nécessaire."))
        return result
    if kind == "standalone":
        result.append(("info", "Contrat du Code civil : le préavis est celui prévu au contrat. Envoyez la lettre en "
                               "recommandé avec accusé de réception ou remettez-la contre signature."))
        return result
    due = deadline(ctx, end) if end else None
    if end and due:
        if due < ctx.today:
            nxt = lease_end(ctx)
            result.append(("error", f"Trop tard pour un congé au {_fr(end)} : il devait être reçu au plus tard le {_fr(due)}."
                                    + (f" Prochaine échéance possible : {_fr(nxt)}." if nxt else "")))
        else:
            left = (due - ctx.today).days
            result.append(("warning" if left < 21 else "info",
                           f"Le congé doit être reçu par le locataire au plus tard le {_fr(due)} "
                           f"({NOTICE_MONTHS[kind]} mois avant la fin du bail)"
                           + (f" : il reste {left} jours, envoyez-le sans attendre." if left < 21 else
                              " : envoyez-le quelques semaines avant, la date qui compte est celle de la réception.")))
        if _not_a_term(ctx, end):
            result.append(("warning", f"Le {_fr(end)} n’est pas une fin de bail : le congé ne vaut que pour le terme du "
                                      f"bail ou de son renouvellement (par exemple le {_fr(lease_end(ctx))})."))
    reason = v.get("reason")
    if reason == "reprise":
        if v["beneficiary"] != "self" and not v["beneficiary_name"]:
            result.append(("warning", "Indiquez le nom et l’adresse du bénéficiaire et votre lien avec lui : le congé doit "
                                      "les mentionner."))
        if not v["motive"] and not v["motive_detail"]:
            result.append(("warning", "Précisez la raison de la reprise : vous devez pouvoir justifier de son caractère réel "
                                      "et sérieux (gardez les justificatifs)."))
    if reason == "sale" and kind == "unfurnished" and not v["price"]:
        result.append(("warning", "Indiquez le prix : le congé pour vente vaut offre de vente au locataire."))
    if reason == "legitimate":
        if not v["grounds"]:
            result.append(("warning", "Cochez au moins un manquement du locataire."))
        result.append(("info", "Un congé pour motif légitime et sérieux peut être contesté devant le juge : gardez les "
                               "preuves (relances, courriers, constats). En cas d’impayés, une procédure de résiliation "
                               "du bail passe par un commissaire de justice."))
    if v.get("protected") in ("yes", "unknown"):
        result.append(("warning" if v["protected"] == "yes" else "info",
                       "Locataire de plus de 65 ans aux ressources modestes : le bailleur doit lui proposer un relogement "
                       "adapté à proximité, sauf s’il a lui-même plus de 65 ans ou des ressources modestes. "
                       "Renseignez-vous auprès de l’ADIL avant d’envoyer ce congé."))
    if v.get("bought_occupied"):
        acquired = v.get("acquired_on")
        if not acquired:
            result.append(("warning", "Indiquez la date d’achat : un logement acheté occupé ne peut pas toujours être repris "
                                      "ou vendu au premier terme."))
        elif end:
            if reason == "sale" and end < add_months(acquired, 36):
                result.append(("error", "Logement acheté occupé : le terme du bail tombe moins de trois ans après l’achat, "
                                        "le congé pour vente n’est possible qu’au terme du premier renouvellement."))
            if reason == "reprise" and end < add_months(acquired, 24):
                result.append(("warning", "Logement acheté occupé : le terme du bail tombe moins de deux ans après l’achat, "
                                          f"le congé pour reprise ne prendra effet que le {_fr(add_months(acquired, 24))}."))
    if ctx.cotenants:
        result.append(("info", "Colocation : envoyez un congé à chaque locataire titulaire du bail ("
                               + _join([ctx.tenant.name, *ctx.cotenants]) + ")."))
    result.append(("info", "Si le locataire est marié ou pacsé, adressez aussi le congé à son conjoint ou partenaire, même "
                           "s’il n’a pas signé le bail."))
    return result


def _not_a_term(ctx: Context, end: date) -> bool:
    kind = regime(ctx)
    if kind not in NOTICE_MONTHS or ctx.tenant is None:
        return False
    years = 6 if ctx.lease.get("duration") == "6y" else 3 if kind == "unfurnished" else 1
    start = ctx.tenant.lease_start
    return all(add_months(start, 12 * years * n) - timedelta(days=1) != end for n in range(1, 60))


# ---------------------------------------------------------------------------------------------
# The formal letter as PDF


def letter_pdf(letter: Letter, ctx: Context, output: Output) -> bytes:
    from app.services import signature as signature_svc  # noqa: PLC0415
    from app.services.identity import display_name, landlord_lines, tenant_address  # noqa: PLC0415
    from app.services.revision_letter import city_of  # noqa: PLC0415
    from app.services.simple_pdf import Line, render  # noqa: PLC0415

    landlord, tenant = ctx.landlord, ctx.tenant
    sender = display_name(landlord, ctx.property_)
    city = city_of(landlord)
    issued = long_date(ctx.today)
    v = values(letter, ctx)
    delivery = {"lrar": "Lettre recommandée avec accusé de réception", "bailiff": "Acte remis par commissaire de justice",
                "hand": "Remise en main propre contre émargement"}.get(v.get("delivery", ""), "")
    recipients = [tenant.name, *ctx.cotenants] if tenant else [ctx.recipient_name]
    lines = [
        Line(sender, bold=True),
        *[Line(text) for text in landlord_lines(landlord, ctx.property_)],
        Line(f"{city}, le {issued}" if city else f"Le {issued}", align="right", space_before=6),
        *[Line(name, bold=True, align="right", space_before=18 if index == 0 else 0) for index, name in enumerate(recipients)],
        *([Line(text, align="right") for text in tenant_address(tenant, ctx.property_)] if tenant else []),
        *([Line(delivery, align="right", space_before=8)] if delivery else []),
        Line(f"Objet : {output.letter_title}", bold=True, space_before=24),
        Line(f"Adresse de la location : {_address(ctx)}"),
        Line("Madame, Monsieur,", space_before=16),
        *[Line(paragraph, space_before=8) for paragraph in output.letter],
        Line("Je vous prie d’agréer, Madame, Monsieur, l’expression de mes salutations distinguées.", space_before=10),
        Line("", space_before=8),
        *signature_svc.pdf_lines(landlord),
        Line(sender, bold=True),
    ]
    if output.hand_receipt:
        lines += [Line("Reçu en main propre le ……………………", space_before=28),
                  Line("Signature du locataire :", space_before=8), Line("", space_before=40)]
    return render(lines, title=output.letter_title or "Courrier")


def pdf_filename(letter: Letter, ctx: Context) -> str:
    from app.services.text import normalize  # noqa: PLC0415

    base = f"{letter.title}-{ctx.recipient_name}" if ctx.recipient_name else letter.title
    return re.sub(r"[^a-z0-9]+", "-", normalize(base)).strip("-")[:80] + ".pdf"


# ---------------------------------------------------------------------------------------------
# Storage: drafts, duplicates, templates


def _now() -> datetime:
    return utcnow()


def user_property_ids(session: Session, user_id: int) -> list[int]:
    return list(session.exec(select(PropertyMember.property_id).where(PropertyMember.user_id == user_id)).all())


def recipients(session: Session, user_id: int, kind: str) -> list[dict]:
    """Who a letter of this kind can be sent to, among the user's properties: candidates still
    open (or chosen, for an acceptance), or the tenants whose lease has not ended."""
    ids = user_property_ids(session, user_id)
    if not ids:
        return []
    names = dict(session.exec(select(Property.id, Property.name).where(Property.id.in_(ids))).all())
    result = []
    if kind in ("accept", "refuse"):
        rows = session.exec(select(Candidate).where(Candidate.property_id.in_(ids)).order_by(Candidate.property_id, Candidate.name)).all()
        for row in rows:
            if row.status in ("refused", "withdrawn") and kind == "accept":
                continue
            result.append({"value": f"c{row.id}", "label": f"{row.name} — {names.get(row.property_id, '')}",
                           "property_id": row.property_id})
    elif kind == "notice":
        today = date.today()
        rows = session.exec(select(Tenant).where(Tenant.property_id.in_(ids)).order_by(Tenant.property_id, Tenant.name)).all()
        for row in rows:
            if row.lease_end and row.lease_end < today:
                continue
            result.append({"value": f"t{row.id}", "label": f"{row.name} — {names.get(row.property_id, '')}",
                           "property_id": row.property_id})
    return result


def set_recipient(session: Session, letter: Letter, user_id: int, value: str) -> None:
    """« c12 »: candidate 12, « t5 »: tenant 5, « »: nobody; only within the user's properties."""
    letter.candidate_id = letter.tenant_id = None
    if not value:
        return
    allowed = {item["value"]: item for item in recipients(session, user_id, letter.kind)}
    if value not in allowed:
        raise ValueError("Destinataire introuvable.")
    item = allowed[value]
    letter.property_id = item["property_id"]
    if value.startswith("c"):
        letter.candidate_id = int(value[1:])
    else:
        letter.tenant_id = int(value[1:])


def recipient_value(letter: Letter) -> str:
    return f"c{letter.candidate_id}" if letter.candidate_id else f"t{letter.tenant_id}" if letter.tenant_id else ""


def default_title(kind: str, ctx: Context | None = None) -> str:
    base = {"accept": "Acceptation", "refuse": "Refus", "notice": "Congé", "lease": "Modèle de bail"}[kind]
    return f"{base} — {ctx.recipient_name}" if ctx and ctx.recipient_name else base


def create(session: Session, user: User, kind: str, recipient: str = "", template_id: int | None = None) -> Letter:
    if kind not in KINDS:
        raise ValueError("Type de courrier inconnu.")
    letter = Letter(owner_id=user.id, kind=kind, title=KINDS[kind])
    if template_id:
        template = get_template(session, user.id, template_id)
        if template.kind != kind:
            raise ValueError("Ce modèle ne correspond pas à ce type de courrier.")
        letter.options, letter.subject, letter.body = template.options, template.subject, template.body
    set_recipient(session, letter, user.id, recipient)
    letter.title = default_title(kind, context(session, user, letter))
    session.add(letter)
    session.commit()
    session.refresh(letter)
    return letter


def get(session: Session, user_id: int, letter_id: int) -> Letter:
    letter = session.get(Letter, letter_id)
    if letter is None or letter.owner_id != user_id:
        raise LookupError("Courrier introuvable.")
    return letter


def get_template(session: Session, user_id: int, template_id: int) -> Letter:
    letter = get(session, user_id, template_id)
    if not letter.is_template:
        raise LookupError("Modèle introuvable.")
    return letter


def save(session: Session, user: User, letter: Letter, form) -> Letter:
    """Autosave from the editor: recipient, title, options and, when given, the text retouched."""
    if "recipient" in form and not letter.is_template:
        set_recipient(session, letter, user.id, str(form.get("recipient", "")))
    ctx = context(session, user, letter)
    title = str(form.get("title", "")).strip()[:150]
    letter.title = title or default_title(letter.kind, ctx)
    letter.options = json.dumps(parse(letter.kind, ctx, form), ensure_ascii=False, default=str)
    if form.get("manual"):
        letter.subject = str(form.get("subject", "")).strip()[:200] or None
        letter.body = str(form.get("body", "")).replace("\r\n", "\n").strip()[:20000] or None
    letter.updated_at = _now()
    session.add(letter)
    session.commit()
    return letter


def start_manual(session: Session, user: User, letter: Letter) -> Letter:
    """Copy the generated text so it can be retouched by hand."""
    output = generate(letter, context(session, user, letter))
    letter.subject, letter.body, letter.updated_at = output.subject, output.body, _now()
    session.add(letter)
    session.commit()
    return letter


def reset_manual(session: Session, letter: Letter) -> Letter:
    letter.subject = letter.body = None
    letter.updated_at = _now()
    session.add(letter)
    session.commit()
    return letter


def duplicate(session: Session, letter: Letter) -> Letter:
    copy = Letter(owner_id=letter.owner_id, kind=letter.kind, title=f"{letter.title} (copie)"[:150],
                  property_id=letter.property_id, tenant_id=letter.tenant_id, candidate_id=letter.candidate_id,
                  options=letter.options, subject=letter.subject, body=letter.body, is_template=letter.is_template)
    session.add(copy)
    session.commit()
    session.refresh(copy)
    return copy


def save_as_template(session: Session, user: User, letter: Letter, name: str) -> Letter:
    """A template from a letter: no recipient, no personal value, the retouched text generalized."""
    ctx = context(session, user, letter)
    options = {key: value for key, value in stored(letter).items() if key not in PERSONAL_KEYS}
    template = Letter(owner_id=user.id, kind=letter.kind, title=(name.strip() or f"Modèle — {KINDS[letter.kind]}")[:150],
                      options=json.dumps(options, ensure_ascii=False), is_template=True,
                      subject=generalize(letter.subject, ctx) if letter.subject else None,
                      body=generalize(letter.body, ctx) if letter.body else None)
    session.add(template)
    session.commit()
    session.refresh(template)
    return template


def mark_sent(session: Session, user: User, letter: Letter, on: date | None = None) -> Letter:
    """Sent: a refused candidate becomes « Non retenu » (deleted three months later); a notice adds
    the exit inspection to the tasks of the property."""
    from app.models import Task  # noqa: PLC0415

    letter.status, letter.sent_on, letter.updated_at = "sent", on or date.today(), _now()
    session.add(letter)
    ctx = context(session, user, letter)
    if letter.kind == "refuse" and ctx.candidate is not None and ctx.candidate.status not in ("refused", "withdrawn"):
        ctx.candidate.status, ctx.candidate.updated_at = "refused", _now()
        session.add(ctx.candidate)
    if letter.kind == "notice" and ctx.tenant is not None and ctx.property_ is not None:
        end = values(letter, ctx).get("end_date")
        if end:
            session.add(Task(property_id=ctx.property_.id, title=f"État des lieux de sortie et remise des clés — {ctx.tenant.name}",
                             due_date=end, created_by=user.id))
    session.commit()
    return letter


def reopen(session: Session, letter: Letter) -> Letter:
    letter.status, letter.sent_on, letter.updated_at = "draft", None, _now()
    session.add(letter)
    session.commit()
    return letter


def delete(session: Session, letter: Letter) -> None:
    session.delete(letter)
    session.commit()


def listing(session: Session, user_id: int, property_id: int | None = None) -> dict[str, list[dict]]:
    """Drafts, sent letters and templates of the user (one query, names joined)."""
    statement = (select(Letter, Property.name, Candidate.name, Tenant.name)
                 .join(Property, Property.id == Letter.property_id, isouter=True)
                 .join(Candidate, Candidate.id == Letter.candidate_id, isouter=True)
                 .join(Tenant, Tenant.id == Letter.tenant_id, isouter=True)
                 .where(Letter.owner_id == user_id).order_by(Letter.updated_at.desc()))
    if property_id is not None:
        statement = statement.where((Letter.property_id == property_id) | (Letter.is_template == True))  # noqa: E712
    result: dict[str, list[dict]] = {"draft": [], "sent": [], "template": [], "lease": []}
    for letter, property_name, candidate_name, tenant_name in session.exec(statement).all():
        row = {"letter": letter, "property": property_name, "recipient": candidate_name or tenant_name,
               "kind_label": KINDS.get(letter.kind, "Bail")}
        if letter.kind == "lease":
            result["lease"].append(row)
        elif letter.is_template:
            result["template"].append(row)
        else:
            result[letter.status if letter.status in ("draft", "sent") else "draft"].append(row)
    return result


def templates_for(session: Session, user_id: int, kind: str) -> list[Letter]:
    return list(session.exec(select(Letter).where(Letter.owner_id == user_id, Letter.is_template == True,  # noqa: E712
                                                  Letter.kind == kind).order_by(Letter.title)).all())


# ---------------------------------------------------------------------------------------------
# Lease templates


def lease_template_options(options: dict) -> dict:
    return {key: value for key, value in options.items() if key not in LEASE_TEMPLATE_SKIP}


def save_lease_template(session: Session, user: User, options: dict, name: str) -> Letter:
    template = Letter(owner_id=user.id, kind="lease", title=(name.strip() or "Modèle de bail")[:150], is_template=True,
                      options=json.dumps(lease_template_options(options), ensure_ascii=False, default=str))
    session.add(template)
    session.commit()
    session.refresh(template)
    return template


def apply_lease_template(session: Session, user_id: int, template_id: int, tenant: Tenant) -> None:
    """The template's options over the lease's own: what describes the tenant or the home stays."""
    from app.services import lease_doc  # noqa: PLC0415

    template = get_template(session, user_id, template_id)
    if template.kind != "lease":
        raise ValueError("Ce modèle n’est pas un modèle de bail.")
    options = dict(lease_doc.stored(tenant))
    options.update(lease_template_options(stored(template)))
    lease_doc.remember(tenant, options)
    session.add(tenant)
    session.commit()


def lease_rows(session: Session, user_id: int) -> list[dict]:
    """The leases of the user's housing properties, newest first, for the « Baux » list."""
    ids = user_property_ids(session, user_id)
    if not ids:
        return []
    rows = session.exec(select(Tenant, Property).join(Property, Property.id == Tenant.property_id)
                        .where(Tenant.property_id.in_(ids), Property.archived == False)  # noqa: E712
                        .order_by(Tenant.lease_start.desc())).all()
    today = date.today()
    return [{"tenant": tenant, "property": property_, "current": not tenant.lease_end or tenant.lease_end >= today,
             "prepared": bool(tenant.lease_options)} for tenant, property_ in rows]
