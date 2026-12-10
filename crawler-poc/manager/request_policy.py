"""Enforce operator-approved request methods and paths.

read_only (default): GET/HEAD anywhere in scope, POST only to allowed_post_paths.
lab_full: every method in allowed_methods on every in-scope path (disposable labs;
the scope checker only returns it when ARTEX_CRAWL_LAB_WRITES=1).
"""

from urllib.parse import unquote

WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE", "OPTIONS")


def _safe_write_path(path):
    return not (
        unquote(path) != path
        or "\\" in path
        or "//" in path
        or any(x in (".", "..") for x in path.split("/"))
    )


def request_allowed(policy, method, uri):
    if not isinstance(policy, dict):
        return False

    if not isinstance(method, str) or not isinstance(uri, str):
        return False

    methods = policy.get("allowed_methods", [])
    post_paths = policy.get("allowed_post_paths", [])

    if post_paths is None:
        post_paths = []

    if not isinstance(methods, list):
        return False

    if not isinstance(post_paths, list):
        return False

    if method not in methods:
        return False

    if (
        not uri.startswith("/")
        or uri.startswith("//")
        or "#" in uri
        or any(ord(c) < 33 or ord(c) > 126 for c in uri)
    ):
        return False

    path = uri.split("?", 1)[0]

    if method in ("GET", "HEAD"):
        return True

    if method not in WRITE_METHODS or not _safe_write_path(path):
        return False

    if policy.get("write_policy") == "lab_full":
        return True

    if method != "POST":
        return False

    return path in post_paths
