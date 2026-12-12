from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.middleware import SecurityMiddleware


def _client(**limits):
    app = FastAPI()

    @app.get("/page")
    def page():
        return {"ok": True}

    @app.post("/change")
    def change():
        return {"ok": True}

    @app.post("/api/thing")
    def api():
        return {"ok": True}

    @app.get("/locataire/abc")
    def tenant():
        return {"ok": True}

    app.add_middleware(SecurityMiddleware, **limits)
    return TestClient(app)


def test_cross_site_changes_are_refused():
    client = _client()
    assert client.post("/change", headers={"sec-fetch-site": "same-origin"}).status_code == 200
    assert client.post("/change", headers={"sec-fetch-site": "none"}).status_code == 200
    assert client.post("/change", headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert client.post("/change", headers={"sec-fetch-site": "same-site"}).status_code == 403
    # Older browsers: the Origin header must match the host.
    assert client.post("/change", headers={"origin": "http://testserver"}).status_code == 200
    assert client.post("/change", headers={"origin": "https://evil.example"}).status_code == 403
    assert client.post("/change", headers={"origin": "null"}).status_code == 403
    # Scripts without browser headers, reads and the token API are not affected.
    assert client.post("/change").status_code == 200
    assert client.get("/page", headers={"sec-fetch-site": "cross-site"}).status_code == 200
    assert client.post("/api/thing", headers={"sec-fetch-site": "cross-site"}).status_code == 200


def test_requests_per_minute_are_limited():
    client = _client(limit=3, public_limit=2)
    assert [client.get("/page").status_code for _ in range(4)] == [200, 200, 200, 429]
    assert [client.get("/locataire/abc").status_code for _ in range(3)] == [200, 200, 429]


def test_security_headers_are_added():
    response = _client().get("/page")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "SAMEORIGIN"
    assert response.headers["referrer-policy"] == "same-origin"


def test_no_page_loads_scripts_or_styles_from_another_site(client_for):
    import re
    from pathlib import Path

    for template in Path("app/templates").rglob("*.html"):
        text = template.read_text(encoding="utf-8")
        assert not re.search(r'<(script|link)[^>]+(src|href)="(https?:)?//', text), template
    # FastAPI's generated pages would load Swagger from a CDN: they are turned off.
    client = client_for(None)
    assert client.get("/docs").status_code == 404
    assert client.get("/redoc").status_code == 404

