"""Tests for the pathway_naics package (crosswalk + classifier)."""
import pytest

import pathway_naics as naics
from pathway_naics import classifier as nc

class TestCrosswalk:
    def test_known_pairs(self):
        # Verified against the Census concordance.
        assert naics.to_sic("238220") == "1796"   # Plumbing/HVAC contractors
        assert naics.to_sic("484121") == "4213"   # Long-distance trucking
        assert naics.to_sic("441110") == "5511"   # New car dealers
        assert naics.to_sic("541110") == "8111"   # Offices of lawyers

    def test_sic_is_four_digits(self):
        for code in ("238220", "484121", "722511", "812112", "111998"):
            sic = naics.to_sic(code)
            assert sic and len(sic) == 4 and sic.isdigit()

    def test_reverse_direction(self):
        # SIC 1711 (plumbing/HVAC) splits into several NAICS.
        got = naics.to_naics("1711")
        assert "238220" in got and len(got) > 1

    def test_normalize_strips_punctuation(self):
        assert naics.normalize("23-8220") == "238220"
        assert naics.normalize("238220") == "238220"
        assert naics.normalize("") == ""
        assert naics.normalize(None) == ""

    def test_vintage_drift_resolves(self):
        # 2012+ code absent from the 2002-vintage crosswalk.
        assert naics.to_sic("722511") == "5812"   # Full-service restaurants
        assert naics.to_sic("457110") == "5541"   # 2022 gas stations

    def test_unknown_code_returns_none_not_garbage(self):
        assert naics.to_sic("9999") is None
        assert naics.to_sic("") is None
        assert naics.to_sic(None) is None
        assert naics.is_valid("000000") is False


class TestBuckets:
    @pytest.mark.parametrize("code,expected", [
        ("238220", "construction"),
        ("238910", "construction"),   # site prep -- the case free text missed
        ("236115", "construction"),
        ("484121", "trucking"),
        ("441110", "auto_sales"),
        ("541110", "legal"),
        ("722511", "restaurant"),
        ("812112", "salon"),
        ("522298", "pawn_shop"),
    ])
    def test_bucket_mapping(self, code, expected):
        assert naics.bucket(code) == expected

    def test_bucket_resolves_modern_vintage(self):
        assert naics.bucket("457110") == "gas_station"

    def test_no_opinion_is_none(self):
        assert naics.bucket("") is None
        assert naics.bucket("9999") is None

    def test_longest_prefix_wins(self):
        # 522 is financial, but 522298 is specifically pawn shops.
        assert naics.bucket("522110") == "financial"
        assert naics.bucket("522298") == "pawn_shop"


class TestClassifier:
    @pytest.mark.parametrize("name,industry,bucket", [
        ("Precision Excavating LLC", "excavating & site prep", "construction"),
        ("ABC Trucking", "1 truck transportation/trucking", "trucking"),
        ("Smith & Assoc", "law firm", "legal"),
        ("Bay Auto", "used auto dealer", "auto_sales"),
        ("Elite Nails", "nail salon", "salon"),
        ("Metro", "logistics", "transportation"),
        ("Joe's", "restaurant", "restaurant"),
        ("Fix It", "autobody repair", "auto_repair"),
    ])
    def test_keyword_pass(self, name, industry, bucket):
        assert nc.classify(name, industry, use_ai=False)["bucket"] == bucket

    def test_verticals_without_naics_still_bucket(self):
        # No honest NAICS exists for these; the bucket is what matters.
        for industry, bucket in [("dispensary", "cannabis"), ("solar installation", "solar"),
                                 ("bail bonds", "bail_bonds")]:
            got = nc.classify("Acme", industry, use_ai=False)
            assert got["bucket"] == bucket
            assert got["naics"] is None

    def test_industry_hit_scores_higher_than_name_only(self):
        by_industry = nc.classify("Acme LLC", "trucking", use_ai=False)
        by_name = nc.classify("Acme Trucking LLC", "", use_ai=False)
        assert by_industry["confidence"] > by_name["confidence"]

    def test_no_signal_returns_no_opinion(self):
        got = nc.classify("", "", use_ai=False)
        assert got["bucket"] is None and got["confidence"] == 0.0

    def test_generic_bucket_never_matches_on_name_alone(self):
        # "Kakour Services Inc" doing FedEx package delivery is a courier, not a
        # generic services business -- and `services` isn't warnable, so getting
        # this wrong silently drops the transportation restrictions.
        got = nc.classify("Kakour Services Inc", "FedEx package delivery", use_ai=False)
        assert got["bucket"] == "transportation"

    def test_specific_industry_beats_generic_name(self):
        assert nc.classify("ABC Services LLC", "trucking", use_ai=False)["bucket"] == "trucking"
        assert nc.classify("Retail Corp", "construction", use_ai=False)["bucket"] == "construction"

    def test_generic_bucket_still_matches_on_industry(self):
        got = nc.classify("Generic Inc", "professional services", use_ai=False)
        assert got["bucket"] == "services"

    def test_classify_carries_sic_through(self):
        got = nc.classify("Acme", "plumbing", use_ai=False)
        assert got["naics"] == "238220" and got["sic"] == "1796"

    @pytest.mark.parametrize("name,industry,bucket", [
        # Verticals / broadenings added after reviewing backfill coverage.
        ("Squeaky Klean Laundromat LLC", "Laundry", "laundry"),
        ("Thunderstruck Signs", "sign company", "printing"),
        ("North America Diamonds LLC", "Jewelry", "retail"),
        ("Dance Dynamics Inc", "Dance", "fitness"),
        ("Radius Woodworks LLC", "wood working", "manufacturing"),
        ("Fulton County Stoneworks", "granite countertops", "manufacturing"),
        ("Fulton County Stoneworks", "stone quarry", "construction"),
        ("Innovations Holdings", "Windows & Glass", "construction"),
        ("Bullard Tire LLC", "Tire Dealer", "auto_repair"),
        ("Ramsey Security Inc", "Security", "security"),
        ("Leon I Behar PC", "Legal", "legal"),
        ("AXYS LLC", "Engineering", "professional"),
        ("New Life Detailing LLC", "Detailing", "auto_repair"),
        ("Cirami", "Clothing", "retail"),
        ("Global Trust Beverage Co", "Beverages", "manufacturing"),
        ("FGI Global Group Inc", "Management of Companies and Enterprises", "management"),
        ("Gas Solutions Plus", "Gas and propane", "fuel"),
    ])
    def test_expanded_vertical_coverage(self, name, industry, bucket):
        assert nc.classify(name, industry, use_ai=False)["bucket"] == bucket

    def test_construction_plural_and_typo(self):
        # "constructions" (trailing s) and "consttruction" (double-t) used to miss.
        assert nc.classify("Gaven LLC", "constructions", use_ai=False)["bucket"] == "construction"
        assert nc.classify("Caromark Building Group", "consttruction", use_ai=False)["bucket"] == "construction"




class TestWebsiteSignal:
    """The website resolves merchants who state a useless industry."""

    def test_domain_words_strips_scheme_www_tld_and_path(self):
        assert naics.domain_words("https://www.mistybbeauty.com/x?y=1") == "mistybbeauty"
        assert naics.domain_words("www.newlifedetailing.com") == "newlifedetailing"
        assert naics.domain_words("") == ""
        assert naics.domain_words(None) == ""

    def test_domain_resolves_a_generic_stated_industry(self):
        got = naics.classify("Generic Co", "retail",
                             website="https://joesplumbingservice.com", use_ai=False)
        assert got["bucket"] == "construction"
        assert got["method"] == "domain"

    def test_stated_industry_beats_the_domain(self):
        # A specific stated industry is stronger evidence than a domain; the
        # domain must never override what the merchant told us directly.
        got = naics.classify("Real Trucker", "trucking",
                             website="https://joesplumbingservice.com", use_ai=False)
        assert got["bucket"] == "trucking"

    def test_domain_never_claims_a_generic_bucket(self):
        # Substring matching on a domain is loose; letting it claim a vague
        # bucket is how false lender warnings get created.
        got = naics.classify_domain("https://someretailstore.com")
        assert got is None or got["bucket"] not in naics.NAME_UNSAFE_BUCKETS

    def test_short_domain_matches_are_ignored(self):
        assert naics.classify_domain("https://gc.com") is None

    def test_no_website_changes_nothing(self):
        a = naics.classify("Acme", "trucking", use_ai=False)
        b = naics.classify("Acme", "trucking", website=None, use_ai=False)
        assert a["bucket"] == b["bucket"] == "trucking"


class TestKeywordGapFixes:
    @pytest.mark.parametrize("industry,bucket", [
        ("auto service", "auto_repair"),
        ("home care services", "healthcare"),
        ("assisted living", "healthcare"),
        ("day care", "childcare"),
        ("wood working", "manufacturing"),
        ("cell phones", "retail"),
    ])
    def test_previously_unclassified_terms(self, industry, bucket):
        assert naics.classify("Acme", industry, use_ai=False)["bucket"] == bucket
