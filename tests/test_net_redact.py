"""Network errors land in snapshot_state.json, the logs and, on cloud nights, Drive. On 2026-12-10 an EIA 503
had written the API key into snapshot_state.json inside the URL. Pure ASCII by project convention."""
from kaiju import net


def test_query_secrets_are_redacted():
    e = net.NetError("HTTP 503 for https://api.eia.gov/v2/x/?api_key=abcdEFGH1234&frequency=weekly",
                     url="https://api.eia.gov/v2/x/?api_key=abcdEFGH1234&frequency=weekly")
    assert "abcdEFGH1234" not in str(e) and "abcdEFGH1234" not in e.url
    assert "frequency=weekly" in str(e)


def test_configured_keys_are_redacted_wherever_they_appear(monkeypatch):
    monkeypatch.setattr(net, "redact", net.redact)
    from kaiju import settings
    monkeypatch.setattr(settings, "load", lambda: {"keys": {"fred": "k3yInAPathSegment99"}})
    e = net.NetError("HTTP 400 for https://example.org/series/k3yInAPathSegment99/obs")
    assert "k3yInAPathSegment99" not in str(e)
