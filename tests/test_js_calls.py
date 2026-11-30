"""Call-site API extraction from (minified) JS bundles + scanner integration (methods, source maps)."""

from __future__ import annotations

import base64
import json

from mythcrawl.config import CrawlerConfig
from mythcrawl.network.js_calls import extract_api_calls
from mythcrawl.network.static_js import StaticJsScanner

ANGULAR_MIN = (
    "var a=(()=>{class e{http=p(iD);hostServer=L$.hostServer;host=this.hostServer+`/api/Feedbacks`;"
    "find(a){return this.http.get(this.host+`/`,{params:a})}del(a){return this.http.delete(`${this.host}/${a}`)}}})();"
    "var b=(()=>{class e{host=`${L$.hostServer}/rest/passkey`;list(){return this.http.get(`${this.host}/credentials`)}}})();"
    "var c=(()=>{class e{host=this.hostServer+`/rest/web3`;submitKey(t){let r=this.host+`/submitKey`,n={k:t};"
    "return this.http.post(r,n)}}})();"
    "whoAmI(e){let t=e&&e.length>0?`?fields=${e.join(`,`)}`:``;return this.http.get(this.hostServer+`/rest/user/whoami`+t)}"
    "save(o){return this.http.put(this.hostServer+'/api/Addresss/'+o.id,o)}"
    "x.get('key');m.get(i18nKey);this.http.get('/assets/i18n/'+lang+'.json');"
)


def keys(text: str) -> set:
    return {f"{c.method} {c.path}" for c in extract_api_calls(text)}


def test_angular_minified_services() -> None:
    k = keys(ANGULAR_MIN)
    assert {"GET /api/Feedbacks", "DELETE /api/Feedbacks/{id}", "GET /rest/passkey/credentials",
            "POST /rest/web3/submitKey", "GET /rest/user/whoami", "PUT /api/Addresss/{id}"} <= k
    assert not any("assets" in x or x.endswith(" key") for x in k)
    assert "GET /api/Feedbacks/credentials" not in k          # passkey host must not fall back to the previous service


def test_fetch_axios_ajax_and_absolute_urls() -> None:
    js = """
      const API = "https://api.shop.test/v2";
      fetch(`${API}/orders/${id}`, {method: "PUT", body: x});
      fetch("/api/cart");
      axios.post("/api/checkout", data); axios.delete(base + "/api/items/" + itemId);
      $.ajax({url: "/legacy/save.do", type: "POST", data: d});
      http.request("PATCH", "/api/profile");
    """
    calls = {(c.method, c.absolute_origin, c.path) for c in extract_api_calls(js)}
    assert ("PUT", "https://api.shop.test", "/v2/orders/{id}") in calls
    assert ("GET", "", "/api/cart") in calls and ("POST", "", "/api/checkout") in calls
    assert ("DELETE", "", "/api/items/{id}") in calls and ("POST", "", "/legacy/save.do") in calls
    assert ("PATCH", "", "/api/profile") in calls


def test_scanner_uses_real_methods_and_source_maps() -> None:
    cfg = CrawlerConfig.model_validate({"target_url": "http://app.test/", "roles": [{"label": "u", "privilege_rank": 0}]})
    sc = StaticJsScanner(cfg)
    original = "export const login = (b) => http.post('/rest/user/login', b); export const me = () => http.get('/rest/me');"
    smap = json.dumps({"version": 3, "sources": ["src/api.ts", "node_modules/x/y.js"],
                       "sourcesContent": [original, "http.get('/api/vendor-noise')"]})
    inline = "data:application/json;base64," + base64.b64encode(smap.encode()).decode()
    sc.scan_js_text("http://app.test/main.js", 'var s="/rest/user/login";\n//# sourceMappingURL=' + inline)
    sc.scan_js_text("http://app.test/chunk.js", "x()\n//# sourceMappingURL=chunk.js.map")
    m = sc.map_keys()
    assert "POST /rest/user/login" in m and "GET /rest/me" in m
    assert "GET /rest/user/login" not in m              # the bare literal's GET guess is contradicted by the call site
    assert "GET /api/vendor-noise" not in m             # node_modules sources are skipped
    assert sc.pending_source_maps == ["http://app.test/chunk.js.map"]
