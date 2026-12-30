#!/usr/bin/env python3
"""Run the real kit generator into a private directory and summarize the result.

This never writes the published feed.json. Real shop menus stay in a workflow
artifact until publication is approved. status.json only receives counts,
errors, and HTTP results under real_collection.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.join(ROOT, "kit")
sys.path.insert(0, KIT)
import refresh as r  # noqa: E402

PUBLISHED_FEED = os.path.join(ROOT, "feed.json")
STATUS_PATH = os.path.join(ROOT, "status.json")
SWEETBUDS_CANDIDATES = [
    os.path.join(ROOT, "ops", "sweetbuds.json"),
    os.path.join(ROOT, "sweetbuds.json"),
]


def published_feed_bytes():
    if not os.path.exists(PUBLISHED_FEED):
        return None
    with open(PUBLISHED_FEED, "rb") as f:
        return f.read()


def find_sweetbuds():
    for path in SWEETBUDS_CANDIDATES:
        if os.path.isfile(path):
            return path
    return None


def http_probe(method, url, data=None, headers=None, timeout=20):
    h = {"User-Agent": r.UA, "Accept": "*/*"}
    if headers:
        h.update(headers)
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=body, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp.read(64)
            return {"method": method, "url": url, "http_status": int(resp.status), "error": None}
    except urllib.error.HTTPError as exc:
        code = int(exc.code)
        exc.close()
        return {"method": method, "url": url, "http_status": code, "error": None}
    except Exception as exc:
        return {"method": method, "url": url, "http_status": None, "error": r.error_text(exc)}


def collection_http():
    gleaf_body = {
        "filters": {},
        "page": 1,
        "pageSize": 1,
        "sortingMethodId": None,
        "searchTerm": None,
        "saleType": "Recreational",
        "platformOs": "web",
    }
    return {
        "gleaf_sweed": http_probe(
            "POST",
            r.GLEAF_API,
            gleaf_body,
            {
                "Accept": "application/json",
                "storeid": r.GLEAF_STORE,
                "SaleType": "Recreational",
                "Origin": "https://www.gleaf.com",
                "Referer": r.GLEAF_PAGE,
            },
        ),
        "green_goods_jane": http_probe(
            "GET",
            "https://visitgreengoods.com/shop-maryland/store/{}/shop-all".format(r.GG_STORES["au"]),
        ),
        "sweet_buds_dutchie": http_probe(
            "GET",
            "https://dutchie.com/embedded-menu/sweetbuds-dispensary1",
        ),
    }


def summarize_status(real_status, real_feed, sweetbuds_path, exit_code, http):
    shops = {}
    source_shops = {}
    if isinstance(real_status, dict):
        source_shops = real_status.get("shops") or {}
    feed_shops = {}
    if isinstance(real_feed, dict):
        feed_shops = {d["id"]: d for d in real_feed.get("dispensaries") or [] if isinstance(d, dict) and d.get("id")}
    for did in (r.GLEAF_ID, r.GG_ID, r.SB_ID):
        entry = source_shops.get(did) or {}
        products = entry.get("products")
        if products is None and did in feed_shops:
            products = len(feed_shops[did].get("products") or [])
        shops[did] = {
            "status": entry.get("status") or ("ok" if did in feed_shops else "error"),
            "products": products if products is not None else 0,
            "error": entry.get("error"),
            "kept_previous": entry.get("kept_previous"),
        }
    errors = []
    if isinstance(real_status, dict):
        errors.extend(real_status.get("errors") or [])
        for did, entry in shops.items():
            if entry.get("error"):
                errors.append("{}: {}".format(did, entry["error"]))
    if sweetbuds_path is None:
        shops[r.SB_ID]["status"] = "error"
        shops[r.SB_ID]["error"] = shops[r.SB_ID]["error"] or "sweetbuds.json was not provided"
        if "sweetbuds.json was not provided" not in " ".join(errors):
            errors.append("sweetbuds.json was not provided")
    ok = exit_code == 0 and all(shops[did]["status"] == "ok" for did in (r.GLEAF_ID, r.GG_ID))
    return {
        "ok": ok,
        "exit_code": exit_code,
        "sweetbuds_file": os.path.relpath(sweetbuds_path, ROOT) if sweetbuds_path else None,
        "feed_generated_at": (real_feed or {}).get("generated_at") if isinstance(real_feed, dict) else None,
        "shops": shops,
        "errors": errors,
        "http": http,
        "artifact": "real-feed.json",
        "published": False,
    }


def write_status_summary(summary):
    status = {}
    if os.path.exists(STATUS_PATH):
        status = r.load_json(STATUS_PATH)
    status["real_collection"] = summary
    r.atomic_write(STATUS_PATH, status)


def run_collection(artifact_dir):
    before = published_feed_bytes()
    os.makedirs(artifact_dir, exist_ok=True)
    work = tempfile.mkdtemp(prefix="weedo-real-")
    out = os.path.join(work, "out")
    os.makedirs(out)
    sweetbuds = find_sweetbuds()
    sweetbuds_path = sweetbuds or os.path.join(work, "missing-sweetbuds.json")
    config = {
        "output_dir": out,
        "sweetbuds_file": sweetbuds_path,
        "seed_feed": None,
        "lock_file": os.path.join(work, "refresh.lock"),
        "timeout_seconds": 60,
        "max_runtime_seconds": 900,
        "sweetbuds_stale_hours": 24,
        "only_eastern_hours": False,
    }
    config_path = os.path.join(work, "config.json")
    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(config, f)
    proc = subprocess.run(
        [sys.executable, "-B", os.path.join(KIT, "refresh.py"), "--force", "--config", config_path],
        cwd=KIT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
    )
    real_status = None
    real_feed = None
    status_file = os.path.join(out, "status.json")
    feed_file = os.path.join(out, "feed.json")
    if os.path.exists(status_file):
        real_status = r.load_json(status_file)
        shutil.copy2(status_file, os.path.join(artifact_dir, "real-status.json"))
    if os.path.exists(feed_file):
        real_feed = r.load_json(feed_file)
        shutil.copy2(feed_file, os.path.join(artifact_dir, "real-feed.json"))
    http = collection_http()
    summary = summarize_status(real_status, real_feed, sweetbuds, proc.returncode, http)
    summary["generator_stdout"] = (proc.stdout or "")[-1000:]
    if proc.returncode not in (0, 2) and proc.stderr:
        summary["errors"].append(proc.stderr.strip()[:500])
    write_status_summary(summary)
    after = published_feed_bytes()
    if before != after:
        raise RuntimeError("real collection changed the published feed.json")
    print(json.dumps({
        "real_collection_ok": summary["ok"],
        "exit_code": summary["exit_code"],
        "shops": {did: {"status": info["status"], "products": info["products"], "error": info["error"]}
                  for did, info in summary["shops"].items()},
        "http": {k: {"http_status": v.get("http_status"), "error": v.get("error")}
                 for k, v in summary["http"].items()},
        "published_feed_unchanged": True,
    }, sort_keys=True))
    shutil.rmtree(work, ignore_errors=True)
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description="Collect real menus into a private artifact directory.")
    parser.add_argument("--artifact-dir", default=os.path.join(ROOT, "artifacts"))
    args = parser.parse_args(argv)
    artifact_dir = os.path.abspath(args.artifact_dir)
    if os.path.realpath(artifact_dir) == os.path.realpath(ROOT):
        raise SystemExit("artifact dir must not be the published repository root")
    run_collection(artifact_dir)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print("real collection wrapper failed: " + r.error_text(exc), file=sys.stderr)
        sys.exit(1)
