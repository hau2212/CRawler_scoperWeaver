"""Enforce operator-approved request methods and paths."""

from urllib.parse import unquote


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

    if method != "POST":
        return False

    if (
        unquote(path) != path
        or "\\" in path
        or "//" in path
        or any(x in (".", "..") for x in path.split("/"))
    ):
        return False

    return path in post_paths
