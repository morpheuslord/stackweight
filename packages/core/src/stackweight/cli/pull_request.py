"""One comment on the pull request a build is for, updated in place.

The comment goes from the build to GitHub or GitLab with the build's own token, so a
Stackweight server needs no access to the repository. Everything in it is written by
:mod:`stackweight.history.markdown`, which escapes what comes from the code.

A build of a fork is the case to be careful with: its code is a stranger's. GitHub gives such a
build no secrets and a token that can only read, so there is no comment, and that is right.
``pull_request_target`` gives both, which is why a fork is refused there.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Final, Literal
from urllib.parse import quote, urlsplit

import httpx
import typer

from stackweight.history.markdown import escape
from stackweight.repo.errors import RepoError
from stackweight.version import __version__

__all__ = [
    "Comment",
    "CommentError",
    "PullRequest",
    "event_of",
    "find_pull_request",
    "fitted",
    "from_a_fork",
    "marked",
    "publish",
    "with_limits",
]

Comment = Annotated[
    bool,
    typer.Option(
        "--comment",
        help="In a build on GitHub or GitLab: write what changed and why as one comment on the "
        "pull request, updated by every later build.",
    ),
]

ENV_TOKEN: Final = "STACKWEIGHT_COMMENT_TOKEN"  # nosec B105  # noqa: S105  # the variable's name
LONGEST: Final = 60_000
"""Characters of a comment. GitHub takes 65,536 and answers 422 to more."""
_PER_PAGE: Final = 100
_MOST_PAGES: Final = 50
_TRIES: Final = 3
_AGAIN: Final = frozenset({429, 500, 502, 503, 504})
_LONGEST_WAIT: Final = 30.0
_LOCAL: Final = frozenset({"localhost", "127.0.0.1", "::1"})


class CommentError(RepoError):
    """The comment could not be written."""

    def __init__(
        self, message: str, *, hint: str | None = None, again: float | None = None
    ) -> None:
        """Keep what went wrong, and after how many seconds another try makes sense."""
        super().__init__(message, hint=hint)
        self.again = again


@dataclass(frozen=True, slots=True)
class PullRequest:
    """Where the comment goes.

    Attributes:
        host: ``github`` or ``gitlab``.
        api: Address of its API.
        repository: ``owner/name`` on GitHub, the project's number on GitLab.
        number: The pull or merge request.
        token: What lets the build write there. Never shown.
    """

    host: Literal["github", "gitlab"]
    api: str
    repository: str
    number: int
    token: str = field(repr=False)

    @property
    def headers(self) -> dict[str, str]:
        """What every call needs."""
        common = {"User-Agent": f"stackweight/{__version__}"}
        if self.host == "gitlab":
            return common | {"PRIVATE-TOKEN": self.token}
        return common | {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    @property
    def comments(self) -> str:
        """Where the comments of this pull request are listed and added."""
        if self.host == "gitlab":
            project = quote(self.repository, safe="")
            return f"/projects/{project}/merge_requests/{self.number}/notes"
        return f"/repos/{quote(self.repository)}/issues/{self.number}/comments"

    def comment(self, comment_id: int) -> str:
        """Where one comment is changed."""
        if self.host == "gitlab":
            return f"{self.comments}/{comment_id}"
        return f"/repos/{quote(self.repository)}/issues/comments/{comment_id}"


# -- which pull request ------------------------------------------------------------------------


def _address(url: str) -> str:
    """Return an API address a token may be sent to.

    Raises:
        CommentError: It is not HTTPS.
    """
    parts = urlsplit(url)
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in _LOCAL):
        msg = "the comment was not written: the address of the API is not https"
        raise CommentError(msg)
    return url.rstrip("/")


def event_of(env: Mapping[str, str]) -> dict[str, object]:
    """Return what GitHub wrote about the event that started the build."""
    path = env.get("GITHUB_EVENT_PATH")
    if not path:
        return {}
    try:
        read = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return read if isinstance(read, dict) else {}


def _repository(side: object) -> str | None:
    repo = side.get("repo") if isinstance(side, dict) else None
    name = repo.get("full_name") if isinstance(repo, dict) else None
    return name if isinstance(name, str) else None


def from_a_fork(pull_request: Mapping[str, object]) -> bool:
    """Whether the code of a pull request on GitHub is in another repository.

    A fork that was deleted since has no repository any more: it is a fork all the same.
    """
    return _repository(pull_request.get("head")) != _repository(pull_request.get("base"))


def _on_github(env: Mapping[str, str]) -> PullRequest | str:
    event = event_of(env)
    found = event.get("pull_request")
    number = found.get("number") if isinstance(found, dict) else None
    if not isinstance(found, dict) or not isinstance(number, int):
        return "this build is not for a pull request"
    repository = env.get("GITHUB_REPOSITORY", "")
    if from_a_fork(found):
        if env.get("GITHUB_EVENT_NAME") == "pull_request_target":
            msg = "this build reads a fork's code with your secrets, so it stops here"
            hint = "Start it with pull_request instead of pull_request_target."
            raise CommentError(msg, hint=hint)
        return "the pull request comes from a fork, and GitHub lets its builds write nothing"
    token = env.get(ENV_TOKEN) or env.get("GITHUB_TOKEN")
    if not token:
        return "GITHUB_TOKEN is not set: add GITHUB_TOKEN: ${{ github.token }} to the step's env"
    api = _address(env.get("GITHUB_API_URL") or "https://api.github.com")
    return PullRequest("github", api, repository, number, token)


def _on_gitlab(env: Mapping[str, str]) -> PullRequest | str:
    number = env.get("CI_MERGE_REQUEST_IID", "")
    if not number.isdecimal():
        return "this build is not for a merge request"
    project = env.get("CI_MERGE_REQUEST_PROJECT_ID") or env.get("CI_PROJECT_ID", "")
    token = env.get(ENV_TOKEN)
    if not token:
        if env.get("CI_MERGE_REQUEST_SOURCE_PROJECT_ID", project) != project:
            return "the merge request comes from a fork, whose builds get no token"
        return f"{ENV_TOKEN} is not set: GitLab's own job token can read comments, not write them"
    return PullRequest("gitlab", _address(env["CI_API_V4_URL"]), project, int(number), token)


def find_pull_request(env: Mapping[str, str] | None = None) -> PullRequest | str:
    """Return the pull request this build is for, or why there is none to write to.

    Raises:
        CommentError: The build should not go on, or its API has no safe address.
    """
    env = os.environ if env is None else env
    if env.get("GITHUB_ACTIONS") == "true":
        return _on_github(env)
    if env.get("GITLAB_CI") == "true" and env.get("CI_API_V4_URL"):
        return _on_gitlab(env)
    return "this is not a build on GitHub or GitLab"


# -- what it says ------------------------------------------------------------------------------


def with_limits(markdown: str, passed: Sequence[str], checked: int) -> str:
    """Put what became of the limits right under the heading."""
    if not checked:
        return markdown
    head, _, rest = markdown.partition("\n")
    if passed:
        said = ["**Over the limit:**", "", *(f"- {escape(line)}" for line in passed)]
    else:
        said = ["Within the limit." if checked == 1 else f"Within all {checked} limits."]
    return "\n".join([head, "", *said, rest])


def marked(project: str) -> str:
    """Return the line that finds the comment again; a project of its own has its own comment."""
    return f"<!-- stackweight {hashlib.sha256(project.encode()).hexdigest()[:16]} -->"


def fitted(markdown: str, longest: int = LONGEST) -> str:
    """Return a comment the host takes: the folded lists go first, then whole lines."""
    if len(markdown) <= longest:
        return markdown
    note = "\nThe rest is too long for a comment.\n"
    text = markdown.partition("\n<details>")[0]
    while len(text) + len(note) > longest:
        text = text.rpartition("\n")[0] or text[: longest - len(note)]
    return text + note


# -- writing it --------------------------------------------------------------------------------


def _refused(at: PullRequest, response: httpx.Response) -> CommentError:
    """Say what the answer means. The host's own words are left out: they may hold anything."""
    status = response.status_code
    wait = response.headers.get("Retry-After", "")
    later = float(wait) if wait.isdecimal() else 1.0
    if status in _AGAIN and later <= _LONGEST_WAIT:
        return CommentError(f"the host answered {status}", again=later)
    if status in (401, 403, 404):
        hint = (
            "The job needs permissions: pull-requests: write."
            if at.host == "github"
            else f"{ENV_TOKEN} needs the scope api and the role Reporter in this project."
        )
        return CommentError(f"the token may not write here ({status})", hint=hint)
    return CommentError(f"the host answered {status}")


def _ask(
    http: httpx.Client, at: PullRequest, method: str, path: str, body: str | None = None
) -> object:
    try:
        content = {"body": body} if body is not None else None
        response = http.request(method, at.api + path, json=content)
    except httpx.TransportError as exc:
        msg = f"the host can't be reached ({type(exc).__name__})"
        raise CommentError(msg, again=1.0) from None
    if not 200 <= response.status_code < 300:
        raise _refused(at, response)
    try:
        return response.json()
    except ValueError:
        raise CommentError("the host's answer was not understood") from None


def _whose(http: httpx.Client, at: PullRequest) -> str | None:
    """Return the login the token writes as; ``None`` for a build's token, which has none."""
    try:
        me = _ask(http, at, "GET", "/user")
    except CommentError as exc:
        if exc.again is not None:
            raise
        return None
    name = me.get("login" if at.host == "github" else "username") if isinstance(me, dict) else None
    return name if isinstance(name, str) else None


def _is_ours(at: PullRequest, row: dict[str, object], me: str | None, mark: str) -> bool:
    """Whether a comment is the one written before.

    Anyone may copy the mark into a comment. One written by somebody else is left alone, or its
    author could change afterwards what looks like the build's word.
    """
    body = row.get("body")
    if not isinstance(body, str) or not body.startswith(mark):
        return False
    author = row.get("user" if at.host == "github" else "author")
    if not isinstance(author, dict):
        return False
    if me is not None:
        return author.get("login" if at.host == "github" else "username") == me
    return at.host == "github" and author.get("type") == "Bot"


def _earlier(http: httpx.Client, at: PullRequest, mark: str) -> int | None:
    """Return the comment written before, if there is one."""
    me = _whose(http, at)
    order = "&sort=asc&activity_filter=only_comments" if at.host == "gitlab" else ""
    for page in range(1, _MOST_PAGES + 1):
        path = f"{at.comments}?per_page={_PER_PAGE}&page={page}{order}"
        rows = _ask(http, at, "GET", path)
        if not isinstance(rows, list):
            raise CommentError("the host's answer was not understood")
        if me is None and at.host == "gitlab":
            raise CommentError("GitLab does not say who the token belongs to")
        for row in rows:
            if isinstance(row, dict) and _is_ours(at, row, me, mark):
                found = row.get("id")
                if isinstance(found, int):
                    return found
        if len(rows) < _PER_PAGE:
            return None
    return None


def publish(
    at: PullRequest,
    markdown: str,
    project: str,
    *,
    transport: httpx.BaseTransport | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> Literal["written", "updated"]:
    """Write the comment, or put the new text into the one written before.

    A try that may have arrived is not simply repeated: the next one looks again first, so a
    slow answer can't leave two comments.

    Raises:
        CommentError: The host refused, or could not be reached.
    """
    mark = marked(project)
    body = f"{mark}\n{fitted(markdown)}"
    change = "PATCH" if at.host == "github" else "PUT"
    timeout = httpx.Timeout(20.0, connect=10.0)
    with httpx.Client(
        headers=at.headers, timeout=timeout, follow_redirects=False, transport=transport
    ) as http:
        for attempt in range(1, _TRIES + 1):
            try:
                earlier = _earlier(http, at, mark)
                if earlier is None:
                    _ask(http, at, "POST", at.comments, body)
                    return "written"
                _ask(http, at, change, at.comment(earlier), body)
            except CommentError as exc:
                if exc.again is None or attempt == _TRIES:
                    raise
                sleep(exc.again * attempt)
            else:
                return "updated"
    raise AssertionError("unreachable")  # pragma: no cover
