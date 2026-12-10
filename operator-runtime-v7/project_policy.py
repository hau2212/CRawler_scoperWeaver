import json
import os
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
        check=False,
        # Minimal env; the lab-write opt-in must reach the checker (see
        # internal/crawlscope LabWritesEnv), nothing else does.
        env={
            "PATH": "/usr/bin:/bin",
            "ARTEX_CRAWL_LAB_WRITES": os.environ.get("ARTEX_CRAWL_LAB_WRITES", ""),
        },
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
        raise ValueError("Missing approved target")

    if not policy.get("allowed_origins"):
        raise ValueError("Missing approved scope")

    return policy


def validate_project_target(project_id, target_url):
    policy = resolve_project(project_id)

    if target_url.rstrip("/") != policy["target_url"].rstrip("/"):
        raise ValueError("Target URL mismatch")

    return policy
