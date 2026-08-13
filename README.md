# pathway-naics

NAICS/SIC classification and Census crosswalk for MCA underwriting.

Shared by **underwriters-paradise** and **Pathway_application** so the keyword
rules live in exactly one place. A merchant classified at form intake must land
in the same bucket when the deal is later matched — if the two drift, the lender
industry warnings disagree with the code stored on the application.

## Install

```bash
pip install "pathway-naics @ git+https://github.com/Maheedhar-rao/pathway-naics.git@main"
```

Optional extras:

```bash
pip install "pathway-naics[ai] @ git+..."   # enables the Claude fallback pass
```

The base package has **no required dependencies** — the crosswalk is generated
data and the keyword pass is stdlib regex, so importing it can never break a
consumer's deploy.

## Use

```python
import pathway_naics as naics

naics.classify(business_name="Precision Excavating LLC",
               industry="excavating & site prep")
# {'naics': '238910', 'sic': '1794', 'bucket': 'construction',
#  'naics_title': 'Site Preparation Contractors', 'confidence': 0.9,
#  'method': 'keyword', ...}

naics.to_sic("238220")   # '1796'   — NAICS is 6-digit, SIC is 4-digit; never
                         #            put one in the other's field
naics.bucket("238910")   # 'construction'
```

`classify()` runs a deterministic keyword pass first, then falls back to Claude
only if `ANTHROPIC_API_KEY` is set and the `ai` extra is installed. Pass
`use_ai=False` to force the offline path — do that anywhere the call runs per-row
or on a hot path.

## What the return values mean

- `naics` / `sic` may be `None`. Several restricted verticals (cannabis, crypto,
  bail bonds, solar, adult, firearms) have **no honest NAICS code**, so the
  classifier returns a `bucket` with `naics=None`. That is intended — the bucket
  is what drives lender restriction matching.
- `bucket=None` means **no opinion**, not "unrestricted". Never read it as a
  clearance.
- Buckets in `NAME_UNSAFE_BUCKETS` (services, retail, technology, …) are matched
  only against the stated industry, never the business name — "Kakour Services
  Inc" doing FedEx package delivery is a courier, not a generic services business.

## Crosswalk provenance

`crosswalk_data.py` is **generated** from the U.S. Census concordance
`1987_SIC_to_2002_NAICS.xls`. SIC has been frozen since 1987, so the SIC side is
permanent. The NAICS side is the 2002 vintage; later renumberings are handled by
`VINTAGE_ALIASES` plus a prefix walk, so a 2022 code still resolves.

Regenerate:

```bash
pip install xlrd
curl -O https://www.census.gov/naics/concordances/1987_SIC_to_2002_NAICS.xls
python tools_gen_crosswalk.py
```

## Changing the rules

Edit `KEYWORD_RULES` in `src/pathway_naics/classifier.py` — **here, never in a
consuming repo**. Rules are ordered and first match wins, so put specific ahead
of general. Then bump the version and re-pin both consumers.

Run `pytest` before releasing; the tests pin the crosswalk pairs and the bucket
mappings that lender matching depends on.
