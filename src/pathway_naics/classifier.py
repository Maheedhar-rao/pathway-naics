"""
Assign a NAICS code (and industry bucket) to a merchant from the free text we
already extract off the application.

Two stages, in order:

  1. Keyword pass  - deterministic, free, no network. Covers the verticals that
                     actually drive declines. Runs first so the high-stakes
                     answers never vary between runs.
  2. Claude pass   - only for what stage 1 doesn't claim. Optional; if the SDK
                     or API key is missing the classifier degrades to stage 1
                     rather than failing the application.

Some restricted verticals have no honest NAICS code -- cannabis, crypto, bail
bonds, adult, solar. For those the classifier returns a bucket with naics=None.
A bucket without a code is still fully usable for lender warnings, which is the
point of the exercise; it just can't populate a SIC field on an API submission.
"""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Dict, Optional

from . import crosswalk as naics_lib

log = logging.getLogger(__name__)

CLAUDE_MODEL = "claude-3-5-haiku-20241022"

# ---------------------------------------------------------------------------
# Stage 1: keyword -> (naics, bucket)
# ---------------------------------------------------------------------------
# Ordered; first match wins, so put the specific ahead of the general. naics may
# be None where no code honestly applies -- the bucket still drives warnings.
# Patterns match on word boundaries against the lowercased "name + industry" blob.
KEYWORD_RULES = [
    # --- verticals with no NAICS of their own (highest restriction stakes) ---
    (r"\b(cannabis|marijuana|dispensar\w*|\bcbd\b|\bthc\b|hemp|smoke shop|head shop)\b", None, "cannabis"),
    (r"\b(crypto\w*|bitcoin|blockchain|digital asset|nft)\b", None, "crypto"),
    (r"\b(bail bond\w*|bailbond\w*)\b", None, "bail_bonds"),
    (r"\b(adult entertainment|escort|strip club|gentlemen'?s club|adult xxx)\b", None, "adult"),
    (r"\b(solar)\b", None, "solar"),
    (r"\b(firearm\w*|gun (shop|store|range)|ammunition|ammo)\b", None, "firearms"),
    (r"\b(vape|e-?cig\w*|tobacco|cigar)\b", "453991", "vape"),

    # --- money ---
    (r"\b(pawn)\b", "522298", "pawn_shop"),
    (r"\b(check cashing|cash checking|currency exchange|money transmitt\w*|wire transfer)\b", "522390", "check_cashing"),
    (r"\b(credit repair|credit restoration|credit protection)\b", "561450", "credit_repair"),
    (r"\b(collection agenc\w*|debt collect\w*|debt buyer\w*)\b", "561440", "collections"),
    (r"\b(insurance)\b", "524210", "insurance"),
    (r"\b(mortgage|stock ?broker\w*|securities|brokerage|investment (firm|advis\w*))\b", "523120", "brokerage"),
    (r"\b(bank|banking|payday loan\w*|lending|lender\w*|financial services|merchant cash)\b", "522298", "financial"),
    (r"\b(real estate|realtor\w*|property management|house flip\w*|title compan\w*)\b", "531210", "real_estate"),

    # --- professional services ---
    (r"\b(law (firm|office)\w*|attorney\w*|lawyer\w*|legal services)\b", "541110", "legal"),
    (r"\b(accounting|accountant\w*|\bcpa\b|bookkeep\w*|tax prep\w*)\b", "541211", "accounting"),
    (r"\b(staffing|recruit\w*|employment agenc\w*|temp agenc\w*)\b", "561320", "staffing"),
    (r"\b(consult\w*|advisor\w*|advisory)\b", "541611", "consulting"),
    (r"\b(advertis\w*|marketing agenc\w*|digital marketing)\b", "541810", "consulting"),

    # --- construction trades (the single biggest decline driver) ---
    (r"\b(plumb\w*|\bhvac\b|heating and air|air condition\w*|mechanical contract\w*)\b", "238220", "construction"),
    (r"\b(electric(al|ian)\w*)\b", "238210", "construction"),
    (r"\b(roof\w*)\b", "238160", "construction"),
    (r"\b(excavat\w*|site (prep\w*|work)|grading|demolition|land clearing)\b", "238910", "construction"),
    (r"\b(concrete|masonry|foundation|paving|asphalt)\b", "238110", "construction"),
    (r"\b(paint\w*|drywall|framing|carpentry|flooring|paving)\b", "238330", "construction"),
    (r"\b(landscap\w*|lawn care|tree service)\b", "561730", "landscaping"),
    (r"\b(remodel\w*|renovat\w*|home improvement|restoration)\b", "236118", "construction"),
    (r"\b(general contract\w*|\bgc\b|contractor\w*|contracting|construction|builder\w*)\b", "236220", "construction"),

    # --- transportation ---
    (r"\b(freight broker\w*|freight forward\w*|logistics)\b", "488510", "transportation"),
    (r"\b(courier|delivery service|package delivery|parcel|last mile|delivery route|fedex|amazon dsp)\b", "492110", "transportation"),
    (r"\b(limo\w*|taxi|rideshare|black car|charter bus)\b", "485320", "transportation"),
    (r"\b(truck\w*|hauling|carrier|flatbed|dispatch|owner.operator)\b", "484121", "trucking"),
    (r"\b(transport\w*|transporation)\b", "484121", "trucking"),

    # --- auto ---
    (r"\b(auto|car|vehicle|motorcycle|boat|\brv\b) (sales|dealer\w*|dealership\w*)\b", "441110", "auto_sales"),
    (r"\b(used car\w*|car lot)\b", "441120", "auto_sales"),
    (r"\b(auto ?(repair|body|shop)|automotive( repair| body| service)?|mechanic\w*|collision|transmission|muffler|tire shop)\b", "811111", "auto_repair"),
    (r"\b(gas station\w*|fuel station\w*|petrol|truck stop)\b", "447110", "gas_station"),

    # --- food service ---
    (r"\b(bar|tavern|pub|nightclub|lounge)\b", "722410", "restaurant"),
    (r"\b(caterer\w*|catering)\b", "722320", "restaurant"),
    (r"\b(food truck|pizzeria|cafe|coffee shop|bakery|deli|diner|restaurant\w*|eatery)\b", "722511", "restaurant"),

    # --- health / personal care ---
    (r"\b(dentist\w*|dental)\b", "621210", "healthcare"),
    (r"\b(chiropract\w*)\b", "621310", "healthcare"),
    (r"\b(pharmac\w*|drug store)\b", "456110", "healthcare"),
    (r"\b(home health|nursing|medical|physician\w*|doctor\w*|clinic|healthcare|health care)\b", "621111", "healthcare"),
    (r"\b(nail salon\w*|hair salon\w*|beauty salon\w*|barber\w*|spa|\bsalon\w*)\b", "812112", "salon"),

    # --- other restricted-adjacent ---
    (r"\b(casino\w*|gambling|gaming|sportsbook)\b", "713210", "gambling"),
    (r"\b(church\w*|religious|ministry|non-?profit\w*|nonprofit\w*|charit\w*)\b", "813110", "nonprofit"),
    (r"\b(farm\w*|agricultur\w*|ranch\w*|crop|livestock|dairy)\b", "111998", "agriculture"),
    (r"\b(travel agenc\w*|tour operator)\b", "561510", "travel"),
    (r"\b(cleaning|janitorial|maid service|custodial)\b", "561720", "cleaning"),
    (r"\b(daycare|child care|childcare|preschool)\b", "624410", "childcare"),
    (r"\b(gym|fitness|crossfit|yoga studio)\b", "713940", "fitness"),
    (r"\b(liquor store\w*|wine shop|package store)\b", "445310", "retail"),
    (r"\b(grocer\w*|supermarket|convenience store|bodega)\b", "445110", "retail"),
    (r"\b(manufactur\w*|fabricat\w*|machine shop)\b", "339999", "manufacturing"),
    (r"\b(wholesal\w*|distribut\w*|import\w*|export\w*)\b", "424990", "wholesale"),
    (r"\b(e-?commerce|online (store|retail\w*)|dropship\w*)\b", "454110", "ecommerce"),

    # --- added after measuring coverage on live deal flow ---
    (r"\b(security (services|guard|systems)|alarm|surveillance)\b", "561612", "security"),
    (r"\b(hotel\w*|motel\w*|hospitality|lodging|inn)\b", "721110", "hospitality"),
    (r"\b(pest control|exterminat\w*)\b", "561710", "pest_control"),
    (r"\b(print\w*|signage|sign shop|graphics)\b", "323111", "printing"),
    (r"\b(seafood|butcher|meat market|produce market|fish market)\b", "445220", "retail"),
    (r"\b(food and beverage\w*|food service\w*|food distribut\w*)\b", "722511", "restaurant"),
    (r"\b(marketing|advertising|branding|public relations|\bpr\b)\b", "541810", "consulting"),
    (r"\b(it services|software|technology|telecom\w*|web (design|development)|information)\b", "541511", "technology"),
    (r"\b(sports|athletic|recreation|entertainment)\b", "713940", "fitness"),
    (r"\b(towing|tow truck)\b", "488410", "transportation"),
    (r"\b(moving|movers|relocation)\b", "484210", "trucking"),
    (r"\b(interior design|architect\w*|engineering firm)\b", "541410", "professional"),
    (r"\b(produce|grocery|food (product|supply|wholesale))\b", "424480", "wholesale"),
    (r"\bfood\b", "722511", "restaurant"),
    (r"\b(equipment rental|tool rental|party rental)\b", "532490", "rental"),
    (r"\b(storage|warehous\w*|fulfillment)\b", "493110", "warehousing"),
    (r"\b(education|school|tutor\w*|training|academy)\b", "611710", "education"),
    (r"\b(veterinar\w*|\bvet\b|pet (care|grooming|store))\b", "541940", "veterinary"),
    (r"\b(photograph\w*|videograph\w*|media production)\b", "541921", "media"),
    (r"\b(retail\w*|store|shop|boutique|merchandise)\b", "453998", "retail"),
    (r"\b(service\w*|professional services)\b", "561990", "services"),
]

_COMPILED = [(re.compile(p, re.I), n, b) for p, n, b in KEYWORD_RULES]

# Buckets vague enough that matching them on the business name alone is more
# likely wrong than right -- "Kakour Services Inc" doing FedEx package delivery
# is a courier, not a generic services business. These only match against the
# stated industry, never the name, so a specific rule can still claim the row.
NAME_UNSAFE_BUCKETS = {"services", "retail", "technology", "manufacturing",
                       "wholesale", "ecommerce", "media"}

_PROMPT = """You classify small businesses into NAICS codes for a commercial lender.

Business name: {name}
Stated industry: {industry}
Extra context: {extra}

Return the single most accurate 6-digit NAICS code. Use the 2022 vintage.
If the evidence is too thin to pick a 6-digit code confidently, give the best
4-digit industry group padded with zeros and lower your confidence.

Respond with ONLY a JSON object, no prose:
{{"naics": "238220", "label": "Plumbing, Heating and Air-Conditioning Contractors", "confidence": 0.0-1.0, "reasoning": "one short sentence"}}"""


def _blob(business_name: Optional[str], industry: Optional[str], extra: Optional[str]) -> str:
    return " ".join(p for p in [business_name or "", industry or "", extra or ""] if p).strip().lower()


def classify_keyword(business_name=None, industry=None, extra=None) -> Optional[Dict[str, Any]]:
    """Deterministic pass. Returns None when nothing matches."""
    text = _blob(business_name, industry, extra)
    if not text:
        return None
    industry_text = (industry or "").lower()
    for pattern, code, bucket in _COMPILED:
        m = pattern.search(text)
        if not m:
            continue
        # A hit on the stated industry is stronger evidence than a hit on the
        # business name alone -- "Precision Trucking LLC" might be a dispatcher,
        # but industry="trucking" is the merchant telling us directly.
        in_industry = bool(industry_text and pattern.search(industry_text))
        if bucket in NAME_UNSAFE_BUCKETS and not in_industry:
            continue
        return {
            "naics": code,
            "bucket": bucket,
            "confidence": 0.90 if in_industry else 0.70,
            "method": "keyword",
            "matched": m.group(0),
        }
    return None


def classify_ai(business_name=None, industry=None, extra=None) -> Optional[Dict[str, Any]]:
    """Claude fallback. Returns None if unavailable or the response is unusable."""
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        return None
    try:
        import anthropic
    except ImportError:
        log.warning("anthropic not installed; NAICS AI pass unavailable")
        return None

    prompt = _PROMPT.format(
        name=business_name or "(unknown)",
        industry=industry or "(not stated)",
        extra=extra or "(none)",
    )
    try:
        resp = anthropic.Anthropic(api_key=api_key).messages.create(
            model=CLAUDE_MODEL,
            max_tokens=300,
            messages=[{"role": "user", "content": prompt}],
        )
        raw = resp.content[0].text.strip()
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            return None
        data = json.loads(m.group(0))
    except Exception as e:
        log.warning("NAICS AI classify failed: %s", e)
        return None

    code = naics_lib.normalize(data.get("naics"))
    if not code or not naics_lib.is_valid(code):
        return None
    return {
        "naics": code,
        "bucket": naics_lib.bucket(code),
        "confidence": float(data.get("confidence") or 0.5),
        "method": "ai",
        "label": data.get("label"),
        "reasoning": data.get("reasoning"),
    }


def classify(business_name=None, industry=None, extra=None, use_ai=True) -> Dict[str, Any]:
    """Assign NAICS + bucket to a merchant.

    Always returns a dict. `naics` and `bucket` may be None, which means "no
    opinion" -- never treat that as "not restricted".
    """
    result = classify_keyword(business_name, industry, extra)
    if result is None and use_ai:
        result = classify_ai(business_name, industry, extra)
    if result is None:
        return {"naics": None, "bucket": None, "confidence": 0.0, "method": "none"}

    # A keyword rule pins the bucket by hand; trust it over the prefix map, but
    # let the crosswalk fill in everything else.
    detail = naics_lib.describe(result["naics"]) if result.get("naics") else {}
    out = {**detail, **result}
    out["bucket"] = result.get("bucket") or detail.get("bucket")
    return out


def enrich_application(app: Dict[str, Any], use_ai: bool = True) -> Dict[str, Any]:
    """Build the enrichment blob to store on an application payload."""
    return classify(
        business_name=app.get("business_name"),
        industry=app.get("industry"),
        extra=app.get("business_type") or app.get("entity_type"),
        use_ai=use_ai,
    )
