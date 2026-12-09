"""Texts written by the user, with variables and conditions (« Mes modèles »).

The syntax is meant to be typed by a landlord, in French:

    Bonjour {prénom},
    {si situation contient étudiant}Pensez à votre certificat de scolarité.{fin}
    {si garantie = Visale}Merci d’ajouter votre visa Visale.
    {sinon si non garant}Un garant renforcerait votre dossier.
    {sinon}Merci de transmettre les pièces de votre garant.{fin}
    Le loyer sera de {loyer} par mois.

- ``{nom}`` inserts a variable (accents, case, spaces and dashes in the name ignored);
- ``{si …}`` … ``{sinon si …}`` … ``{sinon}`` … ``{fin}`` keeps one branch; branches nest;
- a condition is ``variable`` (filled, ticked, « oui »), ``non variable``, ``variable = valeur``,
  ``variable != valeur``, ``variable contient valeur``, ``variable > nombre``, ``variable < nombre``,
  joined by ``et`` / ``ou`` (``et`` first); values compared without accents nor case, and a choice
  matches its key or its label;
- ``{{`` and ``}}`` write braces; the former ``[prénom]``, ``[nom]``, ``[bien]``, ``[adresse]`` still work.

Nothing is evaluated as code: a text is parsed into a small tree once and rendered with plain
values (str, bool, int, float, list of str, or a Choice). Errors name the line and what is wrong.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

MAX_TEXT = 20_000
MAX_DEPTH = 12


class TemplateError(ValueError):
    pass


@dataclass(frozen=True)
class Choice:
    """A chosen value: its key (for conditions) and its label (for the text)."""
    key: str
    label: str

    def __str__(self) -> str:
        return self.label


def plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text).lower()).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", text).strip()


def name_key(name: str) -> str:
    """« Prénom », « date-début », « date début » → « prenom », « date_debut »."""
    return re.sub(r"[^a-z0-9]+", "_", plain(name)).strip("_")


OLD_PLACEHOLDERS = {"[prénom]": "{prénom}", "[nom]": "{nom}", "[bien]": "{bien}", "[adresse]": "{adresse}"}

# ---------------------------------------------------------------------------------------------
# Parsing

_TOKEN = re.compile(r"\{\{|\}\}|\{([^{}\n]*)\}")
_STANDALONE = re.compile(r"^\s*(\{\s*(si\s[^{}]*|sinon(\s+si\s[^{}]*)?|fin)\s*\}\s*)+$", re.IGNORECASE)
_MARK = "\x00"  # where a condition stood: a line left empty by it is dropped


@dataclass
class _Text:
    text: str


@dataclass
class _Var:
    name: str
    line: int


@dataclass
class _If:
    branches: list[tuple[object | None, list]] = field(default_factory=list)  # (condition or None for « sinon », body)


def _line_of(source: str, position: int) -> int:
    return source.count("\n", 0, position) + 1


def parse(source: str) -> list:
    if len(source) > MAX_TEXT:
        raise TemplateError(f"Texte trop long ({MAX_TEXT} caractères au plus).")
    for old, new in OLD_PLACEHOLDERS.items():
        source = source.replace(old, new)
    # A line holding only « {si …} », « {sinon} » or « {fin} » leaves no line of its own.
    lines = source.replace("\r", "").split("\n")
    source = "".join(line + ("" if _STANDALONE.match(line) else "\n") if index < len(lines) - 1 else line
                     for index, line in enumerate(lines))
    root: list = []
    stack: list[tuple[_If, list, int]] = []  # open « si », the body being filled, its line
    current = root
    position = 0
    for match in _TOKEN.finditer(source):
        if match.start() > position:
            current.append(_Text(source[position:match.start()]))
        position = match.end()
        token = match.group(0)
        if token in ("{{", "}}"):
            current.append(_Text(token[0]))
            continue
        inner = (match.group(1) or "").strip()
        line = _line_of(source, match.start())
        word = plain(inner)
        if word.startswith("si ") or word == "si":
            if len(stack) >= MAX_DEPTH:
                raise TemplateError(f"Ligne {line} : trop de « si » imbriqués.")
            node = _If()
            condition = _condition(inner[2:].strip(), line)
            node.branches.append((condition, []))
            current.append(node)
            stack.append((node, node.branches[-1][1], line))
            current = node.branches[-1][1]
        elif word.startswith("sinon si "):
            if not stack:
                raise TemplateError(f"Ligne {line} : « {{sinon si}} » sans « {{si}} » avant.")
            node = stack[-1][0]
            if node.branches[-1][0] is None:
                raise TemplateError(f"Ligne {line} : « {{sinon si}} » après « {{sinon}} ».")
            node.branches.append((_condition(inner.split(None, 2)[2] if len(inner.split(None, 2)) == 3 else "", line), []))
            current = node.branches[-1][1]
        elif word == "sinon":
            if not stack:
                raise TemplateError(f"Ligne {line} : « {{sinon}} » sans « {{si}} » avant.")
            node = stack[-1][0]
            if node.branches[-1][0] is None:
                raise TemplateError(f"Ligne {line} : deux « {{sinon}} » pour le même « {{si}} ».")
            node.branches.append((None, []))
            current = node.branches[-1][1]
        elif word == "fin":
            if not stack:
                raise TemplateError(f"Ligne {line} : « {{fin}} » sans « {{si}} » avant.")
            stack.pop()
            current = stack[-1][0].branches[-1][1] if stack else root
        elif not inner:
            raise TemplateError(f"Ligne {line} : accolades vides « {{}} ».")
        else:
            current.append(_Var(inner, line))
    if position < len(source):
        current.append(_Text(source[position:]))
    if stack:
        raise TemplateError(f"Ligne {stack[-1][2]} : « {{si}} » sans « {{fin}} ».")
    return root


# A condition: list of « ou » groups, each a list of « et » terms (negated, name, operator, value).
_TERM = re.compile(r"^(?P<name>.+?)\s*(?P<op>!=|≠|>=|<=|=|>|<|\s+ne\s+contient\s+pas\s+|\s+contient\s+)\s*(?P<value>.+)$",
                   re.IGNORECASE)


def _condition(text: str, line: int):
    if not text.strip():
        raise TemplateError(f"Ligne {line} : condition vide après « si ».")
    groups = []
    for part in re.split(r"\s+ou\s+", text.strip(), flags=re.IGNORECASE):
        terms = []
        for term in re.split(r"\s+et\s+", part.strip(), flags=re.IGNORECASE):
            term = term.strip()
            negated = False
            if plain(term).startswith("non "):
                negated, term = True, term[4:].strip()
            match = _TERM.match(term)
            if match:
                op = plain(match.group("op"))
                op = {"≠": "!=", "contient": "contient", "ne contient pas": "!contient"}.get(op, op) or "!="
                name, value = match.group("name").strip(), match.group("value").strip().strip("\"'«» ")
                if not value:
                    raise TemplateError(f"Ligne {line} : valeur manquante dans « {term} ».")
            elif re.search(r"(!=|≠|>=|<=|=|>|<|contient)\s*$", term, re.IGNORECASE):
                raise TemplateError(f"Ligne {line} : valeur manquante dans « {term} ».")
            else:
                op, name, value = None, term, ""
            if not name:
                raise TemplateError(f"Ligne {line} : condition « {text} » incomplète.")
            terms.append((negated, name, op, value))
        groups.append(terms)
    return groups


def names(source: str) -> set[str]:
    """Every variable a text uses (normalized), for the check against the known ones."""
    found: set[str] = set()

    def walk(nodes):
        for node in nodes:
            if isinstance(node, _Var):
                found.add(name_key(node.name))
            elif isinstance(node, _If):
                for condition, body in node.branches:
                    for group in condition or []:
                        for _, name, _, _ in group:
                            found.add(name_key(name))
                    walk(body)

    walk(parse(source))
    return found


def check(source: str, known) -> None:
    """TemplateError for a syntax error or a variable that does not exist."""
    known = {name_key(name) for name in known}
    unknown = sorted(name for name in names(source) if name not in known)
    if unknown:
        raise TemplateError("Variable inconnue : " + ", ".join(f"{{{name}}}" for name in unknown)
                            + ". Voir la liste des variables.")


# ---------------------------------------------------------------------------------------------
# Rendering


def _as_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "oui" if value else "non"
    if isinstance(value, (list, tuple)):
        items = [_as_text(item) for item in value if _as_text(item)]
        return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " et " + items[-1] if items else ""
    return str(value)


def _truthy(value) -> bool:
    if isinstance(value, Choice):
        return plain(value.key) not in ("", "non", "none", "aucune", "aucun", "no")
    if isinstance(value, str):
        return plain(value) not in ("", "non", "aucune", "aucun", "0")
    return bool(value)


def _matches(value, expected: str) -> bool:
    wanted = plain(expected)
    if isinstance(value, Choice):
        return wanted in (plain(value.key), plain(value.label))
    if isinstance(value, bool):
        return wanted in (("oui", "vrai", "1") if value else ("non", "faux", "0"))
    return plain(_as_text(value)) == wanted


def _number(value) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = plain(_as_text(value)).replace(" ", "").replace("eur", "").replace("€", "").replace(",", ".")
    try:
        return float(re.sub(r"[^0-9.\-]", "", text) or "x")
    except ValueError:
        return None


_DATE = re.compile(r"^\s*(\d{1,2})/(\d{1,2})/(\d{4})\s*$")


def _date_number(text: str) -> float | None:
    """« 01/09/2026 » → its day number, to compare with a date variable."""
    from datetime import date  # noqa: PLC0415

    match = _DATE.match(text)
    if not match:
        return None
    try:
        return float(date(int(match.group(3)), int(match.group(2)), int(match.group(1))).toordinal())
    except ValueError:
        return None


def _equal(value, expected: str) -> bool:
    if isinstance(value, Raw):
        if plain(value.text) == plain(expected):
            return True
        wanted = _date_number(expected) if _DATE.match(expected) else _number(expected)
        return wanted is not None and _number(value.value) == wanted
    return _matches(value, expected)


def _test(term, values: dict) -> bool:
    negated, name, operator, expected = term
    value = values.get(name_key(name))
    if operator is None:
        result = _truthy(value.value if isinstance(value, Raw) else value)
    elif operator in ("=", "!="):
        result = _equal(value, expected) if not isinstance(value, (list, tuple)) else \
            len(value) == 1 and _equal(value[0], expected)
        result = result if operator == "=" else not result
    elif operator in ("contient", "!contient"):
        items = value if isinstance(value, (list, tuple)) else [value]
        result = any(_equal(item, expected) or plain(expected) in plain(_as_text(item)) for item in items)
        result = result if operator == "contient" else not result
    else:
        is_date = bool(_DATE.match(expected))
        left = _number(value.value if isinstance(value, Raw) else value)
        right = _date_number(expected) if is_date else _number(expected)
        if is_date != (isinstance(value, Raw) and isinstance(value.value, int) and value.value > 100_000):
            right = None  # a date compared with a number, or the reverse: false
        result = left is not None and right is not None and {
            ">": left > right, "<": left < right, ">=": left >= right, "<=": left <= right}[operator]
    return not result if negated else result


@dataclass(frozen=True)
class Raw:
    """A value already written (money, dates…) kept as is in the text but usable as a number."""
    text: str
    value: object

    def __str__(self) -> str:
        return self.text


def render(source: str, values: dict, strict: bool = False) -> str:
    """The text with its variables and the branches whose condition holds. An unknown variable is
    left visible (« {nom} ») unless ``strict``. Lines left empty by a condition are dropped and
    paragraphs keep one blank line between them."""
    values = {name_key(key): value for key, value in values.items()}

    def walk(nodes) -> str:
        out = []
        for node in nodes:
            if isinstance(node, _Text):
                out.append(node.text)
            elif isinstance(node, _Var):
                key = name_key(node.name)
                if key in values:
                    out.append(_as_text(values[key]))
                elif strict:
                    raise TemplateError(f"Ligne {node.line} : variable inconnue {{{node.name}}}.")
                else:
                    out.append("{" + node.name + "}")
            else:
                out.append(_MARK)
                for condition, body in node.branches:
                    if condition is None or any(all(_test(term, values) for term in group) for group in condition):
                        out.append(walk(body))
                        break
        return "".join(out)

    text = walk(parse(source))
    text = "\n".join(line for line in text.split("\n") if not (_MARK in line and not line.replace(_MARK, "").strip()))
    text = text.replace(_MARK, "")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
