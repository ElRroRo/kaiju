"""Name and address legs of the entity resolution rules (`kaiju/resolve/`).

Pure ASCII by project convention.
"""

from kaiju.resolve import names, org_match


def test_norm_folds_abbreviations_and_state_suffix():
    assert names.norm("NVIDIA CORP/CA") == names.norm("NVIDIA Corporation")


def test_name_leg_needs_the_same_normalised_name():
    assert org_match.name_leg(["NVIDIA CORP"], "NVIDIA Corporation")
    assert not org_match.name_leg(["NVIDIA CORP"], "NVIDIA Graphics Holdings LLC")


def test_geo_leg_matches_zip5_or_city_state():
    ent = [{"zip": "95051-1234", "city": "SANTA CLARA", "state": "CA"}]
    assert org_match.geo_leg(ent, [{"zip": "95051", "city": "Santa Clara", "state": "CA"}])
