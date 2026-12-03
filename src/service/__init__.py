from dataclasses import dataclass

from config import Settings
from github import GitHubApi
from service.actions_service import ActionsService
from service.actions_write_service import ActionsWriteService
from service.context_service import ContextService
from service.issues_service import IssuesService
from service.issues_write_service import IssuesWriteService
from service.pull_requests_service import PullRequestsService
from service.pull_requests_write_service import PullRequestsWriteService
from service.repos_service import ReposService
from service.repos_write_service import RepoWriteService


@dataclass(frozen=True, slots=True)
class Services:
    context: ContextService
    repos: ReposService
    issues: IssuesService
    pull_requests: PullRequestsService
    actions: ActionsService
    repos_write: RepoWriteService
    issues_write: IssuesWriteService
    pull_requests_write: PullRequestsWriteService
    actions_write: ActionsWriteService


def build_services(api: GitHubApi, settings: Settings) -> Services:
    return Services(
        context=ContextService(api, settings),
        repos=ReposService(api, settings),
        issues=IssuesService(api, settings),
        pull_requests=PullRequestsService(api, settings),
        actions=ActionsService(api, settings),
        repos_write=RepoWriteService(api, settings),
        issues_write=IssuesWriteService(api, settings),
        pull_requests_write=PullRequestsWriteService(api, settings),
        actions_write=ActionsWriteService(api, settings),
    )


__all__ = ["Services", "build_services"]
