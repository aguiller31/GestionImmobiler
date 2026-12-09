"""« Mes modèles »: each user's changes to the options the application offers.

The lease form and the letters come with fixed lists (suggestions to tick, optional clauses,
options and their defaults). A user can take options away, add their own and change what is
ticked by default; the changes are kept as JSON on the user (``User.template_prefs``) and laid
over the built-in lists wherever they are used:

    {"lease": {"suggest": {"heating": {"hide": ["fioul"], "add": ["poêle à pellets"]}},
               "flags": {"boiler": {"hide": false, "on": true}},
               "own": [{"key": "o1a2b3c4d", "label": "…", "text": "…", "on": true, "obsolete": false}],
               "obsolete": {"flags": ["pool"], "suggest": {"clauses": ["Le stationnement …"]}}},
     "letters": {"accept": {"defaults": {"reply_within": "une semaine"},
                            "hide": {"bring": ["rib"]},
                            "labels": {"tone": {"warm": "Chaleureux et direct"}},
                            "extra": {"tone": [{"key": "x1a2b3c4d", "label": "Amical", "like": "warm"}]},
                            "custom": [{"key": "c1a2b3c4d", "label": "Avec parking", "type": "flag",
                                        "choices": [], "default": false}],
                            "text": {"on": true, "subject": "…", "body": "{salutation}\n\n…"},
                            "phrases": [{"key": "u1a2b3c4d", "text": "…", "on": true, "obsolete": false}]}}}

An element marked obsolete (an optional clause, a suggestion, an own clause or phrase) is no longer
offered nor ticked by default; where it is still ticked (a lease or letter made before), it is shown
with a notice and left out of the document generated.

A text (own message, phrases) may use the variables of services/template_vars.py and the
conditions of services/text_template.py.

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
MAX_EXTRA = 12      # own choices per option
MAX_CUSTOM = 12     # own options per letter kind
LABEL_LIMIT = 80
TEXT_LIMIT = 8000   # own subject and message
MAX_OWN_CLAUSES = 30
OWN_CLAUSE_LIMIT = 2000
CUSTOM_TYPES = {"flag": "Case à cocher", "choice": "Liste de choix", "text": "Texte libre"}
# Choices whose key is the text written (« Bien cordialement »): an own choice is written as typed.
FREE_CHOICES = {"closing"}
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
    letters = {kind: {key: part for key, part in value.items() if part}
               for kind, value in (prefs.get("letters") or {}).items() if value and any(value.values())}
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
    old = obsolete(user)["suggest"]
    keep = keep or {}
    result = {}
    for key, (multi, values) in lease_doc.SUGGESTIONS.items():
        change = changes.get(key) or {}
        hidden = set(change.get("hide") or []) | old.get(key, set())
        shown = [value for value in values if value not in hidden or value in keep.get(key, ())]
        for value in [*(value for value in change.get("add") or [] if value not in hidden), *keep.get(key, ())]:
            if value not in shown:
                shown.append(value)
        result[key] = (multi, tuple(shown))
    return result


def clause_flags(user: User | None, keep: dict | None = None) -> dict:
    """``lease_doc.CLAUSE_FLAGS`` as this user sees them: hidden ones out (unless ticked on the
    lease, ``keep``), ticked by default as they chose."""
    changes = (load(user).get("lease") or {}).get("flags") or {}
    old = obsolete(user)["flags"]
    keep = keep or {}
    result = {}
    for key, (label, default) in lease_doc.CLAUSE_FLAGS.items():
        change = changes.get(key) or {}
        if (change.get("hide") or key in old) and not keep.get(key):
            continue
        result[key] = (label, False if key in old else bool(change["on"]) if "on" in change else default)
    return result


def own_clauses(user: User | None, keep: dict | None = None) -> list[dict]:
    """The user's own optional clauses (name on the form, text printed, ticked by default), and
    those ticked on a lease (``keep``: lease options) that the user has since removed."""
    ticked = (keep or {}).get("own_clauses") or {}
    result = [dict(item, on=False) if item.get("obsolete") else dict(item)
              for item in (load(user).get("lease") or {}).get("own") or []
              if not item.get("obsolete") or item.get("key") in ticked]
    known = {item["key"] for item in (load(user).get("lease") or {}).get("own") or []}
    for key, item in ticked.items():
        if key not in known and isinstance(item, dict):
            result.append({"key": key, "label": item.get("label", ""), "text": item.get("text", ""), "on": False})
    return result


def obsolete(user: User | None) -> dict:
    """What the user marked obsolete in the lease part: optional clauses (``flags``), suggestions
    (``suggest``: field → values) and own clauses (``own``: keys)."""
    lease = load(user).get("lease") or {}
    marked = lease.get("obsolete") or {}
    return {"flags": set(marked.get("flags") or []),
            "suggest": {key: set(values) for key, values in (marked.get("suggest") or {}).items()},
            "own": {item["key"] for item in lease.get("own") or [] if item.get("obsolete")}}


def obsolete_ticked(options: dict, user: User | None) -> list[str]:
    """The elements ticked on a lease that the user has since marked obsolete: not printed."""
    old = obsolete(user)
    result = [lease_doc.CLAUSE_FLAGS[key][0] for key in lease_doc.CLAUSE_FLAGS if key in old["flags"] and options.get(key)]
    result += [item.get("label", "") for key, item in (options.get("own_clauses") or {}).items()
               if key in old["own"] and isinstance(item, dict)]
    for key, values in (options.get("picks") or {}).items():
        result += [value for value in values if value in old["suggest"].get(key, set())]
    return result


def without_obsolete(options: dict, user: User | None) -> dict:
    """The lease options to print: the elements marked obsolete are left out, the lease itself
    keeps them ticked (``obsolete_ticked`` tells which)."""
    old = obsolete(user)
    result = dict(options)
    for key in old["flags"]:
        if key in result:
            result[key] = False
    result["own_clauses"] = {key: item for key, item in (options.get("own_clauses") or {}).items()
                             if key not in old["own"]}
    result["picks"] = {key: [value for value in values if value not in old["suggest"].get(key, set())]
                       for key, values in (options.get("picks") or {}).items()}
    return result


def lease_prefs(user: User | None) -> dict:
    """What lease_doc needs: the suggestions, the defaults of the optional clauses and the user's
    own clauses."""
    offered = clause_flags(user)
    return {"suggestions": suggestions(user),
            "flag_defaults": {key: offered[key][1] if key in offered else False for key in lease_doc.CLAUSE_FLAGS},
            "own_clauses": own_clauses(user)}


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
        if key == "clauses":
            _check_lease_texts(added)
        if hide or added:
            suggest[key] = {**({"hide": hide} if hide else {}), **({"add": added} if added else {})}
    flags = {}
    for key, (_, default) in lease_doc.CLAUSE_FLAGS.items():
        hide = form.get(f"flag_show_{key}") is None
        on = form.get(f"flag_on_{key}") is not None
        if hide or on != default:
            flags[key] = {**({"hide": True} if hide else {}), **({"on": on} if on != default else {})}
    return {"suggest": suggest, "flags": flags, "own": _parse_own_clauses(form),
            "obsolete": _parse_obsolete(form, suggest)}


def _parse_obsolete(form, suggest: dict) -> dict:
    """``flag_obsolete_<key>`` the optional clauses and ``obs_<field>`` the suggestions (built-in
    or own) marked obsolete."""
    flags = [key for key in lease_doc.CLAUSE_FLAGS if form.get(f"flag_obsolete_{key}") is not None]
    marked = {}
    for key, (_, values) in lease_doc.SUGGESTIONS.items():
        known = [*values, *((suggest.get(key) or {}).get("add") or [])]
        picked = set(_getlist(form, f"obs_{key}"))
        chosen = [value for value in known if value in picked]
        if chosen:
            marked[key] = chosen
    return {key: value for key, value in (("flags", flags), ("suggest", marked)) if value}


def _parse_own_clauses(form) -> list[dict]:
    """``own_key`` / ``own_label`` / ``own_text`` row by row, ``own_on`` the indexes ticked by
    default, ``own_obsolete`` those marked obsolete. A row without a name nor a text is dropped."""
    result, seen = [], set()
    ons, old = set(_getlist(form, "own_on")), set(_getlist(form, "own_obsolete"))
    for index, (key, label, text) in enumerate(_rows(form, "own_key", "own_label", "own_text")):
        label = _label(label, "Votre clause")
        text = str(text or "").replace("\r", "").strip()
        if not label and not text:
            continue
        if not label or not text:
            raise ValueError("Votre clause facultative : donnez un nom (la case du bail) et le texte imprimé.")
        if len(text) > OWN_CLAUSE_LIMIT:
            raise ValueError(f"« {label} » : {OWN_CLAUSE_LIMIT} caractères au plus.")
        if label in seen:
            raise ValueError(f"Deux clauses s’appellent « {label} ».")
        seen.add(label)
        _check_lease_texts([text])
        stale = str(index) in old
        result.append({"key": key if key.startswith("o") and len(key) == 9 else "o" + _key(label)[1:],
                       "label": label, "text": text, "on": str(index) in ons and not stale,
                       **({"obsolete": True} if stale else {})})
    if len(result) > MAX_OWN_CLAUSES:
        raise ValueError(f"{MAX_OWN_CLAUSES} clauses à vous au plus.")
    return result


def _check_lease_texts(texts: list[str]) -> None:
    from app.services import template_vars, text_template  # noqa: PLC0415

    known = [name for name, _, _ in template_vars.lease_catalogue()]
    for text in texts:
        try:
            text_template.check(text, known)
        except text_template.TemplateError as exc:
            raise ValueError(f"Clause « {text[:40]}… » : {exc}") from exc


# ---------------------------------------------------------------------------------------------
# Letters


def letter_changes(user: User | None, kind: str) -> dict:
    return (load(user).get("letters") or {}).get(kind) or {}


def phrases(user: User | None, kind: str) -> list[dict]:
    return list(letter_changes(user, kind).get("phrases") or [])


def configurable(kind: str, opt) -> bool:
    return opt.type in LETTER_TYPES or opt.key in LETTER_TEXTS


def extra_choices(changes: dict, key: str) -> list[dict]:
    return list((changes.get("extra") or {}).get(key) or [])


def custom_options(user: User | None, kind: str) -> list[dict]:
    return list(letter_changes(user, kind).get("custom") or [])


def own_text(user: User | None, kind: str) -> dict:
    return dict(letter_changes(user, kind).get("text") or {})


def _custom_opt(item: dict):
    from app.services.letters import Opt  # noqa: PLC0415

    kind = item.get("type")
    if kind == "choice":
        choices = tuple((choice["key"], choice["label"]) for choice in item.get("choices") or [])
        default = item.get("default") if item.get("default") in [key for key, _ in choices] else \
            (choices[0][0] if choices else "")
        return Opt(item["key"], item["label"], "choice", choices, default, group="Vos options")
    if kind == "flag":
        return Opt(item["key"], item["label"], "flag", default=bool(item.get("default")), group="Vos options")
    return Opt(item["key"], item["label"], "text", default=str(item.get("default") or ""), group="Vos options")


def _apply(kind: str, options: list, changes: dict) -> list:
    from app.services.letters import Opt  # noqa: PLC0415

    defaults, hidden, labels = changes.get("defaults") or {}, changes.get("hide") or {}, changes.get("labels") or {}
    result = []
    for opt in options:
        if opt.type in ("choice", "multi"):
            renamed = labels.get(opt.key) or {}
            choices = tuple((key, renamed.get(key) or label) for key, label in opt.choices)
            choices += tuple((item["key"], item["label"]) for item in extra_choices(changes, opt.key))
            gone = set(hidden.get(opt.key) or []) if hideable(kind, opt) else set()
            if opt.type == "choice":
                gone.discard(opt.default)
            choices = tuple(choice for choice in choices if choice[0] not in gone) or choices
            default = [key for key in (opt.default or []) if key not in gone] if opt.type == "multi" else opt.default
            opt = replace(opt, choices=choices, default=default)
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
    result += [_custom_opt(item) for item in changes.get("custom") or []]
    own = changes.get("phrases") or []
    if own:
        result.append(Opt("phrases", "À ajouter au message", "multi",
                          tuple((item["key"], ("(obsolète, non ajoutée) " if item.get("obsolete") else "") + item["text"])
                                for item in own),
                          [item["key"] for item in own if item.get("on") and not item.get("obsolete")], group="Vos phrases",
                          hint="Ajoutées au message avant la signature. Modifiables dans « Mes modèles »."))
    return result


def hideable(kind: str, opt) -> bool:
    """Choices that can be taken away: any single choice (the default stays), and the multiple
    choices that are words of the message, never legal grounds."""
    return opt.type == "choice" or (kind, opt.key) in HIDEABLE


def apply_letter(kind: str, options: list, user: User | None) -> list:
    """The options of a letter as this user set them: renamed, hidden and own choices, defaults,
    own options (« Vos options ») and own phrases (« Vos phrases »)."""
    return _apply(kind, options, letter_changes(user, kind))


def builtin_values(kind: str, values: dict, user: User | None) -> dict:
    """The values the application's text understands: an own choice becomes the built-in choice
    it behaves like (« Amical » → « Chaleureux »)."""
    changes = letter_changes(user, kind)
    result = dict(values)
    for key, items in (changes.get("extra") or {}).items():
        for item in items:
            if result.get(key) == item["key"]:
                result[key] = item["like"]
    return result


def chosen_phrases(user: User | None, kind: str, values: dict) -> list[str]:
    ticked = set(values.get("phrases") or [])
    return [item["text"] for item in phrases(user, kind) if item["key"] in ticked and not item.get("obsolete")]


def obsolete_phrases(user: User | None, kind: str, values: dict) -> list[str]:
    """The own phrases ticked on a letter that the user has since marked obsolete: left out."""
    ticked = set(values.get("phrases") or [])
    return [item["text"] for item in phrases(user, kind) if item["key"] in ticked and item.get("obsolete")]


def _label(raw, what: str) -> str:
    text = " ".join(str(raw or "").split()).strip()
    if len(text) > LABEL_LIMIT:
        raise ValueError(f"{what} : {LABEL_LIMIT} caractères au plus.")
    return text


def _rows(form, *names: str) -> list[tuple[str, ...]]:
    columns = [_getlist(form, name) for name in names]
    size = max((len(column) for column in columns), default=0)
    return [tuple(column[index] if index < len(column) else "" for column in columns) for index in range(size)]


def parse_letter(kind: str, options: list, form) -> dict:
    """One letter kind of the « Mes modèles » form, compared with the built-in ``options``:

    - ``d_<key>`` the default (several times for a multiple choice), ``show_<key>`` the choices
      still offered, ``label_<key>__<choice>`` a choice renamed;
    - ``extra_<key>_label`` / ``extra_<key>_like`` (row by row) own choices and the built-in one
      each behaves like; ``extra_<key>_key`` keeps the key of an existing one;
    - ``custom_key`` / ``custom_label`` / ``custom_type`` / ``custom_choices`` / ``custom_default``
      (row by row) own options;
    - ``text_on`` / ``text_subject`` / ``text_body`` the own message;
    - ``phrase_text`` / ``phrase_on`` / ``phrase_obsolete`` (row by row) the own phrases."""
    from app.services import text_template  # noqa: PLC0415

    defaults, hide, labels, extra = {}, {}, {}, {}
    for opt in options:
        if opt.type in ("choice", "multi"):
            renamed = {}
            for key, label in opt.choices:
                value = _label(form.get(f"label_{opt.key}__{key}", ""), opt.label)
                if value and value != label:
                    renamed[key] = value
            if renamed:
                labels[opt.key] = renamed
        if opt.type == "choice":
            known = {key for key, _ in opt.choices}
            items, seen = [], {label for _, label in opt.choices}
            for key, label, like in _rows(form, f"extra_{opt.key}_key", f"extra_{opt.key}_label",
                                          f"extra_{opt.key}_like"):
                label = _label(label, f"{opt.label} : nouveau choix")
                if not label or label in seen:
                    continue
                if opt.key in FREE_CHOICES:
                    like = label
                elif like not in known:
                    raise ValueError(f"{opt.label} : dites à quel choix « {label} » ressemble.")
                seen.add(label)
                items.append({"key": key if key.startswith("x") and len(key) == 9 else "x" + _key(label)[1:],
                              "label": label, "like": like})
            if len(items) > MAX_EXTRA:
                raise ValueError(f"{opt.label} : {MAX_EXTRA} choix ajoutés au plus.")
            if items:
                extra[opt.key] = items
        if not configurable(kind, opt):
            continue
        name = f"d_{opt.key}"
        if opt.type == "flag":
            value = form.get(name) is not None
        elif opt.type == "choice":
            value = str(form.get(name, opt.default or ""))
            if value not in [key for key, _ in opt.choices] + [item["key"] for item in extra.get(opt.key, [])]:
                raise ValueError(f"{opt.label} : choix inconnu.")
            shown = set(_getlist(form, f"show_{opt.key}"))
            if form.get(f"shown_{opt.key}") is not None:  # the « Proposé » column was on the form
                gone = [key for key, _ in opt.choices if key not in shown and key != value]
                if gone:
                    hide[opt.key] = gone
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

    custom = _parse_custom(form)
    texts = _getlist(form, "phrase_text")
    ons, old = set(_getlist(form, "phrase_on")), set(_getlist(form, "phrase_obsolete"))
    own, seen = [], set()
    for index, raw in enumerate(texts):
        text = str(raw).replace("\r", "").strip()
        if not text or text in seen:
            continue
        if len(text) > PHRASE_LIMIT:
            raise ValueError(f"Une phrase dépasse {PHRASE_LIMIT} caractères.")
        seen.add(text)
        stale = str(index) in old
        own.append({"key": _key(text), "text": text, "on": str(index) in ons and not stale,
                    **({"obsolete": True} if stale else {})})
    if len(own) > MAX_PHRASES:
        raise ValueError(f"{MAX_PHRASES} phrases au plus par courrier.")

    result = {"defaults": defaults, "hide": hide, "labels": labels, "extra": extra, "custom": custom,
              "phrases": own}
    subject = str(form.get("text_subject", "")).replace("\r", "").strip()
    body = str(form.get("text_body", "")).replace("\r", "").strip()
    if len(subject) > 300 or len(body) > TEXT_LIMIT:
        raise ValueError(f"Votre message : {TEXT_LIMIT} caractères au plus (300 pour l’objet).")
    on = form.get("text_on") is not None and bool(body)
    if body or subject:
        result["text"] = {"on": on, "subject": subject, "body": body}

    known = variable_names(kind, options, result)
    for label, source in [("Objet", subject), ("Message", body)] + [("Phrase", item["text"]) for item in own]:
        try:
            text_template.check(source, known)
        except text_template.TemplateError as exc:
            raise ValueError(f"{label} : {exc}") from exc
    return result


def variable_names(kind: str, options: list, changes: dict) -> list[str]:
    from app.services import template_vars  # noqa: PLC0415

    return [name for name, _, _ in template_vars.letter_catalogue(_apply(kind, options, changes))]


def _parse_custom(form) -> list[dict]:
    result, seen = [], set()
    for key, label, kind, choices, default in _rows(form, "custom_key", "custom_label", "custom_type",
                                                    "custom_choices", "custom_default"):
        label = _label(label, "Votre option")
        if not label:
            continue
        if label in seen:
            raise ValueError(f"Deux options s’appellent « {label} ».")
        seen.add(label)
        if kind not in CUSTOM_TYPES:
            raise ValueError(f"« {label} » : type inconnu.")
        key = key if key.startswith("c") and len(key) == 9 else "c" + _key(label)[1:]
        item = {"key": key, "label": label, "type": kind, "choices": [], "default": ""}
        if kind == "choice":
            names = _lines(choices, LABEL_LIMIT, MAX_EXTRA, f"« {label} »")
            if len(names) < 2:
                raise ValueError(f"« {label} » : donnez au moins deux choix, un par ligne.")
            item["choices"] = [{"key": "k" + _key(name)[1:], "label": name} for name in names]
            wanted = _label(default, label)
            item["default"] = next((choice["key"] for choice in item["choices"] if choice["label"] == wanted),
                                   item["choices"][0]["key"])
        elif kind == "flag":
            item["default"] = str(default).strip().lower() in ("1", "on", "oui", "true")
        else:
            item["default"] = str(default or "").strip()[:300]
        result.append(item)
    if len(result) > MAX_CUSTOM:
        raise ValueError(f"{MAX_CUSTOM} options à vous au plus par courrier.")
    return result
