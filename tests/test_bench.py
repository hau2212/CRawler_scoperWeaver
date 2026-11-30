"""Benchmark scorer: truth loaders, path canonicalisation, recall per role."""

from __future__ import annotations

import json
from pathlib import Path

from mythcrawl.bench.score import canon_path, load_truth, score_run, truth_from_express, truth_from_openapi


def test_canon_path_unifies_placeholders_and_ids() -> None:
    assert canon_path("/api/Users/:id") == canon_path("/api/Users/{userId}") == canon_path("/api/Users/42") == "/api/Users/{id}"
    assert canon_path("/rest/basket/${bid}/checkout?x=1") == "/rest/basket/{id}/checkout"


def test_truth_loaders(tmp_path: Path) -> None:
    assert truth_from_openapi({"paths": {"/a/{x}": {"get": {}, "delete": {}, "parameters": []}}}) == {"GET /a/{id}", "DELETE /a/{id}"}
    src = """app.get('/rest/user/whoami', x)\napp.post("/api/Feedbacks", y)\napp.get('/ftp', z)
    const autoModels = [ { name: 'User', exclude: [] }, { name: 'Card', exclude: [] } ]
    endpoints: [`/api/${name}s`, `/api/${name}s/:id`],"""
    keys = truth_from_express(src)
    assert {"GET /rest/user/whoami", "POST /api/Feedbacks", "GET /api/Users", "DELETE /api/Cards/{id}"} <= keys
    assert not any("/ftp" in k for k in keys)
    lab = load_truth(Path(__file__).resolve().parents[1] / "deploy/bench/truth/lab.txt")
    assert "DELETE /api/admin/users/{id}" in lab and len(lab) == 16


def test_score_run_counts_observed_and_mapped(tmp_path: Path) -> None:
    def ep(method, path, ghost=False):
        return {"method": method, "path_template": path, "is_ghost_static": ghost}

    (tmp_path / "role_endpoints_admin.json").write_text(json.dumps({
        "role_label": "admin", "started_at": "2026-11-30T10:00:00+00:00", "finished_at": "2026-11-30T10:01:30+00:00",
        "endpoints": [ep("GET", "/api/a"), ep("POST", "/api/b"), ep("GET", "/api/c", ghost=True), ep("GET", "/x")]}))
    (tmp_path / "role_endpoints_user.json").write_text(json.dumps({
        "role_label": "user", "endpoints": [ep("GET", "/api/d/7")]}))
    truth = {"GET /api/a", "POST /api/b", "GET /api/c", "GET /api/d/{id}"}
    rows = {r.name: r for r in score_run(tmp_path, truth)}
    assert rows["admin"].observed_hit == 2 and rows["admin"].mapped_hit == 3 and rows["admin"].seconds == 90
    assert rows["admin"].extras == ["GET /x"]
    union = rows["ALL (union)"]
    assert union.observed_hit == 3 and union.observed_recall == 75.0 and union.missing == []
