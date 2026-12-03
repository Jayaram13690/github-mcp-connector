"""Show what GitHub knows about your App: App ID, permissions, installation IDs, key fingerprint.

    python -m cli.appinfo

Uses GITHUB_APP_CLIENT_ID and GITHUB_APP_PRIVATE_KEY_FILE from .env. Prints no secrets (no JWT, no key
material): only the App's public facts and the key's SHA-256 fingerprint, which you can compare with the one
GitHub lists under "Private keys".
"""

from __future__ import annotations

import sys
import time
from typing import Any

import httpx

from auth.app_jwt import PemAppJwtSigner
from config import ConfigError, load_settings

_API = "https://api.github.com"


def describe_app(http: httpx.Client, signer: PemAppJwtSigner, client_id: str, now: float | None = None) -> dict[str, Any]:
    """Query GET /app and GET /app/installations with a short-lived App JWT (GitHub accepts the client id as issuer)."""
    ts = int(now if now is not None else time.time())
    token = signer.sign({"iat": ts - 60, "exp": ts + 300, "iss": client_id})
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "github-mcp-connector",
    }
    app = http.get(f"{_API}/app", headers=headers)
    if app.status_code != 200:
        raise RuntimeError(f"GitHub rejected the App JWT ({app.status_code}): {app.json().get('message', '')[:120]}")
    installs = http.get(f"{_API}/app/installations", headers=headers, params={"per_page": 100})
    a = app.json()
    return {
        "app_id": a["id"],
        "slug": a["slug"],
        "name": a["name"],
        "owner": a["owner"]["login"],
        "permissions": a.get("permissions", {}),
        "key_fingerprint": signer.fingerprint(),
        "installations": [
            {
                "installation_id": i["id"],
                "account": i["account"]["login"],
                "repository_selection": i.get("repository_selection"),
                "permissions": i.get("permissions", {}),
                "suspended": bool(i.get("suspended_at")),
            }
            for i in (installs.json() if installs.status_code == 200 else [])
        ],
    }


def main() -> int:
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if settings.github_app_private_key is None:
        print("error: set GITHUB_APP_PRIVATE_KEY_FILE in .env", file=sys.stderr)
        return 2
    signer = PemAppJwtSigner(settings.github_app_private_key.get_secret_value())
    try:
        with httpx.Client(timeout=15) as http:
            info = describe_app(http, signer, settings.github_app_client_id)
    except (RuntimeError, httpx.HTTPError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"App:          {info['name']} (slug {info['slug']}), owner {info['owner']}")
    print(f"App ID:       {info['app_id']}        <- GITHUB_APP_ID")
    print(f"Key fingerprint: {info['key_fingerprint']}   (compare with GitHub -> Private keys)")
    print("App permissions: " + ", ".join(f"{k}={v}" for k, v in sorted(info["permissions"].items())))
    print("Installations:")
    for i in info["installations"] or []:
        state = " [SUSPENDED]" if i["suspended"] else ""
        print(f"  installation_id={i['installation_id']}  account={i['account']}  repos={i['repository_selection']}{state}")
    if not info["installations"]:
        print("  (none)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
