"""Shared CLI, configuration and Gitea helpers for the floor gates."""

import argparse
import json
import os
import tomllib
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

PASS = "PASS"
FAIL = "FAIL"
NOT_CONFIGURED = "NOT-CONFIGURED"


class ArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def gate_parser():
    parser = ArgumentParser(add_help=False)
    parser.add_argument("--config", required=True, help="Path to the base branch's gates.toml")
    return parser


def load_config(path):
    with open(path, "rb") as source:
        return tomllib.load(source)


def run_gate(name, evaluate):
    try:
        status, reason = evaluate()
    except Exception as exc:
        status, reason = FAIL, type(exc).__name__
    token = os.environ.get("GITEA_TOKEN")
    if token:
        reason = reason.replace(token, "[redacted]")
    print(f"{status} {name}: {' '.join(reason.splitlines())}")
    return 0 if status == PASS else 1


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def gitea_base_url():
    for name in ("GITEA_URL", "GITEA_SERVER_URL", "GITHUB_SERVER_URL"):
        value = os.environ.get(name, "").strip()
        if not value:
            continue
        error = f"invalid Gitea URL in {name}"
        try:
            parsed = urlsplit(value)
        except ValueError:
            raise ValueError(f"{error}: malformed URL") from None
        if parsed.scheme not in ("http", "https"):
            raise ValueError(f"{error}: expected http or https")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError(f"{error}: credentials in the URL are not allowed")
        if not parsed.hostname:
            raise ValueError(f"{error}: no host")
        return value.rstrip("/")
    raise ValueError("no Gitea URL: set GITEA_URL")


def gitea_get(path, *, response_headers=None):
    base_url = gitea_base_url()
    token = os.environ["GITEA_TOKEN"]
    if not token.strip():
        raise ValueError("Empty GITEA_TOKEN")
    request = Request(
        base_url + path,
        headers={"Authorization": f"token {token}", "Accept": "application/json"},
    )
    with build_opener(NoRedirects()).open(request, timeout=30) as response:
        if response_headers is not None:
            response_headers.clear()
            response_headers.update((name.lower(), value) for name, value in response.headers.items())
        return json.load(response)


def repo_endpoint(owner, repo):
    return f"/api/v1/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"


def get_list(get, path):
    items = get(path)
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise ValueError("Expected a list of objects from Gitea")
    return items


def paginated(get, path, *, until_empty=False):
    separator = "&" if "?" in path else "?"
    page = 1
    while True:
        items = get_list(get, f"{path}{separator}limit=50&page={page}")
        yield from items
        if not items or (not until_empty and len(items) < 50):
            return
        page += 1
