import base64
import hashlib

import httpx
import jwt
import pytest
import respx
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat

from auth.app_jwt import PemAppJwtSigner
from cli.appinfo import describe_app


@pytest.fixture
def key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def pem(key) -> str:
    return key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode()


@respx.mock
def test_describe_app_reports_ids_permissions_installations_and_uses_client_id_as_issuer(key):
    app_route = respx.get("https://api.github.com/app").mock(
        return_value=httpx.Response(200, json={
            "id": 6036930, "slug": "my-app", "name": "My App", "owner": {"login": "me"},
            "permissions": {"issues": "write", "metadata": "read"},
        })
    )
    respx.get("https://api.github.com/app/installations").mock(
        return_value=httpx.Response(200, json=[
            {"id": 188514452, "account": {"login": "me"}, "repository_selection": "selected", "permissions": {"issues": "write"}, "suspended_at": None},
            {"id": 7, "account": {"login": "org"}, "repository_selection": "all", "permissions": {}, "suspended_at": "2026-01-01T00:00:00Z"},
        ])
    )
    with httpx.Client() as http:
        info = describe_app(http, PemAppJwtSigner(pem(key)), "Iv23liExample", now=1_800_000_000)

    assert info["app_id"] == 6036930 and info["slug"] == "my-app" and info["owner"] == "me"
    assert [i["installation_id"] for i in info["installations"]] == [188514452, 7]
    assert info["installations"][1]["suspended"] is True
    sent = app_route.calls[0].request.headers["authorization"].removeprefix("Bearer ")
    claims = jwt.decode(sent, key.public_key(), algorithms=["RS256"], options={"verify_exp": False, "verify_iat": False})
    assert claims["iss"] == "Iv23liExample" and claims["exp"] - claims["iat"] <= 600  # client id as issuer, short-lived


@respx.mock
def test_describe_app_surfaces_a_rejected_jwt_without_leaking_it(key):
    respx.get("https://api.github.com/app").mock(return_value=httpx.Response(401, json={"message": "Bad credentials"}))
    with httpx.Client() as http, pytest.raises(RuntimeError, match="401") as e:
        describe_app(http, PemAppJwtSigner(pem(key)), "Iv23li")
    assert "eyJ" not in str(e.value)


def test_fingerprint_matches_the_github_format_and_hides_the_key(key):
    signer = PemAppJwtSigner(pem(key))
    spki = key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    assert signer.fingerprint() == "SHA256:" + base64.b64encode(hashlib.sha256(spki).digest()).decode()
    assert "BEGIN" not in signer.fingerprint()
