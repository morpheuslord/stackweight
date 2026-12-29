"""Replace a start script by the few things the estimate reads from it.

A script can hold a secret anywhere, in a form no rule knows. So none of it is kept but the
addresses it sets (without user, password and path), the ARNs, buckets and queues it names,
the references to other resources in it, which kind of Kubernetes it installs and
which program for private access.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Final

from stackweight.kubernetes.start_scripts import decoded_script, install_command
from stackweight.private_access import clients_in_script, script_note

__all__ = ["hidden_script", "is_script"]

_START: Final = "(script hidden: "
_SCRIPT: Final = re.compile(
    r"\s*(?:#!|#cloud-config|#include|(?i:<powershell>|<script>)|MIME-Version:)"
)
_ASSIGNED: Final = re.compile(
    r"\b([A-Z][A-Z0-9_]{2,}\s*=)\s*[\"']?([a-z][a-z0-9+.-]{1,30}://)(?:[^\s/@\"']*@)?"
    r"([a-z0-9][a-z0-9.-]*(?::\d+)?)",
    re.IGNORECASE,
)
_NAMED: Final = re.compile(
    r"arn:aws[a-z-]*:[a-z0-9-]+:[a-z0-9-]*:(?:\d{12})?:[A-Za-z0-9_./:*-]+"
    r"|https?://sqs\.[a-z0-9-]+\.amazonaws\.com/\d*/?[A-Za-z0-9_.-]+"
    r"|(?:s3|gs)://[a-z0-9][a-z0-9._-]{1,220}"
    r"|\b\d{12}\.dkr\.ecr\.[a-z0-9-]+\.amazonaws\.com/[a-z0-9._/-]+"
    r"|\b(?:[a-z0-9-]{1,63}\.){1,9}(?:amazonaws\.com|windows\.net|azure\.com|googleapis\.com"
    r"|azurewebsites\.net|azurecr\.io|internal|com|net|org|io|dev|cloud|app)\b"
    r"|projects/[a-z0-9:.-]+/(?:topics|subscriptions)/[A-Za-z0-9_.~+%-]+"
)
_REFERENCE: Final = re.compile(r"\$\{[a-z_][\w-]*\.[^{}]*\}")
_MAX_NAMED: Final = 200


def is_script(text: str) -> bool:
    """Whether a text is a script by the way it starts."""
    return _SCRIPT.match(text) is not None


def _kept(script: str) -> Iterator[str]:
    command = install_command(script)
    if command is not None:
        yield command
    for platform in clients_in_script(script):
        yield script_note(platform)
    for name, scheme, host in _ASSIGNED.findall(script):
        yield "".join(name.split()) + scheme + host
    yield from _NAMED.findall(script)
    yield from _REFERENCE.findall(script)


def hidden_script(text: str) -> str:
    """Return what stands for a script: how long it is, and what it names on lines below."""
    if not text.strip() or text.startswith(_START):
        return text
    if _REFERENCE.fullmatch(text.strip()):
        return text
    script = decoded_script(text)
    count = len(script.splitlines())
    named = list(dict.fromkeys(_kept(script)))[:_MAX_NAMED]
    return "\n".join([f"{_START}{count} line{'' if count == 1 else 's'})", *named])
