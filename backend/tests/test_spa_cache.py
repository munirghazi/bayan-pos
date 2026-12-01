"""The SPA page is never cached and a missing build asset is a real 404 (white-screen fix)."""
import os

import pytest
from fastapi.testclient import TestClient

import main

pytestmark = pytest.mark.skipif(not os.path.isfile(os.path.join(main.FRONTEND_BUILD, "index.html")),
                                reason="frontend not built")


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        yield c


def test_index_is_not_cached(client):
    for path in ("/", "/settings", "/pos"):
        r = client.get(path)
        assert r.status_code == 200 and "text/html" in r.headers["content-type"]
        assert "no-cache" in r.headers.get("cache-control", "")


def test_old_asset_is_404_not_html(client):
    r = client.get("/assets/main-OLDHASH.js")
    assert r.status_code == 404 and "text/html" not in r.headers.get("content-type", "")
    name = next(f for f in os.listdir(os.path.join(main.FRONTEND_BUILD, "assets")) if f.endswith(".js"))
    assert client.get(f"/assets/{name}").status_code == 200
