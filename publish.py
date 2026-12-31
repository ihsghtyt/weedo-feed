#!/usr/bin/env python3
"""Phase 1 publisher: wrap the existing Weedo generator and emit a synthetic feed.

The generator in kit/refresh.py is imported, not rewritten. Live shop menus are
not fetched for publication. Reachability probes are GET-only and record status
codes in status.json; response bodies are discarded.
"""
import argparse
import datetime as dt
import json
import os
import sys
import traceback
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.join(ROOT, "kit")
sys.path.insert(0, KIT)
import refresh as r  # noqa: E402

MODE = "synthetic"
LOG_PATH = os.path.join(ROOT, "logs", "refresh-log.jsonl")
LOG_KEEP = 500
FEED_PATH = os.path.join(ROOT, "feed.json")
STATUS_PATH = os.path.join(ROOT, "status.json")
SCHEMA_PATH = os.path.join(ROOT, "schema.json")
LOCK_PATH = os.path.join(KIT, "refresh.lock")

# Real menu sources used by kit/refresh.py. Sweet Buds is a file merge in the
# generator; the Dutchie URL is the shop menu_source recorded in the v1 feed.
PROBE_TARGETS = [
    ("gleaf_sweed", r.GLEAF_API),
    ("green_goods_jane", "https://visitgreengoods.com/shop-maryland/store/{}/shop-all".format(r.GG_STORES["au"])),
    ("sweet_buds_dutchie", "https://dutchie.com/embedded-menu/sweetbuds-dispensary1"),
]


def utc_now():
    return r.now_utc()


def load_optional_json(path):
    if not os.path.exists(path):
        return None
    try:
        return r.load_json(path)
    except Exception:
        return None


def product_counts(feed):
    counts = {}
    if not isinstance(feed, dict):
        return counts
    for shop in feed.get("dispensaries") or []:
        if isinstance(shop, dict) and shop.get("id"):
            counts[shop["id"]] = len(shop.get("products") or [])
    return counts


def shop_status_from_feed(feed, ok, error):
    shops = {}
    if not isinstance(feed, dict):
        return shops
    for shop in feed.get("dispensaries") or []:
        shops[shop["id"]] = {
            "status": "ok" if ok else "error",
            "error": None if ok else error,
            "products": len(shop.get("products") or []),
            "kept_previous": not ok,
            "fetched_at": shop.get("fetched_at"),
        }
    return shops


def make_product(disp_id, brand, name, size, price, category, menu, size_g, fetched_at):
    slug = r.slugify("-".join(x for x in [brand, name, size] if x))
    return {
        "brand": brand,
        "category": category,
        "cbd_pct": 0.0,
        "fetched_at": fetched_at,
        "id": "{}:{}".format(disp_id, slug),
        "in_stock": True,
        "menu": menu,
        "name": name,
        "price_usd": price,
        "size": size,
        "size_g": size_g,
        "source_url": "https://example.test/weedo-synthetic",
        "strain": "TEST Strain",
        "strain_type": "hybrid",
        "thc_pct": 1.0,
    }


def make_shop(disp_id, name, street, phone, fetched_at, products):
    products = sorted(products, key=lambda p: p["id"])
    return {
        "address": {
            "street": street,
            "city": "Frederick",
            "state": "MD",
            "zip": "21703",
        },
        "delivery": False,
        "fetched_at": fetched_at,
        "hours": {
            "fri": "09:00-17:00",
            "mon": "09:00-17:00",
            "sat": "09:00-17:00",
            "sun": None,
            "thu": "09:00-17:00",
            "tue": "09:00-17:00",
            "wed": "09:00-17:00",
        },
        "id": disp_id,
        "license_type": "both",
        "menu_source": {"platform": "other", "url": "https://example.test/weedo-synthetic"},
        "name": name,
        "phone": phone,
        "pickup": True,
        "products": products,
        "website": "https://example.test/weedo-synthetic",
    }


def build_synthetic_feed(timestamp):
    shops = [
        make_shop(
            "md-frederick-test-alpha",
            "TEST Alpha Dispensary",
            "100 TEST Alpha Street",
            "(301) 555-0101",
            timestamp,
            [
                make_product("md-frederick-test-alpha", "TEST Brand", "TEST Alpha Flower",
                             "3.5g", 1.11, "flower", "adult", 3.5, timestamp),
                make_product("md-frederick-test-alpha", "TEST Brand", "TEST Alpha Vape",
                             "1g", 2.22, "vape", "adult", 1, timestamp),
            ],
        ),
        make_shop(
            "md-frederick-test-beta",
            "TEST Beta Dispensary",
            "200 TEST Beta Street",
            "(301) 555-0102",
            timestamp,
            [
                make_product("md-frederick-test-beta", "TEST Brand", "TEST Beta Pre-Roll",
                             "1g", 3.33, "pre-roll", "med", 1, timestamp),
                make_product("md-frederick-test-beta", "TEST Brand", "TEST Beta Edible",
                             "Each", 4.44, "edible", "med", None, timestamp),
            ],
        ),
        make_shop(
            "md-frederick-test-gamma",
            "TEST Gamma Dispensary",
            "300 TEST Gamma Street",
            "(301) 555-0103",
            timestamp,
            [
                make_product("md-frederick-test-gamma", "TEST Brand", "TEST Gamma Concentrate",
                             "1g", 5.55, "concentrate", None, 1, timestamp),
                make_product("md-frederick-test-gamma", "TEST Brand", "TEST Gamma Other",
                             "Each", 6.66, "other", None, None, timestamp),
            ],
        ),
    ]
    shops.sort(key=lambda d: d["id"])
    r.add_sizes(shops)
    r.add_menus(shops)
    return {
        "schema_version": "1.2",
        "generated_at": timestamp,
        "coverage": {"zips": ["21703"], "label": "Frederick, MD"},
        "dispensaries": shops,
    }


def assert_synthetic(feed):
    names = []
    for shop in feed["dispensaries"]:
        names.append(shop["name"])
        for product in shop["products"]:
            names.append(product["name"])
            if product.get("brand"):
                names.append(product["brand"])
    bad = [n for n in names if not str(n).startswith("TEST ")]
    if bad:
        raise RuntimeError("synthetic feed has a non-TEST name: " + bad[0])


def probe_one(url, timeout=15):
    req = urllib.request.Request(url, method="GET", headers={"User-Agent": r.UA, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp.read(64)
            return {"url": url, "http_status": int(resp.status), "error": None}
    except urllib.error.HTTPError as exc:
        code = int(exc.code)
        exc.close()
        return {"url": url, "http_status": code, "error": None}
    except Exception as exc:
        return {"url": url, "http_status": None, "error": r.error_text(exc)}


def run_probes():
    results = {}
    for name, url in PROBE_TARGETS:
        results[name] = probe_one(url)
    return results


def append_log(record):
    directory = os.path.dirname(LOG_PATH)
    os.makedirs(directory, exist_ok=True)
    lines = []
    if os.path.exists(LOG_PATH):
        with open(LOG_PATH, "r", encoding="utf-8") as f:
            lines = [line for line in f.read().splitlines() if line.strip()]
    lines.append(json.dumps(record, sort_keys=True, ensure_ascii=False))
    lines = lines[-LOG_KEEP:]
    tmp = LOG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o644)
    os.replace(tmp, LOG_PATH)


def previous_success_generated_at(prev_status, prev_feed):
    if isinstance(prev_status, dict):
        value = prev_status.get("last_success_generated_at") or prev_status.get("feed_generated_at")
        if value:
            return value
    if isinstance(prev_feed, dict):
        return prev_feed.get("generated_at")
    return None


def write_status(status):
    r.atomic_write(STATUS_PATH, status)


def run(simulate_failure=False, skip_probes=False, run_id=None):
    started = utc_now()
    run_id = run_id or os.environ.get("GITHUB_RUN_ID") or "local"
    prev_feed = load_optional_json(FEED_PATH)
    prev_status = load_optional_json(STATUS_PATH)
    last_success = previous_success_generated_at(prev_status, prev_feed)
    probes = {} if skip_probes else run_probes()
    feed_written = False
    published = prev_feed if isinstance(prev_feed, dict) else None
    error = None
    ok = False

    try:
        if simulate_failure:
            raise RuntimeError("simulated failure")
        schema = r.load_json(SCHEMA_PATH)
        r.check_schema_supported(schema)
        candidate = build_synthetic_feed(started)
        assert_synthetic(candidate)
        errs = r.validate(candidate, schema)
        if errs:
            raise RuntimeError("validation failed; previous feed kept: " + "; ".join(errs[:10]))
        r.atomic_write(FEED_PATH, candidate)
        published = candidate
        feed_written = True
        ok = True
        last_success = candidate["generated_at"]
    except Exception as exc:
        error = r.error_text(exc)
        ok = False
        feed_written = False

    finished = utc_now()
    shops = shop_status_from_feed(published, ok, error)
    status = {
        "mode": MODE,
        "last_run": started,
        "finished_at": finished,
        "ok": ok,
        "status": "ok" if ok else "error",
        "feed_written": feed_written,
        "feed_generated_at": published.get("generated_at") if isinstance(published, dict) else None,
        "last_success_generated_at": last_success,
        "total_products": sum(product_counts(published).values()) if published else 0,
        "shops": shops,
        "errors": [] if ok else [error or "unknown error"],
        "probes": probes,
        "run_id": str(run_id),
    }
    write_status(status)
    append_log({
        "timestamp": finished,
        "run_id": str(run_id),
        "mode": MODE,
        "ok": ok,
        "product_counts": product_counts(published),
        "error": None if ok else (error or "unknown error"),
    })
    print(json.dumps({
        "ok": ok,
        "mode": MODE,
        "feed_written": feed_written,
        "generated_at": status["feed_generated_at"],
        "errors": status["errors"],
        "probes": {k: {"http_status": v.get("http_status"), "error": v.get("error")}
                   for k, v in probes.items()},
    }, sort_keys=True))
    return 0 if ok else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description="Publish the Phase 1 synthetic Weedo feed.")
    parser.add_argument("--simulate-failure", action="store_true",
                        help="testing only: fail the run and keep the previous feed")
    parser.add_argument("--skip-probes", action="store_true",
                        help="testing only: skip live reachability probes")
    parser.add_argument("--run-id", default=None)
    args = parser.parse_args(argv)

    lock = r.acquire_lock(LOCK_PATH)
    if lock is None:
        print(utc_now() + " another refresh is running; skipped")
        return 0
    try:
        return run(args.simulate_failure, args.skip_probes, args.run_id)
    finally:
        lock.close()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(1)
