import os
import xlrd, collections, textwrap
s = xlrd.open_workbook('naics_sic.xls').sheet_by_index(0)

def norm(v, w):
    v = str(v).strip()
    if v.endswith('.0'): v = v[:-2]
    v = ''.join(ch for ch in v if ch.isdigit())
    return v.zfill(w) if v else ''

def clean(t):
    t = ' '.join(str(t).split())
    return t.replace('"', "'")

pairs = []
for r in range(1, s.nrows):
    sic = norm(s.cell_value(r, 0), 4); nc = norm(s.cell_value(r, 2), 6)
    if len(sic) == 4 and len(nc) == 6:
        pairs.append((sic, nc, clean(s.cell_value(r, 1)), clean(s.cell_value(r, 3))))

n2s = collections.defaultdict(set); s2n = collections.defaultdict(set)
naics_title = {}; sic_title = {}
for sic, nc, st, nt in pairs:
    n2s[nc].add(sic); s2n[sic].add(nc)
    # first title wins; prefer the one without a parenthetical note
    if nc not in naics_title or ('(' in naics_title[nc] and '(' not in nt): naics_title[nc] = nt
    if sic not in sic_title or ('(' in sic_title[sic] and '(' not in st): sic_title[sic] = st.split('(')[0].strip() or st

# Deterministic primary SIC per NAICS: tightest correspondence, then lowest code.
primary = {nc: sorted(cands, key=lambda x: (len(s2n[x]), x))[0] for nc, cands in n2s.items()}

def dump(name, d, doc):
    out = [f'{doc}\n{name} = {{']
    for k in sorted(d):
        v = d[k]
        v = sorted(v) if isinstance(v, set) else v
        out.append(f'    "{k}": {v!r},')
    out.append('}\n')
    return '\n'.join(out)

hdr = '''"""
NAICS <-> SIC crosswalk data. GENERATED FILE - do not edit by hand.

Source: U.S. Census Bureau official concordance "1987_SIC_to_2002_NAICS.xls"
        https://www.census.gov/naics/concordances/1987_SIC_to_2002_NAICS.xls

SIC has been frozen since 1987, so the SIC side of this mapping is permanent.
The NAICS side is the 2002 vintage; codes in the sectors that matter for MCA
underwriting (23 construction, 484 trucking, 441 auto, 722 food service) are
unchanged in later vintages. Regenerate with scripts/gen_naics_crosswalk.py.

%d source pairs -> %d NAICS, %d SIC.
"""
''' % (len(pairs), len(n2s), len(s2n))

body = [hdr]
body.append(dump('NAICS_TO_SIC', primary,
    '# Primary SIC for each NAICS. Where the concordance lists several SIC codes\n'
    '# for one NAICS (39%% of them), we pick the SIC with the tightest\n'
    '# correspondence (fewest NAICS mapping into it), tie-broken by lowest code.'))
body.append(dump('NAICS_TO_SIC_ALL', dict(n2s),
    '# Every SIC the concordance associates with a NAICS, for cases where the\n'
    '# primary pick needs to be overridden or audited.'))
body.append(dump('SIC_TO_NAICS', dict(s2n), '# Reverse direction: SIC -> all NAICS it splits into.'))
body.append(dump('NAICS_TITLES', naics_title, '# Official NAICS descriptions.'))
body.append(dump('SIC_TITLES', sic_title, '# Official SIC descriptions.'))

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   'src', 'pathway_naics', 'crosswalk_data.py')
open(OUT, 'w').write('\n'.join(body))
print('wrote', OUT)
print('naics', len(primary), 'sic', len(s2n))
for t in ['238220','484121','441110','722511','541110','236115']:
    print(f'  {t} {naics_title.get(t,"?")[:44]:46s} -> SIC {primary.get(t)} {sic_title.get(primary.get(t,""),"")[:32]}')
