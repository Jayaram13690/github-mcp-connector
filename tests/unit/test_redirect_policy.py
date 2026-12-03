import pytest

from auth import redirect_uri_allowed


@pytest.mark.parametrize(
    "uri",
    [
        "https://claude.ai/api/mcp/auth_callback",
        "http://localhost:33418/callback",
        "http://127.0.0.1:8080/callback",
        "http://localhost:7777/oauth/callback",
    ],
)
def test_allowed(uri):
    assert redirect_uri_allowed(uri)


@pytest.mark.parametrize(
    "uri",
    [
        "https://claude.ai/api/mcp/auth_callback#frag",
        "https://evil.com/api/mcp/auth_callback",
        "https://claude.ai.evil.com/api/mcp/auth_callback",
        "http://localhost:abc/callback",
        "http://localhost:80/callback/../evil",
        "http://localhost.evil.com:80/callback",
        "http://localhost:80/callback?x=1",
        "https://localhost:80/callback",
        "http://localhost:1234/other",
        "javascript:alert(1)",
        "",
    ],
)
def test_rejected(uri):
    assert not redirect_uri_allowed(uri)


def test_extra_patterns_are_exact():
    assert redirect_uri_allowed("https://vscode.dev/redirect", ["https://vscode.dev/redirect"])
    assert not redirect_uri_allowed("https://vscode.dev/redirect2", ["https://vscode.dev/redirect"])
