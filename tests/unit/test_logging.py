import json
import logging

from observability.logging import JsonFormatter, redact, request_id_var

TOKEN = "ghp_" + "A" * 36


def test_redacts_known_secret_shapes():
    jwt = "eyJhbGciOiJI.eyJzdWIiOiIx.abcdEFGH1234"
    out = redact(f"Authorization: Bearer abcdefgh12345 token={TOKEN} code=XYZ&state=1 jwt {jwt}")
    assert TOKEN not in out
    assert "abcdefgh12345" not in out
    assert "XYZ" not in out
    assert "eyJzdWIiOiIx" not in out
    assert "state=1" in out


def test_formatter_emits_json_with_request_id_and_redacts_extras():
    rec = logging.LogRecord("x", logging.INFO, "f", 1, "hello %s", (TOKEN,), None)
    rec.custom = f"value {TOKEN}"
    token = request_id_var.set("req-12345678")
    try:
        data = json.loads(JsonFormatter().format(rec))
    finally:
        request_id_var.reset(token)
    assert data["request_id"] == "req-12345678"
    assert TOKEN not in json.dumps(data)


def test_third_party_loggers_use_our_redacting_handler(capsys):
    from observability.logging import configure_logging

    configure_logging("INFO")
    logging.getLogger("fastmcp.server.test").warning("leaking %s", TOKEN)
    logging.getLogger("uvicorn.error").warning("Bearer abcdefgh12345")
    out = capsys.readouterr().out
    assert TOKEN not in out and "abcdefgh12345" not in out
    lines = [json.loads(line) for line in out.splitlines() if line.strip()]
    assert {line["logger"] for line in lines} >= {"fastmcp.server.test", "uvicorn.error"}
