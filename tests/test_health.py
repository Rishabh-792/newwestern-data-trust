def test_health_reports_db(client):
    assert client.get("/health").json() == {"ok": True, "db": True}
