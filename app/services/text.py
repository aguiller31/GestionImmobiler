import re
import unicodedata


_APOSTROPHES = str.maketrans({"’": "'", "‘": "'", "`": "'"})


def normalize(value: str) -> str:
    value = value.translate(_APOSTROPHES).casefold().strip()
    value = "".join(
        character
        for character in unicodedata.normalize("NFKD", value)
        if not unicodedata.combining(character)
    )
    value = value.replace("_", " ").replace("-", " ")
    return re.sub(r"\s+", " ", value).strip()
