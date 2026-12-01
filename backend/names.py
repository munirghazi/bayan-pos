"""Name normalisation for duplicate checks (suppliers, consignors, Odoo vendor matching).

«زركشات  الفن» = «زركشات الفن» = «زركـشات الفن»; أ/إ/آ = ا ; ى = ي ; ة = ه ; case-insensitive.
"""
import re

_MAP = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ـ": None,
                      "‏": None, "‎": None})


def norm_name(s: str | None) -> str:
    s = (s or "").translate(_MAP)
    s = re.sub(r"[ً-ْ]", "", s)        # harakat
    return " ".join(s.split()).casefold()
