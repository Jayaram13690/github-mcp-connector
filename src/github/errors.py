"""Safe, typed GitHub errors. Messages never contain tokens or raw upstream bodies."""

from __future__ import annotations


class GitHubError(Exception):
    """Base error; ``safe_message`` is fit to show to the model."""

    def __init__(self, safe_message: str, status: int | None = None) -> None:
        super().__init__(safe_message)
        self.safe_message = safe_message
        self.status = status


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


def from_status(status: int) -> GitHubError:
    if status == 401:
        return GitHubAuthError("GitHub rejected the credentials. Sign in again.", status)
    if status == 403:
        return GitHubAuthError(
            "Access denied by GitHub. The GitHub App may not be installed on this repository "
            "or lacks the required permission.",
            status,
        )
    if status == 404:
        return GitHubNotFound("Not found, or the app has no access to it.", status)
    if status in (405, 409, 422):
        return GitHubError("GitHub could not process the request.", status)
    if status == 429:
        return GitHubRateLimited("GitHub rate limit reached. Retry later.", status)
    if status >= 500:
        return GitHubUnavailable("GitHub is temporarily unavailable.", status)
    return GitHubError(f"Unexpected GitHub response ({status}).", status)
