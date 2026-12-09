"""« Mes modèles »: each user's changes to the options the application offers.

The lease form and the letters come with fixed lists (suggestions to tick, optional clauses,
options and their defaults). A user can take options away, add their own and change what is
ticked by default; the changes are kept as JSON on the user (``User.template_prefs``) and laid
over the built-in lists wherever they are used:

    {"lease": {"suggest": {"heating": {"hide": ["fioul"], "add": ["poêle à pellets"]}},
               "flags": {"boiler": {"hide": false, "on": true}}},
     "letters": {"accept": {"defaults": {"reply_within": "une semaine"},
                            "hide": {"bring": ["rib"]},
                            "phrases": [{"key": "u1a2b3c4d", "text": "…", "on": true}]}}}

Built-in values are never changed: a hidden suggestion comes back when shown again, and a value
already ticked on a lease stays valid.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace

from app.models import User
from app.services import lease_doc

MAX_ADDED = 40      # own suggestions per field
MAX_PHRASES = 20    # own phrases per letter kind
PHRASE_LIMIT = 600
SUGGESTION_LIMIT = 300

# The lease fields with suggestions, as named on the lease form, grouped as on the form.
SUGGESTION_FIELDS = (
    ("Le logement", (
        ("description", "Description du logement"),
        ("rooms", "Nombre de pièces principales"),
        ("period", "Période de construction"),
        ("heating", "Chauffage"),
        ("hot_water", "Eau chaude"),
        ("private_annexes", "Annexes privatives"),
        ("common_equipment", "Équipements communs"),
        ("internet", "Technologies de l’information"),
        ("furniture_list", "Mobilier (meublé)"),
        ("works", "Travaux depuis le dernier bail"),
        ("dpe_class", "Classe du DPE"),
        ("energy_year", "Année de référence des prix de l’énergie"),
        ("max_occupants", "Nombre maximal d’occupants"),
        ("tantiemes_total", "Total des tantièmes"),
    )),
    ("Le locataire", (
        ("nationality", "Nationalité"),
        ("occupation", "Profession"),
        ("marital", "Situation de famille"),
    )),
    ("Les conditions", (
        ("charges_detail", "Détail des charges"),
        ("payment_method", "Mode de paiement"),
        ("teom_date", "Date de paiement de la TEOM"),
        ("visit_hours", "Heures de visite avant le départ"),
        ("clauses", "Clauses particulières"),
    )),
)
SUGGESTION_LABELS = {key: label for _, fields in SUGGESTION_FIELDS for key, label in fields}

# Letter options a user may set: their kind and their choices; dates, amounts and the texts
# about one person (names, addresses, facts) stay per letter.
LETTER_TYPES = ("flag", "choice", "multi")
LETTER_TEXTS = ("personal",)
# Multiple choices whose items can be taken away: words of the message, never legal grounds.
HIDEABLE = {("accept", "bring"), ("accept", "after"), ("refuse", "thanks"), ("refuse", "after"),
            ("visit", "prepare"), ("notice", "mail")}


# ---------------------------------------------------------------------------------------------
# Storage


def load(user: User | None) -> dict:
    if user is None or not user.template_prefs:
        return {}
    try:
        value = json.loads(user.template_prefs)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def store(user: User, prefs: dict) -> None:
    """Keep only what differs from the application's lists."""
    lease = prefs.get("lease") or {}
    lease = {key: value for key, value in lease.items() if value}
    letters = {kind: value for kind, value in (prefs.get("letters") or {}).items()
               if value and any(value.values())}
    result = {key: value for key, value in (("lease", lease), ("letters", letters)) if value}
    user.template_prefs = json.dumps(result, ensure_ascii=False, separators=(",", ":")) if result else None


def _key(text: str) -> str:
    return "u" + hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]


def _lines(raw: str, limit: int, most: int, label: str) -> list[str]:
    result: list[str] = []
    for line in str(raw or "").replace("\r", "").split("\n"):
        line = " ".join(line.split()).strip()
        if not line or line in result:
            continue
        if len(line) > limit:
            raise ValueError(f"{label} : une ligne dépasse {limit} caractères.")
        result.append(line)
    if len(result) > most:
        raise ValueError(f"{label} : {most} lignes au plus.")
    return result


def _getlist(form, name: str) -> list[str]:
    if hasattr(form, "getlist"):
        return [str(value) for value in form.getlist(name)]
    value = form.get(name)
    return [] if value is None else [str(item) for item in (value if isinstance(value, list) else [value])]


# ---------------------------------------------------------------------------------------------
# Lease


def suggestions(user: User | None, keep: dict | None = None) -> dict:
    """``lease_doc.SUGGESTIONS`` as this user sees them: hidden ones out, their own added. The
    values in ``keep`` (field → values already ticked on a lease) stay valid even if hidden."""
    changes = (load(user).get("lease") or {}).get("suggest") or {}
    keep = keep or {}
    result = {}
    for key, (multi, values) in lease_doc.SUGGESTIONS.items():
        change = changes.get(key) or {}
        hidden = set(change.get("hide") or [])
        shown = [value for value in values if value not in hidden or value in keep.get(key, ())]
        for value in [*(change.get("add") or []), *keep.get(key, ())]:
            if value not in shown:
                shown.append(value)
        result[key] = (multi, tuple(shown))
    return result


def clause_flags(user: User | None, keep: dict | None = None) -> dict:
    """``lease_doc.CLAUSE_FLAGS`` as this user sees them: hidden ones out (unless ticked on the
    lease, ``keep``), ticked by default as they chose."""
    changes = (load(user).get("lease") or {}).get("flags") or {}
    keep = keep or {}
    result = {}
    for key, (label, default) in lease_doc.CLAUSE_FLAGS.items():
        change = changes.get(key) or {}
        if change.get("hide") and not keep.get(key):
            continue
        result[key] = (label, bool(change["on"]) if "on" in change else default)
    return result


def lease_prefs(user: User | None) -> dict:
    """What lease_doc needs: the suggestions and the defaults of the optional clauses."""
    offered = clause_flags(user)
    return {"suggestions": suggestions(user),
            "flag_defaults": {key: offered[key][1] if key in offered else False for key in lease_doc.CLAUSE_FLAGS}}


def parse_lease(form) -> dict:
    """The lease part of the « Mes modèles » form: for each field, the built-in suggestions still
    offered (``show_<field>``) and the user's own (``add_<field>``, one per line); for each clause,
    offered (``flag_show_<key>``) and ticked by default (``flag_on_<key>``)."""
    suggest = {}
    for key, (_, values) in lease_doc.SUGGESTIONS.items():
        shown = set(_getlist(form, f"show_{key}"))
        hide = [value for value in values if value not in shown]
        limit = SUGGESTION_LIMIT if key == "clauses" else lease_doc.TEXT_FIELDS.get(key, 120)
        added = [value for value in _lines(form.get(f"add_{key}", ""), limit, MAX_ADDED, SUGGESTION_LABELS[key])
                 if value not in values]
        if hide or added:
            suggest[key] = {**({"hide": hide} if hide else {}), **({"add": added} if added else {})}
    flags = {}
    for key, (_, default) in lease_doc.CLAUSE_FLAGS.items():
        hide = form.get(f"flag_show_{key}") is None
        on = form.get(f"flag_on_{key}") is not None
        if hide or on != default:
            flags[key] = {**({"hide": True} if hide else {}), **({"on": on} if on != default else {})}
    return {"suggest": suggest, "flags": flags}


# ---------------------------------------------------------------------------------------------
# Letters


def letter_changes(user: User | None, kind: str) -> dict:
    return (load(user).get("letters") or {}).get(kind) or {}


def phrases(user: User | None, kind: str) -> list[dict]:
    return list(letter_changes(user, kind).get("phrases") or [])


def configurable(kind: str, opt) -> bool:
    return opt.type in LETTER_TYPES or opt.key in LETTER_TEXTS


def apply_letter(kind: str, options: list, user: User | None) -> list:
    """The options of a letter with this user's defaults, hidden choices and own phrases (a
    last « Vos phrases » option, ticked as they chose)."""
    from app.services.letters import Opt  # noqa: PLC0415

    changes = letter_changes(user, kind)
    defaults, hidden = changes.get("defaults") or {}, changes.get("hide") or {}
    result = []
    for opt in options:
        if opt.type == "multi" and (kind, opt.key) in HIDEABLE and hidden.get(opt.key):
            gone = set(hidden[opt.key])
            choices = tuple(choice for choice in opt.choices if choice[0] not in gone)
            opt = replace(opt, choices=choices, default=[key for key in (opt.default or []) if key not in gone])
        if opt.key in defaults and configurable(kind, opt):
            value = defaults[opt.key]
            known = [key for key, _ in opt.choices]
            if opt.type == "flag":
                opt = replace(opt, default=bool(value))
            elif opt.type == "choice" and value in known:
                opt = replace(opt, default=value)
            elif opt.type == "multi" and isinstance(value, list):
                opt = replace(opt, default=[key for key in known if key in value])
            elif opt.type in ("text", "longtext") and isinstance(value, str):
                opt = replace(opt, default=value[:opt.limit])
        result.append(opt)
    own = phrases(user, kind)
    if own:
        result.append(Opt("phrases", "À ajouter au message", "multi", tuple((item["key"], item["text"]) for item in own),
                          [item["key"] for item in own if item.get("on")], group="Vos phrases",
                          hint="Ajoutées au message avant la signature. Modifiables dans « Mes modèles »."))
    return result


def chosen_phrases(user: User | None, kind: str, values: dict) -> list[str]:
    ticked = set(values.get("phrases") or [])
    return [item["text"] for item in phrases(user, kind) if item["key"] in ticked]


def parse_letter(kind: str, options: list, form) -> dict:
    """One letter kind of the « Mes modèles » form, compared with the built-in ``options``:
    ``d_<key>`` the default (``d_<key>`` several times for a multiple choice), ``show_<key>``
    the choices still offered, ``phrase_text``/``phrase_on`` the own phrases (row by row)."""
    defaults, hide = {}, {}
    for opt in options:
        if not configurable(kind, opt):
            continue
        name = f"d_{opt.key}"
        if opt.type == "flag":
            value = form.get(name) is not None
        elif opt.type == "choice":
            value = str(form.get(name, opt.default or ""))
            if value not in [key for key, _ in opt.choices]:
                raise ValueError(f"{opt.label} : choix inconnu.")
        elif opt.type == "multi":
            picked = set(_getlist(form, name))
            value = [key for key, _ in opt.choices if key in picked]
            if (kind, opt.key) in HIDEABLE:
                shown = set(_getlist(form, f"show_{opt.key}"))
                gone = [key for key, _ in opt.choices if key not in shown]
                if gone:
                    hide[opt.key] = gone
                    value = [key for key in value if key not in gone]
        else:
            value = str(form.get(name, "")).strip()[:opt.limit]
        if value != (opt.default if opt.type != "flag" else bool(opt.default)) and \
                not (opt.type in ("text", "longtext") and value == (opt.default or "")):
            defaults[opt.key] = value
    texts = _getlist(form, "phrase_text")
    ons = set(_getlist(form, "phrase_on"))
    own, seen = [], set()
    for index, raw in enumerate(texts):
        text = " ".join(raw.split()).strip()
        if not text or text in seen:
            continue
        if len(text) > PHRASE_LIMIT:
            raise ValueError(f"Une phrase dépasse {PHRASE_LIMIT} caractères.")
        seen.add(text)
        own.append({"key": _key(text), "text": text, "on": str(index) in ons})
    if len(own) > MAX_PHRASES:
        raise ValueError(f"{MAX_PHRASES} phrases au plus par courrier.")
    return {"defaults": defaults, "hide": hide, "phrases": own}
