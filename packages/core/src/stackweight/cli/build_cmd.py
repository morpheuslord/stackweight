"""``stackweight ci``: what one step of a build does, so that nobody has to write it down.

For a pull or merge request it is ``scan --comment``, held against the limits and the tags. After a
merge to the default branch it is ``push --commit``. The GitHub Action (``action.yml``) and the
GitLab template (``ci/gitlab.yml``) run this and nothing else.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

import typer

from stackweight.cli.agent_config import ENV_KEY, ENV_KEY_FILE, ENV_URL
from stackweight.cli.gate import FailIf
from stackweight.cli.pull_request import event_of, from_a_fork
from stackweight.cli.repo_basics import Folder, answering, fail
from stackweight.cli.repo_common import started
from stackweight.cli.repo_scan import push_cmd, scan_cmd
from stackweight.cli.tag_rules import RequireTag

__all__ = ["ENV_FAIL_IF", "ENV_REQUIRE_TAGS", "Job", "ci_cmd", "job_of", "rules_in"]

ENV_FAIL_IF: Final = "STACKWEIGHT_FAIL_IF"
ENV_REQUIRE_TAGS: Final = "STACKWEIGHT_REQUIRE_TAGS"
_BETWEEN: Final = re.compile(r"[;\n]")
_DEPENDABOT: Final = "dependabot[bot]"


@dataclass(frozen=True, slots=True)
class Job:
    """What a build is for.

    Attributes:
        kind: ``request`` for a pull or merge request, ``record`` for the default branch,
            ``check`` for anything else, such as a push to another branch.
        message: The message of the commit that is recorded.
        stranger: The build may get no secrets, because a fork or Dependabot started it.
    """

    kind: Literal["request", "record", "check"]
    message: str | None = None
    stranger: bool = False


def _on_github(env: Mapping[str, str]) -> Job:
    event = event_of(env)
    asked = event.get("pull_request")
    if isinstance(asked, dict):
        user = asked.get("user")
        bot = isinstance(user, dict) and user.get("login") == _DEPENDABOT
        return Job("request", stranger=bot or from_a_fork(asked))
    repository = event.get("repository")
    default = repository.get("default_branch") if isinstance(repository, dict) else None
    if default and env.get("GITHUB_REF") == f"refs/heads/{default}":
        head = event.get("head_commit")
        message = head.get("message") if isinstance(head, dict) else None
        return Job("record", message if isinstance(message, str) else None)
    return Job("check")


def _on_gitlab(env: Mapping[str, str]) -> Job:
    if env.get("CI_MERGE_REQUEST_IID"):
        project = env.get("CI_MERGE_REQUEST_PROJECT_ID")
        source = env.get("CI_MERGE_REQUEST_SOURCE_PROJECT_ID", project)
        return Job("request", stranger=source != project)
    branch = env.get("CI_COMMIT_BRANCH")
    if branch and branch == env.get("CI_DEFAULT_BRANCH"):
        return Job("record", env.get("CI_COMMIT_TITLE"))
    return Job("check")


def job_of(env: Mapping[str, str]) -> Job:
    """Return what the build that this runs in is for."""
    if env.get("GITHUB_ACTIONS") == "true":
        return _on_github(env)
    if env.get("GITLAB_CI") == "true":
        return _on_gitlab(env)
    return Job("check")


def rules_in(text: str | None) -> list[str]:
    """Return the rules in a variable: one on each line, or with ``;`` between them."""
    return [rule for part in _BETWEEN.split(text or "") if (rule := part.strip())]


def _together(given: Sequence[str] | None, name: str) -> list[str]:
    return [*(given or ()), *rules_in(os.environ.get(name))]


def ci_cmd(
    fail_if: FailIf = None,
    require_tag: RequireTag = None,
    folder: Folder = Path(),
) -> None:
    """Do what a build on GitHub or GitLab needs, without being told which kind of build it is.

    On a pull or merge request it compares the code with the newest scan, comments, and ends with
    exit code 5 when a limit is passed or a tag is missing. On the default branch it records the
    scan. Anywhere else it only checks. STACKWEIGHT_FAIL_IF and STACKWEIGHT_REQUIRE_TAGS hold more
    limits and tags, one on each line or with ; between them.
    """
    limits, tags = _together(fail_if, ENV_FAIL_IF), _together(require_tag, ENV_REQUIRE_TAGS)
    job = job_of(os.environ)
    key = bool(os.environ.get(ENV_KEY) or os.environ.get(ENV_KEY_FILE))
    server = bool(os.environ.get(ENV_URL))
    if job.stranger and not key and server:
        typer.echo(
            "note: this build gets no secrets, because a fork or Dependabot started it. "
            "So there is no comparison, no comment and no limit on cost or users.",
            err=True,
        )
        if tags:
            scan_cmd(require_tag=tags, offline=True, folder=folder)
        return
    if server and not key:
        raise fail(
            "there is no key for the server",
            hint=f"Keep the project's agent key as a secret, and give it to the build as {ENV_KEY}",
        )
    if server:
        with answering():
            session, _ = started(folder)
        if session.project.project_id is None:
            raise fail(
                f"no project on a server belongs to {folder.resolve()}",
                hint="Add .stackweight/project to git. stackweight push writes it the first time.",
            )
    if job.kind == "record" and server:
        push_cmd(message=job.message, commit=True, folder=folder)
        return
    scan_cmd(fail_if=limits, require_tag=tags, comment=job.kind == "request", folder=folder)
