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
    (r"\b(mortgage|stock ?broker\w*|securities|brokerage|investment\w*)\b", "523120", "brokerage"),
    (r"\b(bank|banking|payday loan\w*|lending|lender\w*|financial services|merchant cash)\b", "522298", "financial"),
    (r"\b(real ?estate|real es?a?te\w*|real easte\w*|\brestate\b|realtor\w*|property management|house flip\w*|title compan\w*)\b", "531210", "real_estate"),

    # --- professional services ---
    (r"\b(law (firm|office|group)\w*|attorney\w*|lawyer\w*|paralegal\w*|legal|litigation)\b", "541110", "legal"),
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
    (r"\b(general contract\w*|\bgc\b|contractor\w*|contracting|construction\w*|consttruction\w*|contruction\w*|builder\w*)\b", "236220", "construction"),

    # --- transportation ---
    (r"\b(freight broker\w*|freight forward\w*|logistics)\b", "488510", "transportation"),
    (r"\b(courier|delivery service|package delivery|parcel|last mile|delivery route|fedex|amazon dsp)\b", "492110", "transportation"),
    (r"\b(limo\w*|taxi|rideshare|black car|charter bus)\b", "485320", "transportation"),
    (r"\b(truck\w*|hauling|carrier|flatbed|dispatch|owner.operator)\b", "484121", "trucking"),
    (r"\b(transport\w*|transporation)\b", "484121", "trucking"),

    # --- auto ---
    (r"\b(auto|car|vehicle|motorcycle|boat|\brv\b) (sales|dealer\w*|dealership\w*)\b", "441110", "auto_sales"),
    (r"\b(used car\w*|car lot)\b", "441120", "auto_sales"),
    (r"\b(auto ?(repair|body|shop|service)|automotive( repair| body| service)?|mechanic\w*|collision|transmission|muffler|tire shop|auto detail\w*|car detail\w*|\bdetailing\b|window tint\w*|auto tint\w*|\btinting\b)\b", "811111", "auto_repair"),
    (r"\b(gas station\w*|fuel station\w*|petrol|truck stop)\b", "447110", "gas_station"),

    # --- food service ---
    (r"\b(bar|tavern|pub|nightclub|lounge)\b", "722410", "restaurant"),
    (r"\b(caterer\w*|catering)\b", "722320", "restaurant"),
    (r"\b(food truck|pizzeria|cafe|coffee shop|bakery|deli|diner|restaurant\w*|eatery|asian fusion|sushi|ramen|taqueria|\bpho\b|hibachi|teriyaki|steakhouse)\b", "722511", "restaurant"),

    # --- health / personal care ---
    (r"\b(dentist\w*|dental)\b", "621210", "healthcare"),
    (r"\b(chiropract\w*)\b", "621310", "healthcare"),
    (r"\b(pharmac\w*|drug store)\b", "456110", "healthcare"),
    (r"\b(home health|home care|in[- ]home care|assisted living|nursing|medical|physician\w*|doctor\w*|clinic|healthcare|health care|\bhealth\b|plastic surgery|cosmetic surgery|surgeon\w*|\bmd pa\b)\b", "621111", "healthcare"),
    (r"\b(nail salon\w*|hair salon\w*|beauty salon\w*|barber\w*|spa|\bsalon\w*|beautician\w*|cosmetolog\w*|esthetic\w*|\blash\w*|\bbeauty\b|skin ?care|hair (stylist|extension|studio|lab)\w*|makeup|make-up)\b", "812112", "salon"),

    # --- other restricted-adjacent ---
    (r"\b(casino\w*|gambling|gaming|sportsbook)\b", "713210", "gambling"),
    (r"\b(church\w*|religious|ministry|non[- ]?profit\w*|nonprofit\w*|charit\w*|foundation\w*)\b", "813110", "nonprofit"),
    (r"\b(farm\w*|agricultur\w*|ranch\w*|crop|livestock|dairy)\b", "111998", "agriculture"),
    (r"\b(travel agenc\w*|tour operator)\b", "561510", "travel"),
    (r"\b(cleaning|janitorial|maid service|custodial|pressure wash\w*|power wash\w*|window cleaning)\b", "561720", "cleaning"),
    (r"\b(daycare|day care|child care|childcare|preschool|nursery school)\b", "624410", "childcare"),
    (r"\b(gym|fitness|crossfit|yoga studio)\b", "713940", "fitness"),
    (r"\b(wood ?work\w*|cabinet\w*|carpentr\w*|millwork|furniture (maker|shop)\w*)\b", "337110", "manufacturing"),
    (r"\b(cell ?phone\w*|mobile phone\w*|phone repair|wireless (store|retail\w*))\b", "449210", "retail"),
    (r"\b(camping|outdoor gear|sporting goods|bait and tackle)\b", "459110", "retail"),
    (r"\b(liquor store\w*|wine shop|package store)\b", "445310", "retail"),
    (r"\b(grocer\w*|supermarket|convenience store|bodega)\b", "445110", "retail"),
    (r"\b(manuf\w*|fabricat\w*|machine shop|metal fab\w*)\b", "339999", "manufacturing"),
    (r"\b(wholesal\w*|distribut\w*|import\w*|export\w*|trading (compan\w*|\bco\b)|trader\w*)\b", "424990", "wholesale"),
    (r"\b(e[- ]?commerce|online (store|retail\w*)|dropship\w*)\b", "454110", "ecommerce"),

    # --- added after measuring coverage on live deal flow ---
    (r"\b(security( services| guard\w*| systems| compan\w*)?|\bsecurity\b|alarm\w*|surveillance|guard service\w*)\b", "561612", "security"),
    (r"\b(hotel\w*|motel\w*|hospitality|lodging|inn)\b", "721110", "hospitality"),
    (r"\b(pest control|exterminat\w*)\b", "561710", "pest_control"),
    (r"\b(print\w*|signage|sign shop|graphics)\b", "323111", "printing"),
    (r"\b(seafood|butcher|meat market|produce market|fish market)\b", "445220", "retail"),
    (r"\b(food and beverage\w*|food service\w*|food distribut\w*)\b", "722511", "restaurant"),
    (r"\b(marketing|advertising|branding|public relations|\bpr\b)\b", "541810", "consulting"),
    (r"\b(it services|software|technology|telecom\w*|communication\w*|computer\w*|web (design|development)|information)\b", "541511", "technology"),
    (r"\b(sports|athletic|recreation|entertainment)\b", "713940", "fitness"),
    (r"\b(towing|tow truck|roadside assist\w*)\b", "488410", "transportation"),
    (r"\b(moving|movers|relocation)\b", "484210", "trucking"),
    (r"\b(interior design|architect\w*)\b", "541410", "professional"),
    (r"\bengineer\w*\b", "541330", "professional"),
    (r"\b(produce|grocery|food (product|supply|wholesale))\b", "424480", "wholesale"),

    # --- added after backfill coverage review (missing / too-narrow verticals) ---
    (r"\b(laundr\w*|laundromat|dry clean\w*|wash and fold)\b", "812320", "laundry"),
    (r"\b(sign shop\w*|sign compan\w*|sign maker\w*|signage|signs|custom sign\w*)\b", "339950", "printing"),
    (r"\b(jewel\w*|diamond\w*|gold (buyer|dealer)\w*|watch (repair|dealer)\w*)\b", "448310", "retail"),
    (r"\b(dance\w*|martial arts|karate|gymnastics)\b", "611620", "fitness"),
    (r"\b(wood ?work\w*|cabinet\w*|millwork|countertop\w*)\b", "337110", "manufacturing"),
    (r"\b(granite|marble|quartz|stone ?work\w*|stonemason\w*|natural stone)\b", "327991", "construction"),
    (r"\b(glass|glazing|window\w*)\b", "238150", "construction"),
    (r"\b(insulation|insulat\w*)\b", "238310", "construction"),
    (r"\b(\btires?\b|tire (shop|dealer|store|service|center))\b", "441330", "auto_repair"),
    (r"\b(marine|boat (repair|dealer|service|yard)|watercraft|yacht)\b", "811490", "auto_repair"),
    (r"\b(junk car\w*|cash for cars|salvage yard\w*|scrap (metal|yard)|auto salvage|recycl\w*)\b", "423930", "salvage"),
    (r"\b(propane|heating oil|fuel oil|fuel dealer\w*|petroleum|\bfuel\b)\b", "454310", "fuel"),
    (r"\b(office suppl\w*|stationery|printer ink|toner)\b", "453210", "retail"),
    (r"\b(clothing|apparel|outfitter\w*|footwear|shoe store\w*|streetwear)\b", "448140", "retail"),
    (r"\b(thrif\w*|consignment|used merchandise|resale shop\w*)\b", "453310", "retail"),
    (r"\b(beverage\w*|juice\w*|bottled water|\bwater\b|soft drink\w*|smoothie\w*)\b", "312112", "manufacturing"),
    (r"\b(event\w*|party planning|wedding planning|trade show\w*|conference organiz\w*)\b", "561920", "services"),
    (r"\b(facilit\w* (maintenance|management|support|service\w*)|building maintenance|property maintenance|handyman\w*)\b", "561210", "services"),
    (r"\b(holding compan\w*|management of (companies|enterprises)|corporate (office\w*|management)|business administration|management)\b", "551114", "management"),
    (r"\bfood\b", "722511", "restaurant"),
    (r"\b(equipment rental|tool rental|party rental)\b", "532490", "rental"),
    (r"\b(storage|warehous\w*|fulfillment)\b", "493110", "warehousing"),
    (r"\b(education|edu?cation\w*|school\w*|tutor\w*|training|academy|e[- ]?learning)\b", "611710", "education"),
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
                       "wholesale", "ecommerce", "media", "management"}

_PROMPT = """You classify small businesses into NAICS codes for a commercial lender.

Business name: {name}
Stated industry: {industry}
Extra context: {extra}
Website: {website}

The stated industry is often generic ("retail", "services"). When it is, weight
the business name and website domain more heavily -- they usually name the
actual trade.

Return the single most accurate 6-digit NAICS code. Use the 2022 vintage.
If the evidence is too thin to pick a 6-digit code confidently, give the best
4-digit industry group padded with zeros and lower your confidence.

Respond with ONLY a JSON object, no prose:
{{"naics": "238220", "label": "Plumbing, Heating and Air-Conditioning Contractors", "confidence": 0.0-1.0, "reasoning": "one short sentence"}}"""


def domain_words(website: Optional[str]) -> str:
    """Turn a website into searchable words: 'https://www.mistybbeauty.com/' -> 'mistybbeauty'.

    Strips scheme, www, TLD and path, then splits on separators. Most merchants
    who write a useless industry ("retail", "services") still give a domain that
    names what they do, so this is often the only specific signal available.
    """
    if not website:
        return ""
    w = str(website).strip().lower()
    w = re.sub(r"^[a-z]+://", "", w)
    w = re.sub(r"^www\.", "", w)
    w = w.split("/")[0].split("?")[0]
    w = re.sub(r"\.(com|net|org|co|us|biz|info|io|shop|store|llc)$", "", w)
    return " ".join(re.split(r"[^a-z0-9]+", w)).strip()


def _blob(business_name: Optional[str], industry: Optional[str], extra: Optional[str],
          website: Optional[str] = None) -> str:
    parts = [business_name or "", industry or "", extra or "", domain_words(website)]
    return " ".join(p for p in parts if p).strip().lower()


def classify_keyword(business_name=None, industry=None, extra=None,
                     website=None) -> Optional[Dict[str, Any]]:
    """Deterministic pass. Returns None when nothing matches."""
    text = _blob(business_name, industry, extra)
    if not text:
        return None
    for pattern, code, bucket in _COMPILED:
        m = pattern.search(text)
        if not m:
            continue
        # A hit on the stated industry is stronger evidence than a hit on the
        # business name alone -- "Precision Trucking LLC" might be a dispatcher,
        # but industry="trucking" is the merchant telling us directly.
        stated = (industry or "").lower()
        in_industry = bool(stated and pattern.search(stated))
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


def classify_ai(business_name=None, industry=None, extra=None,
                website=None) -> Optional[Dict[str, Any]]:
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
        website=website or "(none)",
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



# Domain rules drop the \b anchors: a domain arrives as one concatenated token
# ("joesplumbingservice"), so an anchored pattern can never match inside it.
# That looseness is only safe under two limits, applied below -- the matched text
# must be reasonably long, and only specific buckets may be claimed this way.
_COMPILED_DOMAIN = [(re.compile(p.replace(r"\b", ""), re.I), n, b)
                    for p, n, b in KEYWORD_RULES]

MIN_DOMAIN_MATCH = 5


def classify_domain(website=None) -> Optional[Dict[str, Any]]:
    """Classify from the website domain alone. Used only to resolve ambiguity.

    Merchants who write a useless industry ("retail", "services") very often
    still register a domain that names the trade, so this is the one specific
    signal left. Generic buckets are refused here -- a domain is weaker evidence
    than a stated industry, and a vague bucket claimed from a substring match is
    exactly how false lender warnings get created.
    """
    words = domain_words(website)
    if not words:
        return None
    for pattern, code, bucket in _COMPILED_DOMAIN:
        if bucket in NAME_UNSAFE_BUCKETS:
            continue
        m = pattern.search(words)
        if not m or len(m.group(0)) < MIN_DOMAIN_MATCH:
            continue
        return {
            "naics": code,
            "bucket": bucket,
            "confidence": 0.75,
            "method": "domain",
            "matched": m.group(0),
        }
    return None

def classify(business_name=None, industry=None, extra=None, use_ai=True,
             website=None) -> Dict[str, Any]:
    """Assign NAICS + bucket to a merchant.

    Always returns a dict. `naics` and `bucket` may be None, which means "no
    opinion" -- never treat that as "not restricted".
    """
    result = classify_keyword(business_name, industry, extra)
    # Ambiguous = nothing matched, or only a generic bucket did. Either way the
    # stated industry hasn't told us the trade, so try the domain.
    if result is None or result.get("bucket") in NAME_UNSAFE_BUCKETS:
        from_domain = classify_domain(website)
        if from_domain is not None:
            result = from_domain
    if result is None and use_ai:
        result = classify_ai(business_name, industry, extra, website)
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
        business_name=app.get("business_name") or app.get("business_legal_name"),
        industry=app.get("industry"),
        extra=app.get("business_type") or app.get("entity_type"),
        website=app.get("company_website") or app.get("website"),
        use_ai=use_ai,
    )
