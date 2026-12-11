"""Sign in with Google: real RS256 tokens, signed by a key made for the test."""

import time
import uuid
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.core import ratelimit
from app.core.config import settings
from app.models.customer_account import CustomerAccount
from app.services import google_signin_service

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def google(monkeypatch):
    ratelimit.reset()
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "shop.apps.test")
    monkeypatch.setattr(
        google_signin_service._keys,
        "get_signing_key_from_jwt",
        lambda token: SimpleNamespace(key=KEY.public_key()),
    )


def accounts(db, email):
    return db.query(CustomerAccount).filter(CustomerAccount.email == email).count()


def token(key=KEY, **change):
    claims = {
        "iss": "https://accounts.google.com",
        "aud": "shop.apps.test",
        "exp": int(time.time()) + 300,
        "email": "Asha@gmail.com",
        "email_verified": True,
        "name": "Asha",
    }
    claims.update(change)
    return jwt.encode(claims, key, algorithm="RS256")


def send(client, credential, **more):
    return client.post("/account/google", json={"credential": credential, **more})


def test_first_time_needs_the_terms_then_signs_in(client, db):
    email = f"asha{uuid.uuid4().hex[:8]}@gmail.com"
    mine = token(email=email.capitalize())
    assert send(client, mine).status_code == 422
    made = send(client, mine, accept_terms=True)
    assert made.status_code == 200 and made.json()["is_new_account"] is True
    again = send(client, mine)
    assert again.status_code == 200 and again.json()["is_new_account"] is False
    me = client.get(
        "/account/me",
        headers={"Authorization": f"Bearer {again.json()['access_token']}"},
    )
    assert me.json()["email"] == email and me.json()["name"] == "Asha"
    assert accounts(db, email) == 1


@pytest.mark.parametrize(
    "bad",
    [
        {"key": OTHER_KEY},  # not signed by Google
        {"aud": "someone-else.apps.test"},  # made for another website
        {"iss": "https://evil.test"},
        {"exp": 1},
        {"email_verified": False},
        {"email": "nobody.here@yahoo.com"},  # Google cannot vouch for this address
    ],
)
def test_a_token_we_should_not_trust_is_refused(client, db, bad):
    email = f"no{uuid.uuid4().hex[:8]}@gmail.com"
    claims = {"email": email, **bad}
    assert send(client, token(**claims), accept_terms=True).status_code == 400
    assert accounts(db, claims["email"]) == 0


def test_a_company_address_on_google_is_fine(client):
    credential = token(email="ravi@teakco.in", hd="teakco.in")
    assert send(client, credential, accept_terms=True).status_code == 200


def test_off_until_the_client_id_is_set(client, monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "")
    assert send(client, token()).status_code == 503
