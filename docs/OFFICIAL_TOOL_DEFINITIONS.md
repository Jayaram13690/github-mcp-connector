# Tool definitions from the official GitHub documentation

Each connector tool is defined here by the official GitHub REST API endpoint it calls, using what the official documentation says.
Nothing in this document comes from our own testing or opinions.

**Source and method.** The pages under `https://docs.github.com/en/rest/...` were read on 3 December 2026. They state that requests use
`X-GitHub-Api-Version: 2026-03-10`. Text in quotation marks is the page's own wording; everything else paraphrases the page.

**What the pages did not contain.** In the text returned for these pages there was no "Fine-grained access tokens" section, no
required-permission line, and no list of supported token types for the endpoints below. Where a page says nothing about permissions or
GitHub App tokens, this document says "not stated". The permission and token statements the pages **do** make are quoted under each tool.

`whoami` is defined by the connector itself and calls no GitHub endpoint.

---

## 1. Context

### `get_me`
- **Endpoint:** `GET /user`, "Get the authenticated user"
- **Definition:** The users page intro says: "Use the REST API to get public and private information about authenticated users."
- **Permissions and tokens (as stated):** classic OAuth app and personal access tokens "need the read:user scope, or the broader user scope, for this endpoint to return the private user response". "Tokens without these scopes receive the public user response." "A token without scopes still authenticates as the token's owner." The page lists only OAuth app tokens and classic personal access tokens and says nothing about GitHub App tokens or fine-grained tokens.
- **Responses:** 200, 304, 401, 403.

### `get_teams`
- **Endpoint:** `GET /orgs/{org}/teams`, "List teams"
- **Definition:** "Lists all teams in an organization that are visible to the authenticated user."
- **Parameters:** `per_page` (max 100), `page`, `team_type` (`all`, `enterprise`, `organization`; default `all`).
- **Permissions and tokens (as stated):** page level: "These endpoints are only available to authenticated members of the team's organization. OAuth access tokens require the read:org scope." No token-type list.
- **Responses:** 200, 403.

### `get_team_members`
- **Endpoint:** `GET /orgs/{org}/teams/{team_slug}/members`, "List team members"
- **Definition:** "Team members will include the members of child teams." The team must be visible to the authenticated user.
- **Parameters:** `role` (`member`, `maintainer`, `all`; default `all`), `per_page`, `page`. Each member includes a role and an inherited flag.
- **Permissions and tokens (as stated):** same page-level wording as `get_teams`.
- **Response:** 200.

### `whoami`
Connector-defined. Reports the verified identity of the connection (a signed-in user or a machine client). It makes no GitHub call.

---

## 2. Repository reads

### `get_file_contents`
- **Endpoint:** `GET /repos/{owner}/{repo}/contents/{path}`, "Get repository content"
- **Definition:** "Gets the contents of a file or directory in a repository."
- **Limits:** a directory listing is limited to 1,000 files (use the Git Trees API beyond that). File size: "1 MB or smaller: All features"; "Between 1-100 MB: Only the raw or object custom media types are supported"; "Greater than 100 MB: This endpoint is not supported." Download URLs "expire and are meant to be used just once."
- **Parameters:** optional `ref` (defaults to the default branch).
- **Responses:** 200, 302, 304, 403, 404.

### `get_commit`
- **Endpoint:** `GET /repos/{owner}/{repo}/commits/{ref}`, "Get a commit"
- **Definition:** "Returns the contents of a single commit reference. You must have read access for the repository to use this endpoint."
- **Limits and formats:** for more than 300 files the diff is paginated "up to a limit of 3000 files". Media types `application/vnd.github.diff`, `.patch` (larger diffs may time out with a 5xx) and `.sha`. `ref` can be a SHA, `heads/BRANCH_NAME` or `tags/TAG_NAME`.

### `list_commits`
- **Endpoint:** `GET /repos/{owner}/{repo}/commits`, "List commits"
- **Definition:** the page gives no one-sentence summary.
- **Parameters:** filters `sha`, `path`, `author`, `committer`, `since`, `until`; `per_page` (max 100, default 30).
- **Responses:** 200, 400, 404, 409, 422, 429, 500.

### `list_branches`
- **Endpoint:** `GET /repos/{owner}/{repo}/branches`, "List branches"
- **Definition:** no one-sentence summary on the page.
- **Parameters:** `protected` ("Setting to true returns only branches protected by branch protections or rulesets"), `per_page` (max 100, default 30), `page`.
- **Responses:** 200, 404.

### `list_tags`
- **Endpoint:** `GET /repos/{owner}/{repo}/tags`, "List repository tags"
- **Definition:** no one-sentence summary on the page. Each tag has `name`, `commit` (`sha`, `url`), `zipball_url`, `tarball_url` and `node_id`.
- **Parameters:** `per_page` (max 100, default 30), `page`. **Response:** 200.

### `list_releases`
- **Endpoint:** `GET /repos/{owner}/{repo}/releases`, "List releases"
- **Definition:** "This returns a list of releases, which does not include regular Git tags that have not been associated with a release." (Use the repository tags API for plain tags.)
- **Access wording:** "Only users with push access will receive listings for draft releases."
- **Parameters:** `per_page` (max 100, default 30), `page`. **Responses:** 200, 404.

### `get_latest_release`
- **Endpoint:** `GET /repos/{owner}/{repo}/releases/latest`, "Get the latest release"
- **Definition:** "View the latest published full release for the repository." "The latest release is the most recent non-prerelease, non-draft release, sorted by the created_at attribute."
- **Responses:** 200, 404.

### `search_repositories`
- **Endpoint:** `GET /search/repositories`, "Search repositories"
- **Definition:** "Find repositories via various criteria. This method returns up to 100 results per page."
- **Limits:** "up to 4,000 matching repositories per query". "You can make up to 30 requests per minute for all search endpoints except for the Search code endpoint." Unauthenticated requests: 10 per minute.
- **Tokens:** the page does not list token types or GitHub App behavior.

### `search_code`
- **Endpoint:** `GET /search/code`, "Search code"
- **Definition:** "Searches for query terms inside of a file. This method returns up to 100 results per page."
- **Limits:** "Only the default branch is considered." "Only files smaller than 384 KB are searchable." "You must always include at least one search term when searching source code." Queries over 256 characters, or with more than five `AND`/`OR`/`NOT` operators, return "Validation failed". Results are limited to repositories you can access; a `repo:` qualifier naming an inaccessible repository returns 422.
- **Rate limit and tokens:** "This endpoint requires you to authenticate and limits you to 10 requests per minute." The page does not list token types.

---

## 3. Git data

### `get_repository_tree`
- **Endpoint:** `GET /repos/{owner}/{repo}/git/trees/{tree_sha}`, "Get a tree"
- **Definition:** "Returns a single tree using the SHA1 value or ref name for that tree."
- **Limits:** with `recursive`, "The limit for the tree array is 100,000 entries with a maximum size of 7 MB". If `truncated` is true, fetch sub-trees one at a time.
- **Parameters:** `recursive` (any value enables it). **Responses:** 200, 404, 409, 422.

---

## 4. Issues

### `list_issues`
- **Endpoint:** `GET /repos/{owner}/{repo}/issues`, "List repository issues"
- **Definition:** "List issues in a repository. Only open issues will be listed."
- **Notes:** the issues endpoints "may return both issues and pull requests"; pull requests are identified by a `pull_request` key.
- **Parameters:** `state` (default `open`), `sort` (default `created`), `direction`, `per_page` (default 30, max 100), `page`. **Responses:** 200, 301, 404, 422.

### `get_issue`
- **Endpoint:** `GET /repos/{owner}/{repo}/issues/{issue_number}`, "Get an issue"
- **Definition:** no one-line summary on the page.
- **Notes:** returns 301 if the issue was transferred; 404 if it was transferred to or deleted from a repository the user cannot read; 410 if deleted from a repository the user can read. May also return a pull request (identified by the `pull_request` key).

### `get_issue_comments`
- **Endpoint:** `GET /repos/{owner}/{repo}/issues/{issue_number}/comments`, "List issue comments"
- **Definition:** "You can use the REST API to list comments on issues and pull requests." "Issue comments are ordered by ascending ID."
- **Parameters:** `since`, `per_page` (default 30, max 100), `page`. **Responses:** 200, 404, 410.

### `search_issues`
- **Endpoint:** `GET /search/issues`, "Search issues and pull requests"
- **Definition:** "Find issues by state and keyword. This method returns up to 100 results per page."
- **GitHub App note (as stated):** "For requests made by GitHub Apps with a user access token, you can't retrieve a combination of issues and pull requests in a single query." Such requests without `is:issue` or `is:pull-request` get HTTP 422.
- **Limits:** the `search_type` values `semantic` and `hybrid` "require authentication and are rate limited to 10 requests per minute". Results only include accessible resources; an inaccessible `repo:` qualifier gives 422.

---

## 5. Pull requests

### `list_pull_requests`
- **Endpoint:** `GET /repos/{owner}/{repo}/pulls`, "List pull requests"
- **Definition:** "Lists pull requests in a specified repository."
- **Parameters:** `state` (`open`, `closed`, `all`; default `open`), `sort` (`created`, `updated`, `popularity`, `long-running`), `per_page` (default 30, max 100). **Responses:** 200, 304, 422.

### `get_pull_request`
- **Endpoint:** `GET /repos/{owner}/{repo}/pulls/{pull_number}`, "Get a pull request"
- **Definition:** "Lists details of a pull request by providing its number."
- **Notes:** `mergeable` is true, false or null; null means a background job is computing it, so resubmit later. `merge_commit_sha` is the test merge commit before merging. Diff and patch are available through media types. **Status:** 404.

### `get_pull_request_files`
- **Endpoint:** `GET /repos/{owner}/{repo}/pulls/{pull_number}/files`, "List pull requests files"
- **Definition:** "Lists the files in a specified pull request." "Responses include a maximum of 3000 files."
- **Parameters:** `per_page` (default 30, max 100). **Responses:** 200, 422, 500, 503.

### `get_pull_request_reviews`
- **Endpoint:** `GET /repos/{owner}/{repo}/pulls/{pull_number}/reviews`, "List reviews for a pull request"
- **Definition:** "Lists all reviews for a specified pull request." "The list of reviews returns in chronological order."
- **Parameters:** `per_page` (default 30, max 100).

### `list_pull_request_review_comments`
- **Endpoint:** `GET /repos/{owner}/{repo}/pulls/{pull_number}/comments`, "List review comments on a pull request"
- **Definition:** "Lists all review comments for a specified pull request." "By default, review comments are in ascending order by ID."
- **Parameters:** `sort` (`created`, `updated`), `since` (ISO 8601), `per_page` (max 100).

### `search_pull_requests`
Uses the same endpoint and documentation as `search_issues` (`GET /search/issues`, "Search issues and pull requests"), restricted to pull requests with the `is:pull-request` qualifier.

---

## 6. Actions

### `list_workflow_runs`
- **Endpoint:** `GET /repos/{owner}/{repo}/actions/runs`, "List workflow runs for a repository"
- **Definition:** "Lists all workflow runs for a repository. You can use parameters to narrow the list of results."
- **Access wording:** "Anyone with read access to the repository can use this endpoint." Classic tokens need the `repo` scope only for a private repository.
- **Limits:** returns up to 1,000 results per search when using `actor`, `branch`, `check_suite_id`, `created`, `event`, `head_sha` or `status`. `per_page` max 100, default 30.

### `get_workflow_run`
- **Endpoint:** `GET /repos/{owner}/{repo}/actions/runs/{run_id}`, "Get a workflow run"
- **Definition:** "Gets a specific workflow run." Read access is sufficient.
- **Parameters:** optional `exclude_pull_requests` (default false). **Response:** 200.

### `list_workflow_jobs`
- **Endpoint:** `GET /repos/{owner}/{repo}/actions/runs/{run_id}/jobs`, "List jobs for a workflow run"
- **Definition:** "Lists jobs for a workflow run. You can use parameters to narrow the list of results." Read access is sufficient.
- **Parameters:** `filter` (`latest` by default, or `all`, which includes jobs from earlier executions of the run), `per_page` (max 100), `page`.

### `get_job_logs`
- **Endpoint:** `GET /repos/{owner}/{repo}/actions/jobs/{job_id}/logs`, "Download job logs for a workflow run"
- **Definition:** "Gets a redirect URL to download a plain text file of logs for a workflow job." Returns 302. "This link expires after 1 minute. Look for Location: in the response header to find the URL for the download." Read access is sufficient.

### `run_workflow`
- **Endpoint:** `POST /repos/{owner}/{repo}/actions/workflows/{workflow_id}/dispatches`, "Create a workflow dispatch event"
- **Definition:** "You can use this endpoint to manually trigger a GitHub Actions workflow run." "You must configure your GitHub Actions workflow to run when the workflow_dispatch webhook event occurs."
- **Parameters:** `workflow_id` can be the file name (for example `main.yaml`); body `ref` (required, branch or tag) and `inputs` (object, "The maximum number of properties is 25"; workflow-file defaults apply when omitted).
- **Response (as documented on this page version):** 200 with `workflow_run_id`, `run_url` and `html_url`. Classic tokens need the `repo` scope.

### `rerun_workflow_run`
- **Endpoint:** `POST /repos/{owner}/{repo}/actions/runs/{run_id}/rerun`, "Re-run a workflow"
- **Definition:** "Re-runs your workflow run using its id." Optional `enable_debug_logging` (default false). Returns 201. Classic tokens need the `repo` scope.
- **Related, not exposed as tools:** "Re-run failed jobs from a workflow run" and "Re-run a job from a workflow run".

### `cancel_workflow_run`
- **Endpoint:** `POST /repos/{owner}/{repo}/actions/runs/{run_id}/cancel`, "Cancel a workflow run"
- **Definition:** "Cancels a workflow run using its id." Returns 202 or 409. The page does not say which run states can be cancelled. Classic tokens need the `repo` scope.
- **Related, not exposed:** "Force cancel a workflow run", for runs not responding to cancel.

---

## 7. Issue and comment writes

### `issue_write`
- **Create:** `POST /repos/{owner}/{repo}/issues`, "Create an issue". "Any user with pull access to a repository can create an issue." Required `title`; optional `body`, `labels`, `assignees`, `milestone`, `type`, `status`, `parent_issue_id`. Labels, assignees, milestone and type are "silently dropped" without push access. Triggers notifications and may hit secondary rate limits. Responses: 201, 400, 403, 404, 410 (issues disabled), 422, 503.
- **Update:** `PATCH /repos/{owner}/{repo}/issues/{issue_number}`, "Update an issue". "Issue owners and users with push access or Triage role can edit an issue." Parameters: `title`, `body`, `state` (`open`/`closed`), `state_reason`, `labels`, `assignees`, `milestone`, `type`, `duplicate_issue_id`. Without push access, changes to milestone, labels, assignees and type are "silently dropped". Responses: 200, 301, 403, 404, 410, 422, 503.

### `add_issue_comment`
- **Endpoint:** `POST /repos/{owner}/{repo}/issues/{issue_number}/comments`, "Create an issue comment"
- **Definition:** "You can use the REST API to create comments on issues and pull requests." Required `body`. "This endpoint triggers notifications"; creating content too quickly may cause secondary rate limiting. Responses: 201, 403, 404, 410, 422.

### `update_issue_comment`
- **Endpoint:** `PATCH /repos/{owner}/{repo}/issues/comments/{comment_id}`, "Update an issue comment"
- **Definition:** "You can use the REST API to update comments on issues and pull requests." Required `body`. The page does not say who may edit a comment. Responses: 200, 422.

### `label_write`
- **Create:** `POST /repos/{owner}/{repo}/labels`, "Create a label". "Creates a label for the specified repository with the given name and color. The name and color parameters are required." The parameter table marks only `name` as required. `color` is a hex value without `#`; `description` is 100 characters or fewer. Responses: 201, 404, 422.
- **Update:** `PATCH /repos/{owner}/{repo}/labels/{name}`, "Update a label". "Updates a label using the given label name." Parameters `new_name`, `color`, `description`, `archived`. "Archived labels cannot be added to issues or pull requests." Response: 200.

---

## 8. Repository writes

### `create_branch`
Uses three documented endpoints:
- `GET /repos/{owner}/{repo}`, "Get a repository" (no one-line summary; "The parent and source objects are present when the repository is a fork"). Notes: viewing `security_and_analysis` needs admin permissions; "To view merge-related settings, you must have the contents:read and contents:write permissions." Responses: 200, 301, 403, 404.
- `GET /repos/{owner}/{repo}/git/ref/{ref}`, "Get a reference": "Returns a single reference from your Git database." The ref must be `heads/<branch name>` or `tags/<tag name>`; a non-matching ref returns 404.
- `POST /repos/{owner}/{repo}/git/refs`, "Create a reference": "Creates a reference for your repository. You are unable to create new references for empty repositories, even if the commit object ID used exists." `ref` must be fully qualified (it must start with `refs` and have at least two slashes, for example `refs/heads/featureA`); `sha` is required. Responses: 201, 409, 422.

### `create_or_update_file`
- **Endpoint:** `PUT /repos/{owner}/{repo}/contents/{path}`, "Create or update file contents"
- **Definition:** "Creates a new file or replaces an existing file in a repository."
- **Parameters and rules:** `message` and `content` (Base64) are required; `sha` is required when updating. If `author`/`committer` is given, both `name` and `email` are required or the response is 422. Do not run in parallel with "Delete a file": "the concurrent requests will conflict... You must use these endpoints serially instead."
- **Token wording (as stated):** classic tokens "need the repo scope"; "The workflow scope is also required in order to modify files in the .github/workflows directory."
- **Responses:** 200, 201, 404, 409, 422.

### `fork_repository`
- **Endpoint:** `POST /repos/{owner}/{repo}/forks`, "Create a fork"
- **Definition:** "Create a fork for the authenticated user." Forking is asynchronous; if the git objects are not available after more than 5 minutes, contact GitHub Support.
- **GitHub App wording (as stated):** "Although this endpoint works with GitHub Apps, the GitHub App must be installed on the destination account with access to all repositories and on the source account with access to the source repository."
- **Parameters:** `organization`, `name`, `default_branch_only`. **Responses:** 202, 400, 403, 404, 422.

---

## 9. Pull request writes

### `create_pull_request`
- **Endpoint:** `POST /repos/{owner}/{repo}/pulls`, "Create a pull request"
- **Definition:** the page gives no one-line summary. Access wording: "To open or update a pull request in a public repository, you must have write access to the head or the source branch."
- **Parameters:** `head` and `base` required; `title` required unless `issue` is given; optional `body`, `maintainer_can_modify`, `draft`, `head_repo`, `issue`. Triggers notifications and may hit secondary rate limits. **Response:** 201.

### `update_pull_request`
- **Endpoint:** `PATCH /repos/{owner}/{repo}/pulls/{pull_number}`, "Update a pull request"
- **Definition:** same access wording as create. Parameters `title`, `body`, `state` (`open`/`closed`), `base`, `maintainer_can_modify`. **Responses:** 200, 403, 422.

### `update_pull_request_branch`
- **Endpoint:** `PUT /repos/{owner}/{repo}/pulls/{pull_number}/update-branch`, "Update a pull request branch"
- **Definition:** "Updates the pull request branch with the latest upstream changes by merging HEAD from the base branch into the pull request branch."
- **GitHub App wording (as stated):** "If making a request on behalf of a GitHub App you must also have permissions to write the contents of the head repository."
- **Parameters:** `expected_head_sha` (optional, defaults to the PR's current HEAD; a mismatch returns 422). **Response:** 202 with `message` and `url`.

### `create_pull_request_review`
- **Endpoint:** `POST /repos/{owner}/{repo}/pulls/{pull_number}/reviews`, "Create a review for a pull request"
- **Definition:** "Creates a review on a specified pull request."
- **Parameters:** `event` (`APPROVE`, `REQUEST_CHANGES`, `COMMENT`; leaving it blank creates a `PENDING` review); `body` is "Required when using REQUEST_CHANGES or COMMENT"; `commit_id` defaults to the most recent PR commit; `comments` is an array of inline comments, each needing `path` and `body`, with optional `position`, `line`, `side`, `start_line`, `start_side`.
- **Responses:** 200, 403, 422.

### `add_reply_to_pull_request_comment`
- **Endpoint:** `POST /repos/{owner}/{repo}/pulls/{pull_number}/comments/{comment_id}/replies`, "Create a reply for a review comment"
- **Definition:** "Creates a reply to a review comment for a pull request." `comment_id` "must be the ID of a top-level review comment, not a reply to that comment. Replies to replies are not supported." Only `body` is accepted. **Responses:** 201, 404.

---

## 10. Actions writes
See section 6 for `run_workflow`, `rerun_workflow_run` and `cancel_workflow_run`.

---

## 11. Destructive tools

### `delete_file`
- **Endpoint:** `DELETE /repos/{owner}/{repo}/contents/{path}`, "Delete a file"
- **Definition:** "Deletes a file in a repository." `message` and `sha` (the blob SHA of the file) are required. If `author` or `committer` is used, both `name` and `email` are required or the response is 422. Do not run in parallel with the create/update endpoint. No scope wording on the page.
- **Responses:** 200, 404, 409, 422, 503.

### `merge_pull_request`
- **Endpoint:** `PUT /repos/{owner}/{repo}/pulls/{pull_number}/merge`, "Merge a pull request"
- **Definition:** "Merges a pull request into the base branch."
- **Parameters:** `merge_method` (`merge`, `squash`, `rebase`), `sha` ("SHA that pull request head must match to allow merge"), `commit_title`, `commit_message`.
- **Behavior:** 409 if `sha` was given and the head did not match; 405 if the merge cannot be performed; 200 with `sha`, `merged` and `message`. "We recommend using the asynchronous merge API instead. This endpoint does not support stacked pull requests or merging with a merge queue."

### `create_repository`
- **For the authenticated user:** `POST /user/repos`, "Create a repository for the authenticated user": "Creates a new repository for the authenticated user." Classic tokens "need the public_repo or repo scope to create a public repository, and repo scope to create a private repository." `name` required. Responses: 201, 304, 400, 401, 403, 404, 422, 451.
- **For an organisation:** `POST /orgs/{org}/repos`, "Create an organization repository": "Creates a new repository in the specified organization. The authenticated user must be a member of the organization." Same scope wording; `team_id` applies only to organisations; `delete_branch_on_merge` set to true requires an organisation owner. Responses: 201, 403, 422, 451.
- Neither page states GitHub App behavior.

---

## 12. Installation tokens (used by machine identity; not a tool)

- **Endpoint:** `POST /app/installations/{installation_id}/access_tokens`, "Create an installation access token for an app", from `https://docs.github.com/en/rest/apps/apps`.
- **Definition:** "Creates an installation access token that enables a GitHub App to make authenticated API requests for the app's installation on an organization or individual account." "You must use a JWT to access this endpoint."
- **Repositories:** `repositories` (names) or `repository_ids`; "Up to 500 repositories can be listed in this manner." "The installation access token cannot be granted access to repositories that the installation was not granted access to." If neither is given, the token has access to all repositories the installation was granted.
- **Permissions:** the optional `permissions` object specifies the token's permissions; if omitted, the token has all permissions granted to the app. "The installation access token cannot be granted permissions that the app was not granted." The page does not state the status code returned if more is requested.
- **Lifetime:** "Installation tokens expire one hour from the time you create them." An expired token returns 401.
- **Format notice (as stated):** "Starting April 27, 2026, GitHub began a staged rollout of a stateless format (ghs_APPID_JWT) to all newly minted GitHub App installation tokens," and applications that rely on tokens being exactly 40 characters "may not handle this new token format correctly."
- **Responses:** 201, 401, 403, 404, 422.

---

## Index: all 46 tools

| Section | Tools |
|---|---|
| 1 Context | `whoami`, `get_me`, `get_teams`, `get_team_members` |
| 2 Repository reads | `get_file_contents`, `get_commit`, `list_commits`, `list_branches`, `list_tags`, `list_releases`, `get_latest_release`, `search_repositories`, `search_code` |
| 3 Git data | `get_repository_tree` |
| 4 Issues | `list_issues`, `get_issue`, `get_issue_comments`, `search_issues` |
| 5 Pull requests | `list_pull_requests`, `get_pull_request`, `get_pull_request_files`, `get_pull_request_reviews`, `list_pull_request_review_comments`, `search_pull_requests` |
| 6 Actions | `list_workflow_runs`, `get_workflow_run`, `list_workflow_jobs`, `get_job_logs`, `run_workflow`, `rerun_workflow_run`, `cancel_workflow_run` |
| 7 Issue writes | `issue_write`, `add_issue_comment`, `update_issue_comment`, `label_write` |
| 8 Repository writes | `create_branch`, `create_or_update_file`, `fork_repository` |
| 9 Pull request writes | `create_pull_request`, `update_pull_request`, `update_pull_request_branch`, `create_pull_request_review`, `add_reply_to_pull_request_comment` |
| 11 Destructive | `delete_file`, `merge_pull_request`, `create_repository` |
