"""Makes data on a Stackweight server, or checks that it is all still there.

Runs inside the server container of tools/ci/postgres-upgrade.sh, which pipes it to Python:

    python - make  EMAIL PASSWORD    an organisation and a project; prints an agent key
    python - read  EMAIL PASSWORD    signs in and prints what that person sees, as JSON
"""

import json
import sys
import time
from typing import Any, cast

import httpx

API = "http://127.0.0.1:8000/api/v1"


class Session:
    """A signed-in person. Cookies are only for HTTPS, so they are carried by hand."""

    def __init__(self, email: str, password: str) -> None:
        """Sign in."""
        self.cookies: dict[str, str] = {}
        self.client = httpx.Client(timeout=60)
        self.call("POST", "/auth/login", {"email": email, "password": password})

    def call(self, method: str, path: str, body: object = None) -> Any:  # noqa: ANN401
        """Send one request and return the JSON it answers with."""
        headers = {
            "Cookie": "; ".join(f"{name}={value}" for name, value in self.cookies.items()),
            "X-CSRF-Token": self.cookies.get("sw_csrf", ""),
        }
        response = self.client.request(method, API + path, json=body, headers=headers)
        if response.is_error:
            sys.exit(f"{method} {path}: {response.status_code} {response.text}")
        for line in response.headers.get_list("set-cookie"):
            name, _, value = line.split(";")[0].partition("=")
            self.cookies[name] = value
        return response.json() if response.content else None


def make(session: Session) -> None:
    """Make an organisation, a project and an agent key."""
    org = session.call("POST", "/orgs", {"name": "Upgrade", "slug": "upgrade"})
    project = session.call(
        "POST", f"/orgs/{org['id']}/projects", {"name": "Before 19", "slug": "before-19"}
    )
    key = session.call(
        "POST",
        f"/projects/{project['id']}/agent-keys",
        {"name": "upgrade test", "expires_in_days": 1},
    )
    sys.stdout.write(f"{project['id']} {key['token']}\n")


def items(listing: object) -> list[Any]:
    """Return the entries of a list, paged or not."""
    return cast("list[Any]", listing["items"] if isinstance(listing, dict) else listing)


def read(session: Session) -> None:
    """Print every scan the person can see, once it is done, with its resources."""
    seen: list[Any] = []
    for org in items(session.call("GET", "/orgs")):
        for project in items(session.call("GET", f"/orgs/{org['id']}/projects")):
            for listed in items(session.call("GET", f"/projects/{project['id']}/scans")):
                scan = listed
                for _ in range(90):
                    scan = session.call("GET", f"/scans/{listed['id']}")
                    if scan["status"] in ("done", "failed"):
                        break
                    time.sleep(1)
                graph = session.call("GET", f"/scans/{scan['id']}/graph")
                seen.append(
                    {
                        "org": org["name"],
                        "project": project["name"],
                        "scan": scan["id"],
                        "status": scan["status"],
                        "resources": sorted(item["address"] for item in graph["resources"]),
                    }
                )
    sys.stdout.write(json.dumps(seen, sort_keys=True) + "\n")


if __name__ == "__main__":
    action, email, password = sys.argv[1:]
    {"make": make, "read": read}[action](Session(email, password))
