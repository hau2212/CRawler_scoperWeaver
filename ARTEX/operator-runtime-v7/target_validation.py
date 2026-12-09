from crawl_attestation import valid_canonical_origin


def valid_dynamic_target(value):
    if not isinstance(value, str):
        return False

    return valid_canonical_origin(value.rstrip("/"))
