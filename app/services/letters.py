"""« Courriers »: messages to candidates and tenants written from ticked options.

The kinds of letters generated here:

- ``visit``: a visit proposed, asked or confirmed to a candidate;
- ``received``: thanks for the documents of a candidate's file, with what is still missing;
- ``accept``: the candidate is chosen; next steps (signing, what to bring, payment);
- ``refuse``: the candidate is not chosen, with a neutral reason only (no discriminatory
  ground can be given, article 1 of the loi du 6 juillet 1989);
- ``free``: a message written freely (to a candidate, a tenant or any contact), mostly kept as
  a template with placeholders;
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

from app.models import Candidate, Contact, Letter, Property, PropertyKind, PropertyMember, Tenant, User
from app.services import text_template
from app.services.charges import parse_amount
from app.services.formatting import euros
from app.timeutil import utcnow

KINDS = {
    "visit": "Proposer une visite",
    "received": "Remercier pour les pièces",
    "accept": "Accepter un dossier",
    "refuse": "Refuser un dossier",
    "notice": "Donner congé",
    "free": "Message libre",
}
KIND_HINTS = {
    "visit": "Proposer une date ou des créneaux, demander ses disponibilités ou confirmer la visite.",
    "received": "Accuser réception du dossier : complet, ou ce qu’il manque encore, et la suite.",
    "accept": "Le candidat est retenu : la suite (signature, pièces à prévoir, paiement).",
    "refuse": "Un refus courtois, avec un motif neutre ou sans motif.",
    "notice": "Reprise, vente ou motif légitime ; fin d’un contrat de parking ; rappel de fin de bail.",
    "free": "Votre propre texte, à un candidat, un locataire ou n’importe quel contact ; idéal comme modèle.",
}
CANDIDATE_KINDS = ("visit", "received", "accept", "refuse")
OTHER = "o"  # recipient value of « Autre » (typed by hand)
STATUSES = {"draft": "Brouillon", "sent": "Envoyé"}
TONES = (("warm", "Chaleureux"), ("sober", "Sobre"))
CLOSINGS = (("auto", "Selon le ton"), ("Bien à vous", "Bien à vous"), ("Bien cordialement", "Bien cordialement"),
            ("Cordialement", "Cordialement"), ("Belle journée à vous", "Belle journée à vous"))
# Placeholders of a text retouched by hand, replaced for each recipient.
PLACEHOLDERS = {"[prénom]": "first_name", "[nom]": "full_name", "[bien]": "property_name", "[adresse]": "address"}
# Options that belong to one recipient: not kept in a template.
PERSONAL_KEYS = {"start_date", "signing_date", "end_date", "beneficiary_name", "beneficiary_address", "price",
                 "acquired_on", "facts", "motive_detail", "conditions_detail", "visit_date", "visit_time", "slots",
                 "available", "answer_date"}
WEEKDAYS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
MONTHS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
          "novembre", "décembre")
# Lease template: lease form options that describe a tenant or one lease, not kept.
LEASE_TEMPLATE_SKIP = {"tenant_birth", "nationality", "occupation", "tenant_current_address", "marital", "fiscal_id",
                       "previous_rent", "previous_rent_date", "last_revision", "signed_at", "irl_quarter", "irl_value",
                       "mobility_reason", "mobility_months", "surety_blank", "bundle", "surface", "lot", "tantiemes",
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


# A date may be set « X après la réception de la lettre » instead of a day: the option
# ``<key>_after`` holds the delay, the date itself is then an estimate (sent on, or today, plus the
# days of delivery) used for the checks, the tasks and the variables.
AFTER_RECEIPT = (("", "à une date précise"), ("8d", "8 jours après réception"), ("15d", "15 jours après réception"),
                 ("1m", "1 mois après réception"), ("2m", "2 mois après réception"), ("3m", "3 mois après réception"),
                 ("6m", "6 mois après réception"))
DELIVERY_DAYS = 3  # a registered letter is usually delivered within three days
_AFTER_WORDS = {"8d": "huit jours", "15d": "quinze jours", "1m": "un mois", "2m": "deux mois", "3m": "trois mois",
                "6m": "six mois"}
_RECEIPT = {"lrar": "la réception de cette lettre recommandée", "bailiff": "la signification de cette lettre",
            "hand": "la remise de cette lettre en main propre"}


def after_receipt(start: date, delay: str) -> date:
    """The day ``delay`` after ``start`` (the day of receipt)."""
    if delay.endswith("m"):
        return add_months(start, int(delay[:-1]))
    return start + timedelta(days=int(delay[:-1]))


def when(v: dict, key: str) -> str:
    """« le 1er mars 2027 » or « un mois après la réception de cette lettre recommandée »."""
    delay = v.get(f"{key}_after") or ""
    if delay in _AFTER_WORDS:
        return f"{_AFTER_WORDS[delay]} après {_RECEIPT.get(v.get('delivery', ''), 'la réception de ce courrier')}"
    day = v.get(key)
    return f"le {long_date(day)}" if day else "le …"


# ---------------------------------------------------------------------------------------------
# Context: who writes, to whom, about what


@dataclass
class Context:
    landlord: User
    property_: Property | None = None
    tenant: Tenant | None = None
    candidate: Candidate | None = None
    contact: Contact | None = None  # a recipient who is neither a candidate nor a tenant
    other: dict = field(default_factory=dict)  # a recipient typed by hand: name, address, email
    guarantors: list = field(default_factory=list)
    docs: dict = field(default_factory=dict)  # the candidate's file: progress, received labels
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
    def by_hand(self) -> bool:
        return self.candidate is None and self.tenant is None and self.contact is None and bool(self.other)

    @property
    def recipient_name(self) -> str:
        if self.by_hand:
            return (self.other.get("name") or "").strip()
        if self.contact is not None and self.candidate is None and self.tenant is None:
            return (self.contact.display_name or "").strip()
        person = self.candidate or self.tenant
        return (person.name or "").strip() if person else ""

    @property
    def first_name(self) -> str:
        if self.by_hand:  # « Mme Durand », « Agence du Centre »: kept whole
            return self.recipient_name
        if self.contact is not None and self.candidate is None and self.tenant is None and self.contact.first_name:
            return self.contact.first_name.strip()
        return self.recipient_name.split(" ")[0] if self.recipient_name else ""

    @property
    def email(self) -> str | None:
        if self.by_hand:
            return self.other.get("email") or None
        if self.contact is not None and self.candidate is None and self.tenant is None:
            return self.contact.email
        person = self.candidate or self.tenant
        return person.email if person else None

    @property
    def person(self):
        """The record whose contact gives the recipient's gender (none for a recipient typed by hand)."""
        if self.by_hand:
            return None
        if self.contact is not None and self.candidate is None and self.tenant is None:
            return self.contact
        return self.candidate or self.tenant

    @property
    def gender(self) -> str:
        from app.services import civility  # noqa: PLC0415

        return civility.gender_of(self.person)

    @property
    def called(self) -> str:
        """« Madame Martin », or the name alone when the gender is not known."""
        from app.services import civility  # noqa: PLC0415

        return civility.called(self.person, self.recipient_name) if self.person is not None else self.recipient_name

    @property
    def has_recipient(self) -> bool:
        return (self.candidate is not None or self.tenant is not None or self.contact is not None
                or bool(self.recipient_name))


def context(session: Session, landlord: User, letter: Letter, today: date | None = None) -> Context:
    from app.services import candidates as candidates_svc  # noqa: PLC0415
    from app.services import lease_doc  # noqa: PLC0415
    from app.services.cotenants import names as cotenant_names  # noqa: PLC0415

    ctx = Context(landlord=landlord, today=today or date.today())
    ctx.property_ = session.get(Property, letter.property_id) if letter.property_id else None
    ctx.tenant = session.get(Tenant, letter.tenant_id) if letter.tenant_id else None
    ctx.candidate = session.get(Candidate, letter.candidate_id) if letter.candidate_id else None
    ctx.contact = session.get(Contact, letter.contact_id) if letter.contact_id else None
    if letter.other_name is not None:
        ctx.other = {"name": letter.other_name, "address": letter.other_address or "", "email": letter.other_email or ""}
    if ctx.candidate is not None:
        ctx.guarantors = candidates_svc.guarantors_of(session, ctx.candidate.id)
        if letter.kind == "received" and ctx.property_ is not None:
            ctx.docs = candidate_file(session, landlord, ctx.property_, ctx.candidate, ctx.guarantors)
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


def candidate_file(session: Session, landlord: User, property_: Property, candidate: Candidate, guarantors: list) -> dict:
    """Where the candidate's file stands, against the documents list of the property's owner:
    done/total, the documents received and those still missing (guarantors included)."""
    from app.services import candidate_docs  # noqa: PLC0415
    from app.services.candidates import checked  # noqa: PLC0415

    tenant_list, guarantor_list = candidate_docs.lists(candidate_docs.owner_of(session, property_.id, landlord))
    mine = candidate_docs.for_candidate(list(tenant_list), candidate)
    done = checked(candidate)
    result = candidate_docs.progress(candidate, done, mine, list(guarantor_list), guarantors)
    received: list[str] = []
    blocks = [("", mine)] + [(f"{heading} : ", sections) for heading, sections, _ in
                             candidate_docs.guarantor_blocks(candidate, list(guarantor_list), guarantors)]
    for prefix, sections in blocks:
        for section in sections:
            for item in section.items:
                if item.key in done and not item.parts:
                    received.append(f"{prefix}{item.label}")
                received += [f"{prefix}{part.label}" for part in item.parts if part.key in done]
    result["received"] = received
    result["suggest_guarantee"] = candidate_docs.suggest_guarantee(candidate, guarantors)
    return result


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
    relative: bool = False  # a date: may be « X après réception » (AFTER_RECEIPT)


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


WITHIN = (("", "pas de délai"), ("48 heures", "48 heures"), ("3 jours", "3 jours"), ("une semaine", "une semaine"))


def _visit_opts(ctx: Context) -> list[Opt]:
    candidate = ctx.candidate
    planned = candidate.visit_at if candidate else None
    upcoming = planned is not None and planned >= datetime.now()
    standalone = ctx.standalone
    meeting = (("door", "à l’entrée du parking"), ("street", "devant l’immeuble"), ("other", "autre lieu (précisez)")) \
        if standalone else (("door", "devant la porte du logement"), ("street", "devant l’immeuble"),
                            ("other", "autre lieu (précisez)"))
    return [
        *_closing_opts(),
        Opt("visit_mode", "La visite", "choice", (
            ("propose", "je propose une date"), ("slots", "je propose plusieurs créneaux"),
            ("ask", "je demande ses disponibilités"), ("confirm", "je confirme la date convenue"),
        ), "confirm" if upcoming else "propose", group="La visite"),
        Opt("visit_date", "Date", "date", default=planned.date() if planned else None,
            show="visit_mode=propose,confirm", group="La visite"),
        Opt("visit_time", "Heure", "text", default=f"{planned:%H}h{planned:%M}".replace("h00", " h") if planned else "18 h",
            show="visit_mode=propose,confirm", limit=20, group="La visite"),
        Opt("slots", "Créneaux proposés", "longtext", show="visit_mode=slots", limit=600, group="La visite",
            hint="Un par ligne, par exemple « mardi 14 à 18 h »."),
        Opt("meeting", "Rendez-vous", "choice", meeting, "door", group="La visite"),
        Opt("meeting_detail", "Précisions (code, étage, lieu…)", "text", limit=200, group="La visite"),
        Opt("duration", "Durée", "choice", (("", "ne pas préciser"), ("15 minutes", "15 minutes"),
                                            ("20 minutes", "20 minutes"), ("30 minutes", "30 minutes")),
            "15 minutes" if standalone else "20 minutes", group="La visite"),
        Opt("show_terms", "Rappeler loyer, charges et disponibilité", "flag", default=True, group="Le bien"),
        Opt("available", "Disponible à partir du", "date", default=ctx.terms.get("lease_start") or None, group="Le bien"),
        Opt("prepare", "Demander", "multi", (
            ("send", "d’envoyer son dossier avant la visite"), ("bring", "d’apporter son dossier à la visite"),
            ("dossierfacile", "de passer par DossierFacile"), ("confirm", "de confirmer sa venue"),
            ("cancel", "de prévenir en cas d’empêchement"),
        ), ["confirm", "cancel"], group="Avant la visite"),
        Opt("phone", "Donner mon numéro pour le jour de la visite", "flag", default=True, group="Avant la visite"),
        Opt("personal", "Un mot personnel (facultatif)", "longtext", limit=600, group="Avant la visite"),
    ]


def _received_opts(ctx: Context) -> list[Opt]:
    docs = ctx.docs
    if docs.get("complete"):
        auto = "dossier complet"
    elif docs.get("done"):
        auto = f"{docs['done']} pièce{'s' if docs['done'] > 1 else ''} sur {docs['total']}"
    else:
        auto = "aucune pièce cochée"
    return [
        *_closing_opts(),
        Opt("state", "Le dossier", "choice", (
            ("auto", f"selon les pièces cochées ({auto})"), ("complete", "complet"), ("partial", "incomplet"),
            ("first", "reçu, je le vérifie"),
        ), "auto", group="Les pièces", hint="Cochez les pièces reçues dans l’onglet « Candidats » du bien."),
        Opt("list_received", "Lister les pièces reçues", "flag", default=False, show="state=auto,partial", group="Les pièces"),
        Opt("list_missing", "Lister les pièces qui manquent", "flag", default=True, show="state=auto,partial", group="Les pièces"),
        Opt("missing_within", "Pièces attendues sous", "choice", WITHIN, "une semaine", show="state=auto,partial",
            group="Les pièces"),
        Opt("format", "Rappeler : copies lisibles, en PDF, si possible en un seul envoi", "flag", default=False,
            show="state=auto,partial,first", group="Les pièces"),
        Opt("dossierfacile", "Suggérer DossierFacile (service gratuit de l’État)", "flag", default=False, group="Les pièces"),
        Opt("guarantee_tip", "Signaler qu’un garant ou Visale renforcerait le dossier", "flag",
            default=bool(docs.get("suggest_guarantee")), group="Les pièces"),
        Opt("next", "Ensuite", "choice", (
            ("study", "j’étudie le dossier"), ("compare", "j’attends encore d’autres dossiers"),
            ("visit", "on fixe une visite"), ("none", "ne rien dire"),
        ), "study", group="La suite"),
        Opt("answer_by", "Réponse", "choice", (
            ("", "sans délai précis"), ("48 heures", "sous 48 heures"), ("la fin de la semaine", "d’ici la fin de la semaine"),
            ("une semaine", "sous une semaine"), ("date", "à une date précise"),
        ), "la fin de la semaine", show="next=study,compare", group="La suite"),
        Opt("answer_date", "Date de réponse", "date", show="answer_by=date", group="La suite"),
        Opt("privacy", "Rassurer sur ses documents (servent à l’étude, supprimés si le dossier n’est pas retenu)",
            "flag", default=True, group="Le message"),
        Opt("call", "Inviter à m’appeler pour toute question", "flag", default=False, group="Le message"),
        Opt("personal", "Un mot personnel (facultatif)", "longtext", limit=600, group="Le message"),
    ]


def _free_opts(ctx: Context) -> list[Opt]:
    return [
        *_closing_opts(),
        Opt("subject_text", "Objet", "text", limit=200, group="Le message"),
        Opt("message", "Message", "longtext", limit=8000, group="Le message",
            hint="Laissez une ligne vide entre deux paragraphes. [prénom], [nom], [bien] et [adresse] sont remplacés "
                 "pour chaque destinataire : pratique pour un modèle."),
        Opt("call", "Inviter à m’appeler pour toute question", "flag", default=False, group="Le message"),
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
            Opt("end_date", "Fin de la location", "date", default=add_months(ctx.today, 1), group="Fin du contrat",
                relative=True, hint="Une date précise, ou un délai compté à partir de la réception de la lettre."),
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


def builtin_opts(kind: str, ctx: Context) -> list[Opt]:
    """The options as the application offers them."""
    return {"accept": _accept_opts, "refuse": _refuse_opts, "notice": _notice_opts, "visit": _visit_opts,
            "received": _received_opts, "free": _free_opts}[kind](ctx)


def opts(kind: str, ctx: Context) -> list[Opt]:
    """The options as the landlord set them in « Mes modèles » (services/user_templates.py)."""
    from app.services import user_templates  # noqa: PLC0415

    return user_templates.apply_letter(kind, builtin_opts(kind, ctx), ctx.landlord)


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
            if opt.relative:
                delay = saved.get(f"{opt.key}_after") or ""
                delay = delay if delay in dict(AFTER_RECEIPT) else ""
                result[f"{opt.key}_after"] = delay
                if delay:
                    value = after_receipt((letter.sent_on or ctx.today) + timedelta(days=DELIVERY_DAYS), delay)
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
            if opt.relative:
                delay = str(form.get(f"{opt.key}_after", "")).strip()
                if delay not in dict(AFTER_RECEIPT):
                    raise ValueError(f"{opt.label} : délai inconnu.")
                result[f"{opt.key}_after"] = delay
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
    name = ctx.first_name if values_.get("tone") == "warm" else ctx.called
    return f"Bonjour {name}," if name else "Bonjour,"


# The letters where the bank details are given by default (a payment follows).
RIB_KINDS = {"accept"}


def rib_default(session: Session, user: User, letter: Letter) -> str:
    """The bank account ticked first in the letter's e-mail: the default one for a proposal."""
    from app.services import bank_accounts  # noqa: PLC0415

    account = bank_accounts.default(session, user.id) if letter.kind in RIB_KINDS else None
    return str(account.id) if account else ""


def signature_text(kind: str, ctx: Context, values_: dict) -> str:
    """The closing and signature ending the e-mail (the bank details go just before)."""
    from app.services import user_templates  # noqa: PLC0415

    return _signature(ctx, user_templates.builtin_values(kind, values_, ctx.landlord))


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
    """A refusal that stays kind: thanks, a neutral reason said plainly, then a sincere regret.

    Warm tone: the reason is followed by a regret written for that reason (never a guess at the
    reader's feelings); sober tone: the reason alone. Gender-neutral (« je le regrette », not
    « navré »), since the landlord's gender is not known.
    """
    warm = v["tone"] == "warm"
    place = _place(ctx)
    noun = {"parking": "la place", "cellar": "la cave", "house": "la maison"}.get(ctx.kind_value, "le logement")
    paragraphs = []
    thanks = v["thanks"]
    much = "Merci beaucoup" if warm else "Merci"
    if "visit" in thanks and "file" in thanks:
        paragraphs.append(f"{much} pour l’intérêt que vous avez porté à {place}, pour le temps que vous avez pris "
                          "pour la visite et pour le soin apporté à votre dossier." if warm else
                          f"Merci pour l’intérêt que vous avez porté à {place}, pour le temps pris pour la visite et pour votre dossier.")
    elif "visit" in thanks:
        paragraphs.append(f"{much} pour l’intérêt que vous avez porté à {place} et pour le temps "
                          f"{'que vous avez pris' if warm else 'pris'} pour la visite.")
    elif "file" in thanks:
        paragraphs.append(f"{much} pour l’intérêt que vous avez porté à {place} et pour votre dossier.")
    rented = {"parking": "La place n’est malheureusement plus disponible : elle vient d’être louée.",
              "cellar": "La cave n’est malheureusement plus disponible : elle vient d’être louée.",
              "house": "La maison n’est malheureusement plus disponible : elle vient d’être louée."}.get(
                  ctx.kind_value, "Le logement n’est malheureusement plus disponible : il vient d’être loué.")
    reasons = {
        "other": (
            "J’ai reçu plusieurs candidatures et j’ai finalement retenu un autre dossier.",
            "J’ai reçu plusieurs candidatures, toutes sérieuses, et le choix a été difficile : j’ai finalement "
            "retenu un autre dossier. Je le regrette sincèrement, d’autant que votre candidature avait toute sa place.",
        ),
        "rented": (
            rented,
            f"{rented} Je le regrette sincèrement, et je vous prie de m’excuser de ne pas avoir pu vous "
            "répondre plus tôt.",
        ),
        "incomplete": (
            "Faute d’avoir pu réunir à temps toutes les pièces du dossier, je ne peux pas donner suite à votre candidature.",
            "Toutes les pièces du dossier n’ont malheureusement pas pu être réunies à temps, et je ne peux donc pas "
            "retenir votre candidature. Je le regrette vraiment, car je sais combien ces démarches demandent "
            "du temps et de l’énergie.",
        ),
        "balance": (
            "Après étude, le montant du loyer me paraît trop lourd au regard des ressources indiquées dans votre dossier ; "
            "je ne peux donc pas donner une suite favorable à votre candidature.",
            "Après une étude attentive de votre dossier, le loyer me semble trop lourd au regard des ressources "
            "indiquées, et je ne voudrais pas qu’il vous mette en difficulté. Je ne peux donc pas donner une suite "
            "favorable à votre candidature, et je le regrette sincèrement.",
        ),
        "none": (
            "Je ne suis malheureusement pas en mesure de donner une suite favorable à votre candidature.",
            "Après réflexion, je ne suis malheureusement pas en mesure de donner une suite favorable à votre "
            "candidature. Croyez bien que je le regrette.",
        ),
    }
    paragraphs.append(reasons[v["reason"]][1 if warm else 0])
    extra = []
    if "visale" in v["after"] and v["reason"] == "balance":
        extra.append("Un conseil, si cela peut vous être utile : la garantie Visale d’Action Logement, gratuite, rassure "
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
        wanted = {"la place": "la place", "la cave": "la cave"}.get(noun, "le logement")
        paragraphs.append(f"Je vous souhaite de tout cœur de trouver très vite {wanted} qui vous convient, et "
                          "bonne continuation dans vos recherches." if warm
                          else f"Je vous souhaite de trouver rapidement {wanted} qui vous convient.")
    name = ctx.property_.name if ctx.property_ else ""
    return Output(f"Votre candidature — {name}" if name else "Votre candidature", _compose(ctx, v, paragraphs))


def _within(value: str) -> str:
    return f"d’ici {value}" if value else ""


def _visit(ctx: Context, v: dict) -> Output:
    warm = v["tone"] == "warm"
    place = _place(ctx)
    mode = v["visit_mode"]
    paragraphs = [f"Merci pour votre intérêt pour {place}." if mode != "confirm" else
                  f"Merci pour votre intérêt pour {place}, et pour votre réactivité." if warm else
                  f"Merci pour votre intérêt pour {place}."]
    when = ""
    if v["visit_date"]:
        when = long_date(v["visit_date"], weekday=True) + (f" à {v['visit_time']}" if v["visit_time"] else "")
    if mode == "propose" and when:
        paragraphs.append(f"Je vous propose de le visiter le {when}. Cela vous convient-il ?")
    elif mode == "confirm" and when:
        paragraphs.append(f"Je vous confirme la visite le {when}.")
    elif mode == "slots" and v["slots"].strip():
        slots = [line.strip(" -•\t") for line in v["slots"].splitlines() if line.strip(" -•\t")]
        paragraphs.append("Je vous propose de le visiter à l’un de ces créneaux :\n" + "\n".join(f"- {slot}" for slot in slots)
                          + "\nDites-moi celui qui vous convient le mieux.")
    else:
        paragraphs.append("Quand seriez-vous disponible pour une visite ? Indiquez-moi quelques créneaux, "
                          "je m’adapterai autant que possible.")
    where = {"door": "à l’entrée du parking" if ctx.standalone else "devant la porte du logement",
             "street": "devant l’immeuble", "other": ""}[v["meeting"]]
    address = _address(ctx)
    meet = []
    if where or address:
        meet.append(f"Rendez-vous {where}".strip() + (f", {address}" if address else "") + ".")
    if v["meeting_detail"]:
        meet.append(v["meeting_detail"].rstrip(".") + ".")
    if v["duration"]:
        meet.append(f"La visite dure environ {v['duration']}.")
    if meet and mode != "ask":
        paragraphs.append(" ".join(meet))
    terms = ctx.terms
    if v["show_terms"] and terms.get("rent_cents"):
        rent, charges = terms.get("rent_cents") or 0, terms.get("charges_cents") or 0
        text = f"Pour rappel, le loyer est de {euros(rent)} € hors charges" + (
            f", plus {euros(charges)} € de charges, soit {euros(rent + charges)} € par mois." if charges else " par mois.")
        if v["available"]:
            text += f" {_what(ctx)[0].upper()}{_what(ctx)[1:]} est disponible à partir du {long_date(v['available'])}."
        paragraphs.append(text)
    asks = []
    if "send" in v["prepare"]:
        asks.append("Si vous le pouvez, envoyez-moi votre dossier avant la visite : je pourrai vous répondre plus vite.")
    if "bring" in v["prepare"]:
        asks.append("Vous pouvez aussi apporter votre dossier le jour de la visite.")
    if "dossierfacile" in v["prepare"]:
        asks.append("Le plus simple est de le constituer sur DossierFacile (dossierfacile.logement.gouv.fr), le service "
                    "gratuit de l’État, et de m’en envoyer le lien.")
    if "confirm" in v["prepare"] and mode in ("propose", "confirm"):
        asks.append("Merci de me confirmer votre venue.")
    if "cancel" in v["prepare"]:
        asks.append("En cas d’empêchement, prévenez-moi simplement : nous trouverons un autre moment.")
    if asks:
        paragraphs.append(" ".join(asks))
    if v["phone"] and ctx.landlord.phone:
        paragraphs.append(f"Le jour de la visite, vous pouvez me joindre au {ctx.landlord.phone}.")
    if v["personal"]:
        paragraphs.append(v["personal"])
    if warm:
        paragraphs.append("À bientôt !")
    name = ctx.property_.name if ctx.property_ else ""
    subject = ("Confirmation de visite" if mode == "confirm" else "Visite") + (f" — {name}" if name else "")
    return Output(subject, _compose(ctx, v, paragraphs))


def _received(ctx: Context, v: dict) -> Output:
    warm = v["tone"] == "warm"
    docs = ctx.docs
    place = _place(ctx)
    state = v["state"]
    if state == "auto":
        state = "complete" if docs.get("complete") else "partial" if docs.get("done") else "first"
    paragraphs = [f"Merci beaucoup pour l’envoi de votre dossier pour {place}." if warm else
                  f"Je vous remercie pour l’envoi de votre dossier pour {place}."]
    guarantors = len(ctx.guarantors)
    of_guarantor = "" if not guarantors else ", y compris celles de votre garant" if guarantors == 1 else ", y compris celles de vos garants"
    missing = docs.get("missing") or []
    if state == "complete":
        paragraphs.append(f"J’ai bien reçu toutes les pièces{of_guarantor} : votre dossier est complet.")
    elif state == "first":
        paragraphs.append("Je le regarde dans les prochains jours et je reviens vers vous s’il manque quelque chose.")
    else:
        text = "J’ai bien reçu une partie des pièces"
        received = docs.get("received") or []
        if v["list_received"] and received:
            text += " :\n" + "\n".join(f"- {label}" for label in received)
        else:
            text += "."
        paragraphs.append(text)
        if v["list_missing"] and missing:
            ask = "Pour compléter votre dossier, il me manque encore :\n" + "\n".join(f"- {label}" for label in missing)
            if v["missing_within"]:
                ask += f"\nPouvez-vous me les envoyer {_within(v['missing_within'])} ?"
            paragraphs.append(ask)
        elif v["missing_within"]:
            paragraphs.append(f"Pouvez-vous me transmettre les pièces qui manquent {_within(v['missing_within'])} ?")
    if v["format"] and state != "complete":
        paragraphs.append("Merci de m’envoyer des copies bien lisibles, en PDF, et si possible en un seul envoi.")
    if v["dossierfacile"] and state != "complete":
        paragraphs.append("Si c’est plus simple pour vous, vous pouvez aussi constituer votre dossier sur DossierFacile "
                          "(dossierfacile.logement.gouv.fr), le service gratuit de l’État : il vérifie les pièces et vous "
                          "donne un lien unique à m’envoyer.")
    if v["guarantee_tip"]:
        from app.services.candidate_docs import GUARANTEE_NOTE  # noqa: PLC0415

        paragraphs.append(GUARANTEE_NOTE)
    answer = {"": "dès que possible", "date": f"d’ici le {long_date(v['answer_date'])}" if v["answer_date"] else "dès que possible"}.get(
        v["answer_by"], _within(v["answer_by"]))
    if v["next"] == "study":
        paragraphs.append({"complete": f"Je l’étudie avec attention et je vous donne une réponse {answer}.",
                           "first": f"Je vous donne ma réponse {answer}."}.get(
                               state, f"Dès qu’il sera complet, je l’étudie et je vous réponds {answer}."))
    elif v["next"] == "compare":
        paragraphs.append(f"J’attends encore quelques dossiers ; je reviens vers vous {answer}, quelle que soit ma décision.")
    elif v["next"] == "visit":
        visit = ctx.candidate.visit_at if ctx.candidate else None
        if visit is not None and visit >= datetime.now():
            paragraphs.append(f"Prochaine étape : la visite, le {long_date(visit.date(), weekday=True)} à {visit:%H}h{visit:%M}.")
        else:
            paragraphs.append("Prochaine étape : la visite. Quelles sont vos disponibilités ?")
    if v["privacy"]:
        paragraphs.append("Vos documents ne servent qu’à l’étude de votre candidature ; je les supprimerai si elle n’est pas retenue.")
    if v["call"]:
        paragraphs.append("N’hésitez pas à m’appeler si vous avez la moindre question." if warm
                          else "Je reste à votre disposition pour toute question.")
    if v["personal"]:
        paragraphs.append(v["personal"])
    name = ctx.property_.name if ctx.property_ else ""
    subject = {"complete": "Dossier complet", "partial": "Votre dossier : pièces manquantes"}.get(state, "Votre dossier bien reçu")
    return Output(subject + (f" — {name}" if name else ""), _compose(ctx, v, paragraphs))


def _free(ctx: Context, v: dict) -> Output:
    paragraphs = [part.strip() for part in fill(v["message"], ctx, v).replace("\r\n", "\n").split("\n\n") if part.strip()]
    if v["call"]:
        paragraphs.append("N’hésitez pas à m’appeler si vous avez la moindre question." if v["tone"] == "warm"
                          else "Je reste à votre disposition pour toute question.")
    name = ctx.property_.name if ctx.property_ else ""
    subject = fill(v["subject_text"], ctx, v) or ("Message" + (f" — {name}" if name else ""))
    return Output(subject, _compose(ctx, v, paragraphs))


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
                      f"{address}, conclu le {start}, en respectant le préavis {'d’' if months.startswith('un') else 'de '}{months} prévu au contrat. "
                      f"La location prendra fin {when(v, 'end_date')}.")
        if v["motive_detail"]:
            letter.append(v["motive_detail"])
        letter.append("Je vous remercie de libérer les lieux à cette date et de me remettre l’ensemble des clés, badges et "
                      "télécommandes qui vous ont été confiés.")
        paragraphs.append(f"Je vous écris pour vous prévenir que je mets fin à la location de {_what(ctx)} ({address}) : "
                          f"en respectant le préavis {'d’' if months.startswith('un') else 'de '}{months} prévu au contrat, elle prendra fin {when(v, 'end_date')}. "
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
        paragraphs.append("Je mesure ce que ce changement représente pour vous, et je le regrette sincèrement. "
                          "Cette décision ne tient en rien à vous ni à la façon dont vous avez occupé le logement : "
                          "elle tient uniquement à ma situation.")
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
    """The e-mail (and letter) of a courrier. The application writes it from the options; the
    landlord's own message of « Mes modèles », if they wrote one for this kind, replaces the
    e-mail's subject and body; a text retouched by hand in the letter replaces both."""
    from app.services import user_templates  # noqa: PLC0415

    v = values_ if values_ is not None else values(letter, ctx)
    base = user_templates.builtin_values(letter.kind, v, ctx.landlord)
    output = {"accept": _accept, "refuse": _refuse, "notice": _notice, "visit": _visit, "received": _received,
              "free": _free}[letter.kind](ctx, base)
    variables = text_variables(letter.kind, ctx, v, output)
    own = user_templates.own_text(ctx.landlord, letter.kind)
    if own.get("on") and own.get("body"):
        _own_message(output, own, variables)
    else:
        _add_phrases(output, ctx, base, variables["phrases"])
    if letter.subject:
        output.subject = fill(letter.subject, ctx, v, variables)
    if letter.body:
        output.body = fill(letter.body, ctx, v, variables)
    return output


def text_variables(kind: str, ctx: Context, v: dict, output: Output | None = None) -> dict:
    """The values of the variables a text of « Mes modèles » may use (services/template_vars.py)."""
    from app.services import template_vars, user_templates  # noqa: PLC0415

    base = user_templates.builtin_values(kind, v, ctx.landlord)
    result = template_vars.letter_values(ctx, v, opts(kind, ctx))
    greeting, signature = _greeting(ctx, base), _signature(ctx, base)
    body = output.body if output is not None else ""
    if body.startswith(greeting):
        body = body[len(greeting):]
    if body.endswith(signature):
        body = body[: -len(signature)]
    result.update(salutation=greeting, signature=signature, texte_application=body.strip())
    phrases = []
    for text in user_templates.chosen_phrases(ctx.landlord, kind, v):
        try:
            phrases.append(text_template.render(text, result))
        except text_template.TemplateError:
            phrases.append(text)
    result["phrases"] = "\n\n".join(phrase for phrase in phrases if phrase)
    return result


def _own_message(output: Output, own: dict, variables: dict) -> None:
    body = own["body"]
    try:
        output.body = text_template.render(body, variables)
        if "phrases" not in text_template.names(body) and variables["phrases"]:
            signature = variables["signature"]
            if output.body.endswith(signature):
                head = output.body[: -len(signature)].rstrip("\n")
                output.body = "\n\n".join([head, variables["phrases"], signature])
            else:
                output.body = "\n\n".join([output.body, variables["phrases"]])
        if own.get("subject"):
            output.subject = text_template.render(own["subject"], variables)
    except text_template.TemplateError:  # saved before a variable disappeared: the application's text
        pass


def _add_phrases(output: Output, ctx: Context, v: dict, phrases: str) -> None:
    """The landlord's own phrases ticked for this letter, before the e-mail's signature."""
    if not phrases:
        return
    signature = _signature(ctx, v)
    if signature and output.body.endswith(signature):
        head = output.body[: -len(signature)].rstrip("\n")
        output.body = "\n\n".join([head, phrases, signature])
    else:
        output.body = "\n\n".join([output.body, phrases])


# ---------------------------------------------------------------------------------------------
# Placeholders of hand-retouched texts


def _placeholder_values(ctx: Context, v: dict) -> dict[str, str]:
    return {"first_name": ctx.first_name, "full_name": ctx.recipient_name,
            "property_name": ctx.property_.name if ctx.property_ else "", "address": _address(ctx)}


def fill(text: str, ctx: Context, v: dict, variables: dict | None = None) -> str:
    """A text retouched by hand: its variables and conditions (« {prénom} », « {si …} »), or, if
    it is not a valid template (braces typed for themselves), the four placeholders only."""
    if variables is not None and "{" in text:
        try:
            return text_template.render(text, variables)
        except text_template.TemplateError:
            pass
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
    if not ctx.has_recipient:
        result.append(("warning", "Choisissez le destinataire."))
        return result
    if not ctx.email:
        result.append(("warning", f"{ctx.recipient_name} n’a pas d’adresse e-mail : copiez le texte ou imprimez-le."))
    from app.services import user_templates  # noqa: PLC0415

    stale = user_templates.obsolete_phrases(ctx.landlord, letter.kind, v)
    if stale:
        result.append(("warning", "Phrases marquées obsolètes dans « Mes modèles », toujours ajoutées au message : vérifiez-les : "
                               + " ; ".join(f"« {text[:60]}{'…' if len(text) > 60 else ''} »" for text in stale) + "."))
    if letter.kind == "received" and ctx.docs and not ctx.docs.get("done") and v.get("state") == "auto":
        result.append(("info", "Aucune pièce n’est cochée pour ce candidat : cochez celles reçues dans l’onglet « Candidats » "
                               "du bien pour qu’elles apparaissent ici."))
    if letter.kind == "free" and not v.get("message"):
        result.append(("info", "Écrivez votre message à gauche : il s’affiche ici, avec la formule de politesse et votre signature."))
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
        delay = v.get("end_date_after")
        if delay:
            short = (delay.endswith("d") or int(delay[:-1]) < int(v.get("notice_months") or 1))
            result.append(("warning" if short else "info",
                           (f"Le délai choisi est plus court que le préavis prévu au contrat ({v.get('notice_months')} mois). "
                            if short else "")
                           + f"Fin estimée au {_fr(end)}, en comptant {DELIVERY_DAYS} jours d’acheminement : la date "
                             "exacte dépend du jour où la lettre est reçue (avis de réception)."))
        elif end and add_months(ctx.today, int(v.get("notice_months") or 1)) > end:
            result.append(("warning", "La date de fin laisse moins que le préavis prévu au contrat après l’envoi."))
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
    from app.services import civility  # noqa: PLC0415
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
    gender = ctx.gender if not ctx.cotenants else civility.UNKNOWN  # several tenants: « Madame, Monsieur »
    recipients = ([civility.addressed(tenant.name, gender), *ctx.cotenants] if tenant
                  else [civility.addressed(ctx.recipient_name, gender)] if ctx.recipient_name else [])
    if ctx.by_hand and ctx.other.get("address"):
        to_lines = ctx.other["address"].split("\n")
    else:
        to_lines = tenant_address(tenant, ctx.property_) if tenant else []
    premises = _address(ctx)
    lines = [
        Line(sender, bold=True),
        *[Line(text) for text in landlord_lines(landlord, ctx.property_)],
        Line(f"{city}, le {issued}" if city else f"Le {issued}", align="right", space_before=6),
        *[Line(name, bold=True, align="right", space_before=18 if index == 0 else 0) for index, name in enumerate(recipients)],
        *[Line(text, align="right") for text in to_lines],
        *([Line(delivery, align="right", space_before=8)] if delivery else []),
        Line(f"Objet : {output.letter_title}", bold=True, space_before=24),
        *([Line(f"Adresse de la location : {premises}")] if premises else []),
        Line(civility.salutation(gender), space_before=16),
        *[Line(paragraph, space_before=8) for paragraph in output.letter],
        Line(f"Je vous prie d’agréer, {civility.closing_address(gender)}, l’expression de mes salutations distinguées.",
             space_before=10),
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


def own_properties(session: Session, user_id: int) -> list[Property]:
    ids = user_property_ids(session, user_id)
    return list(session.exec(select(Property).where(Property.id.in_(ids)).order_by(Property.name)).all()) if ids else []


def recipients(session: Session, user_id: int, kind: str) -> list[dict]:
    """Who a letter of this kind can be sent to, among the user's properties: candidates still
    open (or chosen, for an acceptance), or the tenants whose lease has not ended."""
    ids = user_property_ids(session, user_id)
    if not ids and kind != "free":
        return []
    names = dict(session.exec(select(Property.id, Property.name).where(Property.id.in_(ids))).all())
    result = []
    if kind in CANDIDATE_KINDS or kind == "free":
        rows = session.exec(select(Candidate).where(Candidate.property_id.in_(ids)).order_by(Candidate.property_id, Candidate.name)).all()
        for row in rows:
            if row.status in ("refused", "withdrawn") and kind != "refuse":
                continue
            result.append({"value": f"c{row.id}", "label": f"{row.name} — {names.get(row.property_id, '')}"
                           + (" (candidat)" if kind == "free" else ""), "property_id": row.property_id})
    if kind in ("notice", "free"):
        today = date.today()
        rows = session.exec(select(Tenant).where(Tenant.property_id.in_(ids)).order_by(Tenant.property_id, Tenant.name)).all()
        for row in rows:
            if row.lease_end and row.lease_end < today:
                continue
            result.append({"value": f"t{row.id}", "label": f"{row.name} — {names.get(row.property_id, '')}"
                           + (" (locataire)" if kind == "free" else ""), "property_id": row.property_id})
    if kind == "free":
        rows = session.exec(select(Contact).where(Contact.user_id == user_id).order_by(Contact.display_name)).all()
        result += [{"value": f"k{row.id}", "label": row.display_name, "property_id": None} for row in rows]
    return result


def set_recipient(session: Session, letter: Letter, user_id: int, value: str) -> None:
    """« c12 »: candidate 12, « t5 »: tenant 5, « k3 »: contact 3 (free message), « »: nobody;
    only within the user's properties and contacts."""
    letter.candidate_id = letter.tenant_id = letter.contact_id = None
    if value != OTHER:
        letter.other_name = letter.other_address = letter.other_email = None
    if not value:
        return
    if value == OTHER:
        if letter.other_name is None:
            letter.other_name = ""
        return
    allowed = {item["value"]: item for item in recipients(session, user_id, letter.kind)}
    if value not in allowed:
        raise ValueError("Destinataire introuvable.")
    item = allowed[value]
    letter.property_id = item["property_id"]
    number = int(value[1:])
    if value.startswith("c"):
        letter.candidate_id = number
    elif value.startswith("t"):
        letter.tenant_id = number
    else:
        letter.contact_id = number


def set_other(session: Session, letter: Letter, user_id: int, form) -> None:
    """The recipient typed by hand (« Autre »): name, address, e-mail and, if any, the property
    the letter is about (one of the user's)."""
    from app.services.contact_points import normalize_email  # noqa: PLC0415

    letter.other_name = str(form.get("other_name", "")).strip()[:200]
    address = str(form.get("other_address", "")).replace("\r\n", "\n").strip()
    letter.other_address = "\n".join(line.strip() for line in address.split("\n") if line.strip())[:1000] or None
    email = str(form.get("other_email", "")).strip()
    if email:
        email = normalize_email(email)
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise ValueError("L’adresse e-mail du destinataire n’est pas valide.")
    letter.other_email = email[:254] or None
    raw = str(form.get("other_property", "")).strip()
    if "other_property" in form:
        if raw and (not raw.isdigit() or int(raw) not in user_property_ids(session, user_id)):
            raise ValueError("Bien introuvable.")
        letter.property_id = int(raw) if raw else None


def recipient_value(letter: Letter) -> str:
    if letter.other_name is not None and not (letter.candidate_id or letter.tenant_id or letter.contact_id):
        return OTHER
    if letter.candidate_id:
        return f"c{letter.candidate_id}"
    if letter.tenant_id:
        return f"t{letter.tenant_id}"
    return f"k{letter.contact_id}" if letter.contact_id else ""


def recipient_contact_id(session: Session, letter: Letter) -> int | None:
    """The contact whose « Échanges » the letter belongs to."""
    if letter.contact_id:
        return letter.contact_id
    if letter.candidate_id:
        candidate = session.get(Candidate, letter.candidate_id)
        return candidate.contact_id if candidate else None
    if letter.tenant_id:
        tenant = session.get(Tenant, letter.tenant_id)
        return tenant.contact_id if tenant else None
    return None


def default_title(kind: str, ctx: Context | None = None) -> str:
    base = {"accept": "Acceptation", "refuse": "Refus", "notice": "Congé", "lease": "Modèle de bail", "visit": "Visite",
            "received": "Pièces reçues", "free": "Message"}[kind]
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
        if letter.other_name is not None and "other_name" in form:
            set_other(session, letter, user.id, form)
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
                  contact_id=letter.contact_id,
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
    if letter.kind == "visit" and ctx.candidate is not None:
        v = values(letter, ctx)
        if v["visit_mode"] in ("propose", "confirm") and v["visit_date"]:
            ctx.candidate.visit_at = datetime.combine(v["visit_date"], _clock(v["visit_time"]))
            if ctx.candidate.status == "new":
                ctx.candidate.status = "visit"
            ctx.candidate.updated_at = _now()
            session.add(ctx.candidate)
    _log_exchange(session, user, letter, ctx)
    session.commit()
    return letter


def _clock(text: str):
    """« 18 h », « 18h30 », « 18:30 » → a time (18:00 when unreadable)."""
    from datetime import time  # noqa: PLC0415

    match = re.search(r"(\d{1,2})\s*(?:h|:)\s*(\d{2})?", text or "")
    if not match or int(match.group(1)) > 23:
        return time(18, 0)
    minutes = int(match.group(2) or 0)
    return time(int(match.group(1)), minutes if minutes < 60 else 0)


def _log_exchange(session: Session, user: User, letter: Letter, ctx: Context) -> None:
    """A letter marked as sent appears in the recipient's « Échanges » (outgoing e-mail)."""
    from app.models import Interaction  # noqa: PLC0415

    contact_id = recipient_contact_id(session, letter)
    if contact_id is None:
        return
    output = generate(letter, ctx)
    session.add(Interaction(contact_id=contact_id, property_id=letter.property_id, kind="email", direction="outgoing",
                            occurred_at=_now(), subject=output.subject[:500], summary=output.body[:10000],
                            source="manual", created_by=user.id))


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
    statement = (select(Letter, Property.name, Candidate.name, Tenant.name, Contact.display_name)
                 .join(Property, Property.id == Letter.property_id, isouter=True)
                 .join(Candidate, Candidate.id == Letter.candidate_id, isouter=True)
                 .join(Tenant, Tenant.id == Letter.tenant_id, isouter=True)
                 .join(Contact, Contact.id == Letter.contact_id, isouter=True)
                 .where(Letter.owner_id == user_id).order_by(Letter.updated_at.desc()))
    if property_id is not None:
        statement = statement.where((Letter.property_id == property_id) | (Letter.is_template == True))  # noqa: E712
    result: dict[str, list[dict]] = {"draft": [], "sent": [], "template": [], "lease": []}
    for letter, property_name, candidate_name, tenant_name, contact_name in session.exec(statement).all():
        row = {"letter": letter, "property": property_name,
               "recipient": candidate_name or tenant_name or contact_name or letter.other_name,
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


# ---------------------------------------------------------------------------------------------
# From a contact's « Échanges »


def for_contact(session: Session, user_id: int, contact_id: int) -> dict:
    """What can be written to a contact from their page: the kinds that fit who they are (a
    candidate, a tenant, anyone), each with the user's templates; and the drafts already begun."""
    ids = user_property_ids(session, user_id)
    names = dict(session.exec(select(Property.id, Property.name).where(Property.id.in_(ids))).all()) if ids else {}
    candidates = session.exec(select(Candidate).where(Candidate.contact_id == contact_id,
                                                      Candidate.property_id.in_(ids))).all() if ids else []
    today = date.today()
    tenants = [row for row in session.exec(select(Tenant).where(Tenant.contact_id == contact_id,
                                                                Tenant.property_id.in_(ids))).all()
               if not row.lease_end or row.lease_end >= today] if ids else []
    templates: dict[str, list[Letter]] = {}
    for row in session.exec(select(Letter).where(Letter.owner_id == user_id, Letter.is_template == True,  # noqa: E712
                                                 Letter.kind != "lease").order_by(Letter.title)).all():
        templates.setdefault(row.kind, []).append(row)
    choices: list[dict] = []

    def add(kind: str, recipient: str, where: str) -> None:
        suffix = f" — {where}" if where else ""
        choices.append({"value": f"{kind}|{recipient}|", "label": KINDS[kind] + suffix})
        for template in templates.get(kind, []):
            choices.append({"value": f"{kind}|{recipient}|{template.id}", "label": f"Modèle « {template.title} »{suffix}"})

    for candidate in candidates:
        for kind in CANDIDATE_KINDS:
            if kind == "accept" and candidate.status in ("refused", "withdrawn"):
                continue
            add(kind, f"c{candidate.id}", names.get(candidate.property_id, ""))
    for tenant in tenants:
        add("notice", f"t{tenant.id}", names.get(tenant.property_id, ""))
    add("free", f"c{candidates[0].id}" if candidates else f"t{tenants[0].id}" if tenants else f"k{contact_id}", "")
    filters = [Letter.contact_id == contact_id]
    if candidates:
        filters.append(Letter.candidate_id.in_([row.id for row in candidates]))
    if tenants:
        filters.append(Letter.tenant_id.in_([row.id for row in tenants]))
    from sqlalchemy import or_  # noqa: PLC0415

    drafts = list(session.exec(select(Letter).where(Letter.owner_id == user_id, Letter.is_template == False,  # noqa: E712
                                                    Letter.status == "draft", or_(*filters))
                               .order_by(Letter.updated_at.desc())).all())
    return {"choices": choices, "drafts": drafts}


def create_from_choice(session: Session, user: User, choice: str) -> Letter:
    """« kind|recipient|template » as offered by ``for_contact``."""
    parts = (choice or "").split("|")
    if len(parts) != 3:
        raise ValueError("Choisissez un message.")
    kind, recipient, template = parts
    return create(session, user, kind, recipient, int(template) if template.isdigit() else None)
