"""Tier-2 verification planning: REST siblings, real ids, soft-404 detection, safety filters."""

from mythcrawl.models import LiveIdRecord
from mythcrawl.serve import verify as v


def ids(hint, *vals, role="admin"):
    return [LiveIdRecord(resource_hint=hint, id_value=x, owner_role=role, source_endpoint_key="GET /x") for x in vals]


def test_rest_siblings() -> None:
    assert v.rest_siblings({"/api/Feedbacks", "/api/Users/{id}", "/rest/user/whoami"}) == {
        "/api/Feedbacks/{id}", "/api/Users", "/rest/user/whoami/{id}"}


def test_fill_ids_prefers_own_then_other_roles_never_guesses() -> None:
    own, other = ids("feedbacks", "7"), ids("users", "3", role="customer")
    assert v.fill_ids("/api/Feedbacks/{id}", own, other) == ["/api/Feedbacks/7"]
    assert v.fill_ids("/api/Users/{id}", own, other) == ["/api/Users/3"]          # BOLA-style cross-role id
    assert v.fill_ids("/api/Cards/{id}", own, other) == []                         # no id seen -> not sent
    assert v.fill_ids("/api/Users/{id}/orders/{id}", ids("users", "1") + ids("orders", "9"), []) == ["/api/Users/1/orders/9"]


def test_plan_skips_seen_destructive_logout_and_reports_unfillable() -> None:
    plan = v.plan_for_role(
        map_gets={"/api/products", "/api/admin/delete-all", "/api/auth/logout", "/api/orders/{id}"},
        other_role_gets={"/api/admin/users"}, already_seen={"/api/products"},
        all_known_templates={"/api/products"}, own_ids=[], other_ids=[])
    sent = {(c.template, c.source) for c in plan.candidates}
    assert ("/api/admin/users", "other-role") in sent
    assert not any("delete" in t or "logout" in t or t == "/api/products" for t, _ in sent)
    assert plan.unfillable == ["/api/orders/{id}"]        # rest-guess /api/products/{id} is not reported


def test_soft404_signature_and_classify() -> None:
    probe = "/api/" + v.PROBE_SEGMENT
    body = f"<h1>Error</h1>Unexpected path: {probe}"
    sig = v.signature_from(500, "text/html; charset=utf-8", body, len(body), probe)
    other = "<h1>Error</h1>Unexpected path: /api/Nope"
    assert sig.matches(500, "text/html", other, len(other), "/api/Nope")
    assert not sig.matches(200, "application/json", '{"data":[]}', 11, "/api/Products")
    assert v.classify(200, "application/json", False) == "reached"
    assert v.classify(200, "text/html", False) == "absent"            # SPA shell answering an API path
    assert v.classify(403, "application/json", False) == "denied"
    assert v.classify(500, "text/html", True) == "absent"


def test_bulk_verify_never_sends_action_shaped_paths() -> None:
    for p in ("/api/admin/delete-all", "/api/items/removeItem", "/rest/user/change-password", "/rest/web3/nftMint",
              "/api/orders/{id}/cancel", "/rest/basket/{id}/checkout", "/api/auth/logout", "/api/users/{id}/reset_pw"):
        assert not v.is_safe_get(p), p
    for p in ("/api/admin/users", "/rest/user/whoami", "/api/settings", "/api/reports/monthly", "/api/orders/{id}"):
        assert v.is_safe_get(p), p
