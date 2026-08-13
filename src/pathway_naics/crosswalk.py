"""
NAICS / SIC lookup and industry bucketing.

Three things live here:

  1. to_sic()/to_naics()  - the Census crosswalk, for populating the SIC field
                            on API submissions that ask for one (Lendr).
  2. bucket()             - NAICS -> canonical industry bucket, so lender
                            restriction matching stops depending on whatever
                            free text the merchant happened to write on the app.
  3. describe()           - one call returning everything, for enrichment.

The crosswalk in crosswalk_data.py is generated from the Census concordance and
is authoritative. The bucket map below is hand-maintained and deliberately
conservative: a NAICS prefix is only mapped when that prefix means the bucket
and nothing else. Verticals with no distinct NAICS code (cannabis, crypto,
bail bonds, solar, adult) are intentionally absent -- there is no honest code
for them, so they stay the classifier's job via text.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .crosswalk_data import (
    NAICS_TITLES,
    NAICS_TO_SIC,
    NAICS_TO_SIC_ALL,
    SIC_TITLES,
    SIC_TO_NAICS,
)

__all__ = [
    "normalize", "to_sic", "to_sic_all", "to_naics", "title", "sic_title",
    "sector", "sector_name", "bucket", "describe", "is_valid",
]

# ---------------------------------------------------------------------------
# Vintage drift
# ---------------------------------------------------------------------------
# The crosswalk is 2002-vintage NAICS. Codes were renumbered in later vintages;
# these are the ones that actually show up in MCA deal flow. Anything not listed
# falls back to the prefix walk in _resolve(), which degrades to the 5/4/3-digit
# parent rather than returning nothing.
VINTAGE_ALIASES: Dict[str, str] = {
    # 2007+ food service renumbering
    "722511": "722110",   # Full-Service Restaurants
    "722513": "722211",   # Limited-Service Restaurants
    "722514": "722212",   # Cafeterias / Grill Buffets
    "722515": "722213",   # Snack and Nonalcoholic Beverage Bars
    "722410": "722410",   # Drinking Places (unchanged, listed for clarity)
    # 2022 retail restructure
    "455110": "452111",   # Department Stores
    "456110": "446110",   # Pharmacies and Drug Stores
    "457110": "447110",   # Gasoline Stations with Convenience Stores
    "457120": "447190",   # Other Gasoline Stations
    "459110": "451110",   # Sporting Goods Stores
    "459510": "453310",   # Used Merchandise Stores
    "459991": "453991",   # Tobacco, Electronic Cigarette and Other Smoking
    # Telecom / tech
    "517311": "517110",   # Wired Telecommunications Carriers
    "517312": "517212",   # Wireless Carriers
    "541511": "541511",
}

# ---------------------------------------------------------------------------
# NAICS prefix -> canonical industry bucket
# ---------------------------------------------------------------------------
# Longest prefix wins. Bucket names align with INDUSTRY_ALIASES in
# lenders_rules.py so _ind_match() resolves them without a second vocabulary.
BUCKET_PREFIXES: Dict[str, str] = {
    # Construction - the whole sector, and the single biggest decline driver
    "23":     "construction",
    # Transportation / trucking
    "484":    "trucking",
    "492":    "transportation",
    "4885":   "transportation",
    "48849":  "transportation",
    # Auto
    "4411":   "auto_sales",
    "4412":   "auto_sales",
    "8111":   "auto_repair",
    # Fuel retail
    "447":    "gas_station",
    # Professional services
    "5411":   "legal",
    "5412":   "accounting",
    "5416":   "consulting",
    "5418":   "consulting",
    # Money
    "522":    "financial",
    "522298": "pawn_shop",
    "522390": "check_cashing",
    "523":    "brokerage",
    "524":    "insurance",
    "531":    "real_estate",
    # Business support
    "5613":   "staffing",
    "56144":  "collections",
    "56145":  "credit_repair",
    # Food service
    "722":    "restaurant",
    # Health
    "62":     "healthcare",
    # Personal care (nail/beauty salons)
    "8121":   "salon",
    # Agriculture
    "11":     "agriculture",
    # Gambling
    "7132":   "gambling",
    # Non-profit / religious
    "813":    "nonprofit",
    # Tobacco / vape retail
    "453991": "vape",
}

# Sector names for the 2-digit rollup.
SECTOR_NAMES: Dict[str, str] = {
    "11": "Agriculture, Forestry, Fishing and Hunting",
    "21": "Mining, Quarrying, and Oil and Gas Extraction",
    "22": "Utilities",
    "23": "Construction",
    "31": "Manufacturing", "32": "Manufacturing", "33": "Manufacturing",
    "42": "Wholesale Trade",
    "44": "Retail Trade", "45": "Retail Trade",
    "48": "Transportation and Warehousing", "49": "Transportation and Warehousing",
    "51": "Information",
    "52": "Finance and Insurance",
    "53": "Real Estate and Rental and Leasing",
    "54": "Professional, Scientific, and Technical Services",
    "55": "Management of Companies and Enterprises",
    "56": "Administrative and Support and Waste Management",
    "61": "Educational Services",
    "62": "Health Care and Social Assistance",
    "71": "Arts, Entertainment, and Recreation",
    "72": "Accommodation and Food Services",
    "81": "Other Services (except Public Administration)",
    "92": "Public Administration",
}


def normalize(code: Any, width: int = 6) -> str:
    """Strip punctuation and pad. '238-220' -> '238220', '1711' -> '1711'."""
    if code is None:
        return ""
    digits = "".join(ch for ch in str(code) if ch.isdigit())
    if not digits:
        return ""
    return digits[:width].ljust(width, "0") if len(digits) < width else digits[:width]


def _resolve(naics: str) -> Optional[str]:
    """Map an arbitrary-vintage NAICS onto a code present in the crosswalk.

    Exact hit -> alias -> progressively shorter prefix. The prefix walk means a
    2022 code we've never seen still resolves to its industry-group parent
    instead of falling off a cliff.
    """
    n = normalize(naics)
    if not n:
        return None
    if n in NAICS_TO_SIC:
        return n
    alias = VINTAGE_ALIASES.get(n)
    if alias and alias in NAICS_TO_SIC:
        return alias
    for width in (5, 4, 3):
        stem = n[:width]
        matches = sorted(k for k in NAICS_TO_SIC if k.startswith(stem))
        if matches:
            return matches[0]
    return None


def is_valid(naics: Any) -> bool:
    return _resolve(naics) is not None


def to_sic(naics: Any) -> Optional[str]:
    """NAICS -> single best SIC (4-digit, zero-padded). None if unresolvable."""
    resolved = _resolve(naics)
    return NAICS_TO_SIC.get(resolved) if resolved else None


def to_sic_all(naics: Any) -> List[str]:
    """Every SIC the concordance associates with this NAICS."""
    resolved = _resolve(naics)
    return list(NAICS_TO_SIC_ALL.get(resolved, [])) if resolved else []


def to_naics(sic: Any) -> List[str]:
    """SIC -> every NAICS it splits into."""
    return list(SIC_TO_NAICS.get(normalize(sic, 4), []))


def title(naics: Any) -> Optional[str]:
    resolved = _resolve(naics)
    return NAICS_TITLES.get(resolved) if resolved else None


def sic_title(sic: Any) -> Optional[str]:
    return SIC_TITLES.get(normalize(sic, 4))


def sector(naics: Any) -> str:
    return normalize(naics)[:2]


def sector_name(naics: Any) -> Optional[str]:
    return SECTOR_NAMES.get(sector(naics))


def bucket(naics: Any) -> Optional[str]:
    """NAICS -> canonical industry bucket, longest prefix wins.

    Returns None when no prefix confidently claims the code. None means
    "no opinion", not "unrestricted" -- callers must not read it as a clearance.
    """
    n = normalize(naics)
    if not n:
        return None
    # Try the code as given, then its crosswalk-resolved form. A 2022-vintage
    # code carries a prefix the map may not know (457110 gas stations), but its
    # resolved 2002 form does (447110).
    for candidate in (n, _resolve(n)):
        if not candidate:
            continue
        for width in range(6, 1, -1):
            hit = BUCKET_PREFIXES.get(candidate[:width])
            if hit:
                return hit
    return None


def describe(naics: Any) -> Dict[str, Any]:
    """Everything known about a code, for storing on an application."""
    n = normalize(naics)
    resolved = _resolve(n)
    sic = NAICS_TO_SIC.get(resolved) if resolved else None
    return {
        "naics": n or None,
        "naics_resolved": resolved,
        "naics_title": NAICS_TITLES.get(resolved) if resolved else None,
        "sic": sic,
        "sic_title": SIC_TITLES.get(sic) if sic else None,
        "sector": sector(n) or None,
        "sector_name": sector_name(n),
        "bucket": bucket(n),
        "exact_vintage_match": bool(resolved and resolved == n),
    }
