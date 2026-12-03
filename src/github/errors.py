"""Safe, typed GitHub errors. Messages never contain tokens or raw upstream bodies."""

from __future__ import annotations

# Permissions that belong to an organisation, not a repository: granting them is a different App setting.
_ORG_PERMISSIONS = {"members", "organization_administration", "organization_projects", "organization_hooks"}


class GitHubError(Exception):
    """Base error; ``safe_message`` is fit to show to the model."""

    def __init__(self, safe_message: str, status: int | None = None, accepted_permissions: str | None = None) -> None:
        super().__init__(safe_message)
        self.safe_message = safe_message
        self.status = status
        self.accepted_permissions = accepted_permissions  # GitHub's x-accepted-github-permissions, if it sent one


class GitHubAuthError(GitHubError):
    """401/403: token revoked, app uninstalled, or permission missing."""


class GitHubNotFound(GitHubError):
    pass


class GitHubRateLimited(GitHubError):
    pass


class GitHubUnavailable(GitHubError):
    """5xx, network failure, timeout or open circuit breaker."""


class ResponseTooLarge(GitHubError):
    pass


def _alternatives(header: str) -> list[dict[str, str]]:
    out = []
    for alt in header.split(";"):
        alt = alt.strip()
        if "=" not in alt or alt.startswith("allows_"):
            continue
        parts = [p.split("=", 1) for p in alt.split(",") if "=" in p]
        out.append({k.strip(): v.strip() for k, v in parts})
    return out


def describe_permissions(header: str | None) -> str | None:
    """Turn GitHub's x-accepted-github-permissions into a short phrase, or None if it names no permission.

    'issues=write; pull_requests=write' -> 'issues: write (or pull_requests: write)'
    'contents=write; contents=write,workflows=write' -> 'contents: write'   (the larger set is redundant)
    """
    if not header:
        return None
    alts = [a for a in _alternatives(header) if a]
    # drop any alternative that contains another one: the smaller set already suffices
    alts = [a for a in alts if not any(b is not a and b.items() <= a.items() and b != a for b in alts)]
    unique: list[dict[str, str]] = []
    for a in alts:
        if a not in unique:
            unique.append(a)
    if not unique:
        return None
    phrases = [" and ".join(f"{k}: {v}" for k, v in sorted(a.items())) for a in unique]
    text = phrases[0] if len(phrases) == 1 else f"{phrases[0]} (or {'; or '.join(phrases[1:])})"
    names = {k for a in unique for k in a}
    if names & _ORG_PERMISSIONS:
        text += " (an organisation-level permission)"
    return text


def from_status(status: int, accepted_permissions: str | None = None) -> GitHubError:
    needs = describe_permissions(accepted_permissions)
    if status == 401:
        return GitHubAuthError("GitHub rejected the credentials. Sign in again.", status, accepted_permissions)
    if status == 403:
        if accepted_permissions and accepted_permissions.startswith("allows_permissionless_access"):
            # No permission is missing: the endpoint simply does not accept this kind of token (for example an
            # installation token calling a user-only endpoint such as /user).
            return GitHubAuthError(
                "Access denied by GitHub. This endpoint is not available to this kind of token "
                "(user-only endpoints cannot be called with an installation token).",
                status, accepted_permissions,
            )
        if needs:
            message = (
                f"Access denied by GitHub. This endpoint needs the App permission {needs}. Check that the App has it, "
                "that the change was accepted on the installation, and that the App is installed on this repository."
            )
        else:
            message = (
                "Access denied by GitHub. The GitHub App may not be installed on this repository "
                "or lacks the required permission."
            )
        return GitHubAuthError(message, status, accepted_permissions)
    if status == 404:
        message = "Not found, or the app has no access to it."
        if needs:
            message += f" (This endpoint needs the App permission {needs}.)"
        return GitHubNotFound(message, status, accepted_permissions)
    if status in (405, 409, 422):
        return GitHubError("GitHub could not process the request.", status, accepted_permissions)
    if status == 429:
        return GitHubRateLimited("GitHub rate limit reached. Retry later.", status, accepted_permissions)
    if status >= 500:
        return GitHubUnavailable("GitHub is temporarily unavailable.", status, accepted_permissions)
    return GitHubError(f"Unexpected GitHub response ({status}).", status, accepted_permissions)
