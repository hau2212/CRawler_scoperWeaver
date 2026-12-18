#!/usr/bin/env python3
"""Progress of the newest api-recon run of a project (runs inside the artex container).

Usage: progress.py <crawl base dir> <PROJECT_ID> [--assets]
Prints, per role: phase, actions done, what is still queued, APIs found, time used and a rough
time left; then the list of APIs (method, path, status codes). Static files (js, css, images,
fonts) are counted apart and listed only with --assets.
"""
import glob, json, os, signal, sys
signal.signal(signal.SIGPIPE, signal.SIG_DFL)
from datetime import datetime, timezone

base, prj = sys.argv[1], sys.argv[2]
show_assets = "--assets" in sys.argv[3:]
runs = sorted(glob.glob(os.path.join(base, prj + "-*")), key=os.path.getmtime)
if not runs:
    sys.exit(f"Không thấy run nào của {prj} trong {base}")
run = runs[-1]
roles = sorted(d for d in glob.glob(os.path.join(run, "*")) if os.path.isfile(os.path.join(d, "state.json")))
if not roles:
    sys.exit(f"{run}: chưa có state.json (task chưa chạy tới bước init)")

now = datetime.now(timezone.utc)
table = {}
for rd in roles:
    role = os.path.basename(rd)
    d = json.load(open(os.path.join(rd, "state.json")))
    m, acts = d["meta"], d["actions"]
    done = d.get("counters", {}).get("executed", 0)
    limit = (m.get("limits") or {}).get("max_actions", 0)
    waiting = {k: len(d.get(k) or []) for k in ("queue", "late", "terminal", "help")}
    apis = d.get("apis", {})
    n_asset = sum(1 for v in apis.values() if v.get("asset"))
    try:
        start = datetime.fromisoformat(m["created"].replace("Z", "+00:00"))
        last = datetime.fromtimestamp(os.path.getmtime(os.path.join(rd, "state.json")), timezone.utc)
        used = ((last if m.get("phase") == "done" else max(last, now)) - start).total_seconds()
    except Exception:
        used = 0
    rate = used / done if done else 0
    left = min(sum(waiting.values()), max(limit - done, 0)) if limit else sum(waiting.values())
    eta = f"còn khoảng {left * rate / 60:.0f} phút" if rate and m.get("phase") != "done" else ""
    print(f"[{role}] phase={m.get('phase')}  thao tác={done}/{limit}  "
          f"API={len(apis) - n_asset} (+{n_asset} file tĩnh)  "
          f"đã chạy {used / 60:.0f} phút ({rate:.0f}s/thao tác)  {eta}")
    print(f"        chờ: crawl={waiting['queue']} late={waiting['late']} "
          f"terminal={waiting['terminal']} HELP={waiting['help']}   ({rd})")
    for k, v in apis.items():
        if v.get("asset") and not show_assets:
            continue
        key = (v.get("method", ""), (v.get("path_template") or "").split("?")[0])
        codes = ",".join(str(c) for c in sorted(set(v.get("statuses") or []), key=str))
        table.setdefault(key, {})[role] = codes or "?"

names = [os.path.basename(r) for r in roles]
print()
print(f"{'METHOD':7} {'PATH':58} " + " ".join(f"{n:>10}" for n in names))
for (meth, path), per in sorted(table.items(), key=lambda x: (x[0][1], x[0][0])):
    print(f"{meth:7} {path:58} " + " ".join(f"{per.get(n, '-'):>10}" for n in names))
