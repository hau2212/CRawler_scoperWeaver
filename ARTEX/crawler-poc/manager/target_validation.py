"""Target syntax validation for managed crawling."""

import sys

from pathlib import Path

PROXY_DIR = Path(__file__).resolve().parent.parent / "proxy"

sys.path.insert(0, str(PROXY_DIR))

from crawl_attestation import valid_canonical_origin


def valid_dynamic_target(value):
    if not isinstance(value, str):
        return False

    return valid_canonical_origin(value)


