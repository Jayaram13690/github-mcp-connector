"""Phase 2: private-key file loading, PEM redaction, signer interface, HKDF subkeys."""

import base64
import json
import logging
import os
import stat

import jwt
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

from auth.app_jwt import PemAppJwtSigner
from auth.installation_tokens import GitHubAppInstallationTokens
from config import ConfigError, load_settings
from config.secrets import (
    derive_key,
    derived_fernet_key,
    derived_jwt_signing_key,
    key_file_is_too_open,
    read_private_key_file,
)
from observability.logging import JsonFormatter, redact
from policy import Principal, PrincipalType
from config.toolsets import Toolset
from tests.conftest import FakeGitHub, make_settings

MASTER = "m" * 48


def make_pem(key=None) -> str:
    key = key or rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode()


def base_env(**extra):
    """Settings without explicit JWT/Fernet keys, so derivation is exercised."""
    values = {
        "_env_file": None,
        "public_base_url": "http://localhost:8000",
        "github_app_client_id": "client-id",
        "github_app_client_secret": "client-secret",
    }
    values.update(extra)
    return load_settings(**values)


# -------------------------------------------------------------- key file
def test_private_key_loaded_from_file(tmp_path):
    pem = make_pem()
    f = tmp_path / "app.pem"
    f.write_text(pem)
    s = make_settings(
        github_app_private_key_file=str(f), enable_machine_auth=True, github_app_id="1", machine_store_dir="d"
    )
    assert s.github_app_private_key.get_secret_value().startswith("-----BEGIN PRIVATE KEY-----")
    assert "BEGIN" not in repr(s) and "BEGIN" not in str(s.model_dump())


def test_file_and_inline_key_together_is_an_error(tmp_path):
    f = tmp_path / "app.pem"
    f.write_text(make_pem())
    with pytest.raises(ConfigError, match="not both"):
        make_settings(github_app_private_key_file=str(f), github_app_private_key=make_pem())


def test_missing_empty_and_garbage_files_rejected_without_leaking(tmp_path):
    with pytest.raises(ConfigError, match="does not point to a file"):
        make_settings(github_app_private_key_file=str(tmp_path / "nope.pem"))
    empty = tmp_path / "empty.pem"
    empty.write_text("")
    with pytest.raises(ConfigError, match="size"):
        make_settings(github_app_private_key_file=str(empty))
    bad = tmp_path / "bad.pem"
    bad.write_text("-----BEGIN PRIVATE KEY-----\nSECRETGARBAGE123\n-----END PRIVATE KEY-----\n")
    with pytest.raises(ConfigError) as e:
        make_settings(github_app_private_key_file=str(bad))
    assert "SECRETGARBAGE123" not in str(e.value)


def test_non_rsa_key_rejected(tmp_path):
    f = tmp_path / "ec.pem"
    f.write_text(make_pem(ec.generate_private_key(ec.SECP256R1())))
    with pytest.raises(ConfigError, match="RSA"):
        make_settings(github_app_private_key_file=str(f))


def test_empty_file_setting_means_unset():
    assert make_settings(github_app_private_key_file="").github_app_private_key_file is None


def test_machine_auth_message_mentions_the_file_option():
    with pytest.raises(ConfigError, match="PRIVATE_KEY_FILE"):
        make_settings(enable_machine_auth=True, github_app_id="1", machine_store_dir="d")


@pytest.mark.parametrize("mode,too_open", [(0o600, False), (0o400, False), (0o640, True), (0o644, True), (0o660, True), (0o604, True)])
def test_permission_check_logic(mode, too_open):
    assert key_file_is_too_open(stat.S_IFREG | mode) is too_open


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_world_readable_key_file_rejected(tmp_path):
    f = tmp_path / "app.pem"
    f.write_text(make_pem())
    f.chmod(0o644)
    with pytest.raises(ValueError, match="chmod 600"):
        read_private_key_file(str(f))
    f.chmod(0o600)
    assert read_private_key_file(str(f))


def test_one_line_env_form_still_accepted():
    one_line = make_pem().strip().replace("\n", "\\n")
    s = make_settings(github_app_private_key=one_line)
    assert "\n" in s.github_app_private_key.get_secret_value()


# ------------------------------------------------------------ PEM redaction
def test_pem_redacted_in_all_shapes():
    pem = make_pem()
    body = pem.splitlines()[1]
    shapes = {
        "multi-line": f"loaded key: {pem} done",
        "one-line escaped": "key=" + pem.strip().replace("\n", "\\n") + " next",
        "truncated, no END": "partial " + pem[:120],
        "rsa header": "-----BEGIN RSA PRIVATE KEY-----\nMIIEabc\n-----END RSA PRIVATE KEY-----",
    }
    for name, text in shapes.items():
        out = redact(text)
        assert body not in out and "MIIEabc" not in out and "PRIVATE KEY-----\nMII" not in out, name
        assert "[REDACTED PRIVATE KEY]" in out, name
    assert redact(shapes["multi-line"]).endswith("done")  # text after the END marker survives


def test_pem_never_reaches_json_log_output():
    pem = make_pem()
    rec = logging.LogRecord("x", logging.ERROR, "f", 1, "boom %s", (pem,), None)
    rec.detail = pem
    line = JsonFormatter().format(rec)
    assert pem.splitlines()[1] not in line and "PRIVATE KEY-----\\nMII" not in line
    assert json.loads(line)["message"].strip() == "boom [REDACTED PRIVATE KEY]"


# ------------------------------------------------------------------ signer
def test_pem_signer_signs_verifiable_rs256_and_hides_key():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    signer = PemAppJwtSigner(make_pem(key))
    token = signer.sign({"iss": "123", "exp": 4_000_000_000, "iat": 1})
    assert jwt.decode(token, key.public_key(), algorithms=["RS256"], options={"verify_iat": False})["iss"] == "123"
    assert jwt.get_unverified_header(token)["alg"] == "RS256"
    assert "BEGIN" not in repr(signer) and "BEGIN" not in str(vars(signer))


def test_pem_signer_rejects_bad_keys():
    with pytest.raises(ValueError):
        PemAppJwtSigner("not a key")
    with pytest.raises(ValueError, match="RSA"):
        PemAppJwtSigner(make_pem(ec.generate_private_key(ec.SECP256R1())))


async def test_installation_tokens_work_with_a_signer_that_never_holds_the_key():
    """The seam for KMS / Key Vault: only sign(claims) is needed, no key material in this process."""

    class RemoteSigner:
        def __init__(self):
            self.signed: list[dict] = []

        def sign(self, claims):
            self.signed.append(claims)
            return "remote.signed.jwt"

    api = FakeGitHub()
    sent: list = []

    async def send_json(token, method, path, body=None):
        sent.append((token, method, path))
        return {"token": "ghs_x", "expires_at": "2099-01-01T00:00:00Z"}

    api.send_json = send_json
    signer = RemoteSigner()
    tokens = GitHubAppInstallationTokens("42", signer, api)
    principal = Principal(
        PrincipalType.MACHINE, "t", "client:mc_1", toolsets=frozenset({Toolset.ISSUES}),
        repo_allowlist=frozenset({"o/r"}), installation_id=7,
    )
    assert await tokens.token_for(principal) == "ghs_x"
    assert sent[0][0] == "remote.signed.jwt" and signer.signed[0]["iss"] == "42"


# --------------------------------------------------------- HKDF subkeys
def test_derivation_is_deterministic_and_purpose_separated():
    assert derive_key(MASTER, "a") == derive_key(MASTER, "a")
    assert derive_key(MASTER, "a") != derive_key(MASTER, "b")
    assert derive_key(MASTER, "a") != derive_key("n" * 48, "a")
    assert len(derive_key(MASTER, "a")) == 32 and len(derive_key(MASTER, "a", 48)) == 48
    assert derived_jwt_signing_key(MASTER) != derived_fernet_key(MASTER)


def test_derived_fernet_key_is_valid_and_roundtrips():
    key = derived_fernet_key(MASTER)
    assert len(base64.urlsafe_b64decode(key)) == 32
    assert Fernet(key.encode()).decrypt(Fernet(key.encode()).encrypt(b"x")) == b"x"


def test_master_key_alone_configures_both_keys():
    s = base_env(app_master_key=MASTER)
    assert s.jwt_signing_key.get_secret_value() == derived_jwt_signing_key(MASTER)
    assert s.storage_fernet_key.get_secret_value() == derived_fernet_key(MASTER)
    assert base_env(app_master_key=MASTER).storage_fernet_key == s.storage_fernet_key  # stable across restarts


def test_explicit_keys_win_over_master():
    explicit_fernet = Fernet.generate_key().decode()
    s = base_env(app_master_key=MASTER, jwt_signing_key="j" * 40, storage_fernet_key=explicit_fernet)
    assert s.jwt_signing_key.get_secret_value() == "j" * 40
    assert s.storage_fernet_key.get_secret_value() == explicit_fernet


def test_only_the_missing_key_is_derived():
    s = base_env(app_master_key=MASTER, jwt_signing_key="j" * 40)
    assert s.jwt_signing_key.get_secret_value() == "j" * 40
    assert s.storage_fernet_key.get_secret_value() == derived_fernet_key(MASTER)


def test_no_master_and_no_keys_still_fails_closed():
    with pytest.raises(ConfigError) as e:
        base_env()
    assert "jwt_signing_key" in str(e.value) and "storage_fernet_key" in str(e.value)


@pytest.mark.parametrize("bad", ["short", "replace-with-a-long-random-secret-value-1234", "your-master-key-goes-here-and-is-long-xxxx"])
def test_weak_or_placeholder_master_rejected(bad):
    with pytest.raises(ConfigError, match="APP_MASTER_KEY"):
        base_env(app_master_key=bad)


def test_master_key_is_a_secret():
    s = base_env(app_master_key=MASTER)
    assert MASTER not in repr(s) and MASTER not in str(s.model_dump())
    assert derived_jwt_signing_key(MASTER) not in repr(s)


def test_master_key_read_from_environment(monkeypatch):
    for name in ("JWT_SIGNING_KEY", "STORAGE_FERNET_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_MASTER_KEY", MASTER)
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://localhost:8000")
    monkeypatch.setenv("GITHUB_APP_CLIENT_ID", "cid")
    monkeypatch.setenv("GITHUB_APP_CLIENT_SECRET", "csecret")
    s = load_settings(_env_file=None)
    assert s.jwt_signing_key.get_secret_value() == derived_jwt_signing_key(MASTER)


def test_genkey_cli_output_is_usable(capsys):
    from cli.genkey import main

    assert main([]) == 0
    master = capsys.readouterr().out.strip().split("=", 1)[1]
    assert len(master) >= 32 and base_env(app_master_key=master)
    assert main(["--explicit"]) == 0
    lines = dict(line.split("=", 1) for line in capsys.readouterr().out.strip().splitlines())
    assert base_env(jwt_signing_key=lines["JWT_SIGNING_KEY"], storage_fernet_key=lines["STORAGE_FERNET_KEY"])
