import json
import os
import subprocess

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

DEFAULT_CONFIG = (
    BASE_DIR.parent
    / "ARTEX"
    / "data"
    / "crawl-projects"
    / "projects.json"
)

DEFAULT_CHECKER = (
    Path.home()
    / "artex-build"
    / "crawlscope-check"
)


def resolve_project(project_id):

    config = Path(
        os.environ.get(
            "ARTEX_PROJECT_CONFIG",
            str(DEFAULT_CONFIG)
        )
    )

    checker = Path(
        os.environ.get(
            "ARTEX_SCOPE_CHECKER",
            str(DEFAULT_CHECKER)
        )
    )

    result = subprocess.run(
        [str(checker), str(config), project_id],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )

    if result.returncode != 0:
        # Surface the checker's reason (e.g. lab_full without the opt-in).
        reason = (result.stderr or "").strip().splitlines()
        raise ValueError(
            "Project rejected by scope checker: "
            + (reason[-1][:300] if reason else f"exit {result.returncode}")
        )

    policy = json.loads(result.stdout)

    if policy.get("project_id") != project_id:
        raise ValueError("Project identity mismatch")

    if not policy.get("target_url"):
        raise ValueError("Missing target URL")

    if not policy.get("allowed_origins"):
        raise ValueError("Missing approved scope")

    return policy


def validate_project_target(project_id, target_url):

    policy = resolve_project(project_id)

    expected = policy["target_url"].rstrip("/")

    if target_url.rstrip("/") != expected:
        raise ValueError(
            "Target URL does not match approved project"
        )

    return policy
