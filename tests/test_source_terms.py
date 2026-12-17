"""Tier C sources take the FRED route (owner, 2026-11-03).

Pure ASCII by project convention.
"""

import json

from kaiju import settings, source_terms as st


def test_tier_c_is_default_off_and_carries_terms_and_flair():
    for sid, e in st.REGISTRY.items():
        card = st.setup_card(sid)
        if e["tier"] == "C":
            assert sid in st.DEFAULT_OFF and card["default_on"] is False
            assert "terms_quote" in card
            if e.get("recommended"):
                assert card["flair"] == st.RECOMMENDED_LABEL and card["flair_note"]
        else:
            assert card["default_on"] is True and card.get("licence")


def test_flair_never_claims_permission():
    for e in st.REGISTRY.values():
        note = (e.get("recommended_note") or "").lower()
        for word in ("allowed", "permitted", "licensed", "you may", "ok to"):
            assert word not in note


def test_settings_honours_registry_defaults(tmp_path, monkeypatch):
    f = tmp_path / "kaiju.local.json"
    f.write_text(json.dumps({"sources": {"imf": True}}))
    monkeypatch.setattr(settings, "PATH", str(f))
    settings._cache["mtime"] = None
    assert settings.source_enabled("yahoo") is False      # tier C, not mentioned: off
    assert settings.source_enabled("sec_edgar") is True   # tier A: on
    assert settings.source_enabled("fred") is False
    f.write_text(json.dumps({"sources": {"yahoo": True}}))
    settings._cache["mtime"] = None
    assert settings.source_enabled("yahoo") is True       # an explicit switch wins


def test_coinbase_is_excluded_from_training():
    from kaiju import registry
    assert registry.training_allowed("coinbase") is False
    assert registry.training_allowed("binance") is True
