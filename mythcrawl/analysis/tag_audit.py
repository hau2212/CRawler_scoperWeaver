"""Tag audit: prove that every in-scope request carries exactly the tags of the account that sent it."""

from __future__ import annotations

from typing import Dict, List, Set

from mythcrawl.config import CrawlerConfig
from mythcrawl.models import CapturedRequest, TagAuditReport, TagIssue


def audit_tags(config: CrawlerConfig, records: List[CapturedRequest]) -> TagAuditReport:
    """Two numbers must be 0: requests missing/with wrong tags, and requests sent with another role's session.

    * Tags are read from `applied_tags` (what the route guard actually stamped), so a header the page itself
      set cannot hide a missing tag.
    * Session mix-up: the hash of the cookie/authorization actually sent by role A must never appear in role B.
    """
    roles = {r.label: r for r in config.roles}
    expected: Dict[str, Dict[str, str]] = {label: config.tag_headers_for_role(r) for label, r in roles.items()}
    report = TagAuditReport(expected_tags=expected)

    fp_roles: Dict[str, Set[str]] = {}
    for rec in records:
        if rec.session_fingerprint:
            fp_roles.setdefault(rec.session_fingerprint, set()).add(rec.role_label)
    shared_fps = {fp for fp, owners in fp_roles.items() if len(owners) > 1}

    for rec in records:
        if not config.is_host_in_scope(rec.url):
            continue
        report.total_in_scope += 1
        want = expected.get(rec.role_label, {})
        got = {k.lower(): v for k, v in rec.applied_tags.items()}
        ok = True
        missing = [k for k in want if k.lower() not in got]
        wrong = [k for k, v in want.items() if k.lower() in got and got[k.lower()] != v]
        if missing:
            ok = False
            report.missing_tag += 1
            report.issues.append(
                TagIssue(request_id=rec.request_id, role_label=rec.role_label, method=rec.method, url=rec.url,
                         issue="missing", detail="thiếu: " + ", ".join(missing))
            )
        elif wrong:
            ok = False
            report.wrong_tag += 1
            report.issues.append(
                TagIssue(request_id=rec.request_id, role_label=rec.role_label, method=rec.method, url=rec.url,
                         issue="wrong_value",
                         detail="; ".join(f"{k}={got[k.lower()]!r} (cần {want[k]!r})" for k in wrong))
            )
        if rec.session_fingerprint in shared_fps:
            ok = False
            report.session_mixups += 1
            owners = ", ".join(sorted(fp_roles[rec.session_fingerprint]))
            report.issues.append(
                TagIssue(request_id=rec.request_id, role_label=rec.role_label, method=rec.method, url=rec.url,
                         issue="session_mixup", detail=f"cùng phiên đăng nhập với role: {owners}")
            )
        if ok:
            report.tagged_ok += 1

    report.passed = report.missing_tag == 0 and report.wrong_tag == 0 and report.session_mixups == 0
    return report
