from config.settings import _regions


def test_regions_empty_when_unset(monkeypatch):
    monkeypatch.delenv("X_REGIONS", raising=False)
    assert _regions("X_REGIONS") == frozenset()


def test_regions_parses_comma_list(monkeypatch):
    monkeypatch.setenv("X_REGIONS", " 대전, 경북 ,, ")
    assert _regions("X_REGIONS") == {"대전", "경북"}
