"""
pathway_naics — NAICS/SIC classification and crosswalk for MCA underwriting.

Shared by underwriters-paradise (deal matching, lender warnings, Lendr SIC field)
and Pathway_application (classification at form intake). It exists as a package
so the keyword rules live in exactly one place: a merchant classified at intake
must land in the same bucket when the deal is matched, or the lender warnings
disagree with the stored code.

Typical use at intake:

    import pathway_naics as naics
    result = naics.classify(business_name="Precision Excavating LLC",
                            industry="excavating & site prep")
    # -> {"naics": "238910", "sic": "1794", "bucket": "construction", ...}

Typical use when a code is already known:

    naics.to_sic("238220")   # -> "1796"
    naics.bucket("238910")   # -> "construction"

The crosswalk is generated from the U.S. Census concordance and is authoritative.
The keyword rules in classifier.py are hand-maintained — change them here, never
in a consuming repo.
"""
from .classifier import (
    KEYWORD_RULES,
    NAME_UNSAFE_BUCKETS,
    classify,
    classify_ai,
    classify_domain,
    classify_keyword,
    domain_words,
    enrich_application,
)
from .crosswalk import (
    BUCKET_PREFIXES,
    SECTOR_NAMES,
    bucket,
    describe,
    is_valid,
    normalize,
    sector,
    sector_name,
    sic_title,
    title,
    to_naics,
    to_sic,
    to_sic_all,
)

__version__ = "0.3.0"

__all__ = [
    # classification
    "classify", "classify_keyword", "classify_ai", "classify_domain",
    "domain_words", "enrich_application",
    "KEYWORD_RULES", "NAME_UNSAFE_BUCKETS",
    # crosswalk
    "to_sic", "to_sic_all", "to_naics", "title", "sic_title", "normalize",
    "sector", "sector_name", "bucket", "describe", "is_valid",
    "BUCKET_PREFIXES", "SECTOR_NAMES",
    "__version__",
]
