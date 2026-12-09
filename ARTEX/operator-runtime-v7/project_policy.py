import json
import subprocess
from pathlib import Path

DEFAULT_CONFIG = Path("/var/lib/artex-v7/crawl-projects/projects.json")

DEFAULT_CHECKER = Path(
    "/usr/local/libexec/artex/crawlscope-check"
)


def resolve_project(project_id):
    result = subprocess.run(
        [
            str(DEFAULT_CHECKER),
            str(DEFAULT_CONFIG),
            project_id,
        ],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
        env={"PATH": "/usr/bin:/bin"},
    )

    policy = json.loads(result.stdout)

    if policy.get("project_id") != project_id:
        raise ValueError("Project identity mismatch")

    if not policy.get("target_url"):
        raise ValueError("Missing approved target")

    if not policy.get("allowed_origins"):
        raise ValueError("Missing approved scope")

    return policy


def validate_project_target(project_id, target_url):
    policy = resolve_project(project_id)

    if target_url.rstrip("/") != policy["target_url"].rstrip("/"):
        raise ValueError("Target URL mismatch")

    return policy
