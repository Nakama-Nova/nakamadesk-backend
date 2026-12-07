"""Upload edge cases: issues 146, 147, 149 and 150."""

import inspect
import uuid

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from app.api.assets import upload_asset
from app.services import media_service
from tests.test_private_storage import make_item
from tests.test_public_api import png_bytes


def glb(version=2, length=None, body=b"\x00" * 16):
    length = 12 + len(body) if length is None else length
    return b"glTF" + version.to_bytes(4, "little") + length.to_bytes(4, "little") + body


def status_of(call, *args):
    with pytest.raises(HTTPException) as e:
        call(*args)
    return e.value.status_code


def test_a_decompression_bomb_is_a_bad_image_not_a_crash(monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
    assert status_of(media_service.validate, "image/png", png_bytes()) == 400


@pytest.mark.parametrize(
    "data",
    [b"glTF", glb()[:11], glb(version=9), glb(length=999), glb() + b"extra"],
)
def test_a_broken_glb_is_refused(data):
    assert status_of(media_service.validate, "model/gltf-binary", data) == 400


def test_a_whole_glb_is_accepted():
    assert media_service.validate("model/gltf-binary", glb()) == ("glb", "glb")


def test_the_publish_limit_follows_the_upload_limit(monkeypatch):
    monkeypatch.setitem(media_service.MAX_BYTES, "image", 7)
    assert media_service.publishable_max("image") == 7
    assert media_service.publishable_max("render") == 7


def test_a_content_type_with_a_trailing_newline_is_refused():
    check = media_service.validate_private_upload
    assert status_of(check, "stl", "a.stl", "model/stl\n", 10) == 400


def test_only_as_much_is_read_as_the_declared_type_allows():
    assert media_service.max_read_size("image/jpeg") == 10 * media_service.MB + 1
    assert media_service.max_read_size("model/gltf-binary") == 25 * media_service.MB + 1


def test_upload_runs_in_the_threadpool_not_on_the_event_loop():
    assert not inspect.iscoroutinefunction(upload_asset)


@pytest.mark.parametrize("sort", [2**31, -(2**31) - 1])
def test_a_sort_outside_the_column_is_a_422(auth_client: TestClient, store, sort):
    item = make_item(auth_client)
    r = auth_client.post(
        f"/items/{item['id']}/assets",
        files={"file": ("a.png", png_bytes(), "image/png")},
        data={"sort": str(sort)},
    )
    assert r.status_code == 422, r.text


def test_registering_with_a_sort_outside_the_column_is_a_422(
    auth_client: TestClient, store
):
    item = make_item(auth_client)
    r = auth_client.post(
        f"/items/{item['id']}/assets/register",
        json={"key": "k", "kind": "stl", "content_type": "model/stl", "sort": 2**31},
    )
    assert r.status_code == 422, r.text


def test_listing_files_of_a_missing_product_is_a_404(auth_client: TestClient):
    assert auth_client.get(f"/items/{uuid.uuid4()}/assets").status_code == 404
