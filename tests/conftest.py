"""Shared fixtures: no test may depend on Lähellä.fi or on the user's own files."""

import pytest

from lahella_cli import options


def _values(*codes):
    return [{"value": code, "label": f"Label of {code}"} for code in codes]


METADATA = {
    "options": {
        "hobbyTheme": _values("ht_urheilu", "ht_hyvinvointi", "ht_kulttuuri"),
        "supportTheme": _values("tt_asuminen"),
        "voluntaryTheme": _values("vt_ensiapu"),
        "hobbyFormat": _values("hm_ryhmat", "hm_harrastukset"),
        "supportFormat": _values("tm_vertaistuki"),
        "voluntaryFormat": _values("vm_vertaistuki"),
        "locale": _values("fi-FI", "sv", "en"),
        "accessibility": _values("ac_unknow", "ac_parking"),
        "gender": _values("gender", "male", "female", "other"),
        "country": [{"country": "FI", "label": "Suomi"}],
        "state": [{"country": "FI", "state": "Uusimaa", "label": "Uusimaa"}],
        "city": [
            {"country": "FI", "state": "Uusimaa", "city": city, "label": city}
            for city in ("Helsinki", "Espoo", "Vantaa")
        ],
    }
}


@pytest.fixture(autouse=True)
def options_cache(tmp_path_factory, monkeypatch):
    """Serve a few options instead of the real ones; returns the cache file."""
    path = tmp_path_factory.mktemp("cache") / "lahella-cli" / "options.json"
    monkeypatch.setattr(options, "CACHE_FILE", path)
    monkeypatch.setattr(options, "_download", lambda: METADATA)
    return path
