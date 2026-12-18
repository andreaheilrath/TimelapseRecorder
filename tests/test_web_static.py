"""The committed frontend build is what the service serves (step 5.4)."""

import re

import pytest
from fastapi.testclient import TestClient

from zeitmaschine.core.config import Config
from zeitmaschine.core.scenes.format import write_data_version
from zeitmaschine.web.app import STATIC_DIR, create_app
from zeitmaschine.web.system import FakeSystem


@pytest.fixture(name="client")
def fixture_client(tmp_path):
    """The app with its default static folder, the committed build."""
    write_data_version(tmp_path)
    app = create_app(
        Config(tmp_path), FakeSystem(), boot_config=tmp_path / "none"
    )
    with TestClient(app, base_url="http://localhost") as client:
        yield client


@pytest.mark.parametrize("path", ["/", "/szenen", "/kamera", "/system"])
def test_built_index_html_answers_the_root_and_client_routes(client, path):
    response = client.get(path)

    assert response.status_code == 200
    assert response.text == (STATIC_DIR / "index.html").read_text("utf-8")
    assert '<html lang="de"' in response.text


@pytest.mark.parametrize("path", ["/", "/index.html", "/szenen"])
def test_index_html_is_revalidated_on_every_load(client, path):
    assert client.get(path).headers["cache-control"] == "no-cache"


def test_every_asset_the_built_index_html_loads_is_served(client):
    index = (STATIC_DIR / "index.html").read_text("utf-8")
    assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', index)

    assert assets
    for asset in assets:
        assert client.get(asset).status_code == 200, asset


def test_assets_are_cached_for_good_as_their_names_carry_a_hash(client):
    index = (STATIC_DIR / "index.html").read_text("utf-8")
    asset = re.search(r'src="(/assets/[^"]+)"', index).group(1)

    assert client.get(asset).headers["cache-control"] == (
        "public, max-age=31536000, immutable"
    )


def test_a_missing_asset_is_a_404_not_index_html(client):
    assert client.get("/assets/missing.js").status_code == 404
