#!/usr/bin/env python3
"""Collect a real schema 1.3 preview. Does not write the Pages feed."""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.join(ROOT, "kit")
PREVIEW = os.path.join(ROOT, "artifacts", "preview")
sys.path.insert(0, ROOT)
sys.path.insert(0, KIT)
import refresh as r  # noqa: E402
import real_publish  # noqa: E402

PAGES_FEED = os.path.join(ROOT, "feed.json")


def pages_bytes():
    with open(PAGES_FEED, "rb") as f:
        return f.read()


def sweetbuds_shop(timestamp):
    path = os.path.join(ROOT, "ops", "sweetbuds.json")
    if not os.path.isfile(path):
        return None
    shop = r.load_json(path)
    if shop.get("id") != r.SB_ID or not shop.get("products"):
        raise RuntimeError("ops/sweetbuds.json is not a Sweet Buds dispensary")
    shop = dict(shop)
    shop["products"] = sorted(shop["products"], key=lambda p: p["id"])
    r.add_sizes([shop])
    r.add_menus([shop])
    r.add_v13([shop])
    return shop


def coverage(feed):
    stats = {
        "products": 0,
        "terpenes": 0,
        "terpenes_with_pct": 0,
        "total_terpenes_pct": 0,
        "original_price_usd": 0,
        "thc_pct": 0,
        "cbd_pct": 0,
    }
    for shop in feed.get("dispensaries") or []:
        for product in shop.get("products") or []:
            stats["products"] += 1
            terpenes = product.get("terpenes")
            if terpenes:
                stats["terpenes"] += 1
                if any(item.get("pct") is not None for item in terpenes):
                    stats["terpenes_with_pct"] += 1
            if product.get("total_terpenes_pct") is not None:
                stats["total_terpenes_pct"] += 1
            if product.get("original_price_usd") is not None:
                stats["original_price_usd"] += 1
            if product.get("thc_pct") is not None:
                stats["thc_pct"] += 1
            if product.get("cbd_pct") is not None:
                stats["cbd_pct"] += 1
    return stats


def main(argv=None):
    parser = argparse.ArgumentParser(description="Collect a real schema 1.3 preview artifact.")
    parser.add_argument("--output-dir", default=PREVIEW)
    args = parser.parse_args(argv)
    output_dir = os.path.abspath(args.output_dir)
    if os.path.realpath(output_dir) == os.path.realpath(ROOT):
        raise SystemExit("preview output must not be the repository root")
    before = pages_bytes()
    started = r.now_utc()
    fresh = {}
    errors = []
    try:
        disp, products = r.build_gleaf(False, r.now_utc())
        products = r.assign_ids(r.GLEAF_ID, products)
        products = [p for p in products if isinstance(p.get("name"), str) and p["name"].strip()]
        if not products:
            raise RuntimeError("gLeaf returned no named products")
        disp["products"] = products
        fresh[r.GLEAF_ID] = disp
    except Exception as exc:
        errors.append("gLeaf: " + r.error_text(exc))
    try:
        disp, products = r.build_gg(False, r.now_utc())
        products = r.assign_ids(r.GG_ID, products)
        products = [p for p in products if isinstance(p.get("name"), str) and p["name"].strip()]
        if not products:
            raise RuntimeError("Green Goods returned no named products")
        disp["products"] = products
        fresh[r.GG_ID] = disp
    except Exception as exc:
        errors.append("Green Goods: " + r.error_text(exc))
    try:
        sb = sweetbuds_shop(started)
        if sb:
            fresh[r.SB_ID] = sb
    except Exception as exc:
        errors.append("Sweet Buds: " + r.error_text(exc))

    finished = r.now_utc()
    feed, status, written = real_publish.assemble(
        None, fresh, started, finished, os.environ.get("GITHUB_RUN_ID") or "preview-local", None
    )
    if feed is None:
        feed = {
            "schema_version": "1.3",
            "generated_at": started,
            "coverage": {"zips": ["21703"], "label": "Frederick, MD"},
            "dispensaries": sorted(fresh.values(), key=lambda d: d["id"]),
        }
        r.add_sizes(feed["dispensaries"])
        r.add_menus(feed["dispensaries"])
        r.add_v13(feed["dispensaries"])
        per_shop, total = real_publish.counts_from_feed(feed)
        for did in real_publish.SHOP_IDS:
            status["shops"][did]["products"] = per_shop.get(did, 0)
        status["total_products"] = total
        status["feed_generated_at"] = feed["generated_at"]
    schema = r.load_json(os.path.join(KIT, "schema.json"))
    errs = r.validate(feed, schema)
    if errs:
        raise RuntimeError("preview feed failed schema 1.3: " + "; ".join(errs[:10]))
    real_publish.assert_status_shape(status)
    real_publish.assert_counts_match_feed(status, feed)
    os.makedirs(output_dir, exist_ok=True)
    r.atomic_write(os.path.join(output_dir, "feed.json"), feed)
    r.atomic_write(os.path.join(output_dir, "status.json"), status)
    if pages_bytes() != before:
        raise RuntimeError("preview collection changed the Pages feed.json")
    summary = {
        "feed_written_by_contract": written,
        "status": status["status"],
        "shops": {did: status["shops"][did]["products"] for did in real_publish.SHOP_IDS},
        "coverage": coverage(feed),
        "errors": status["errors"] + errors,
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print("preview collection failed: " + str(exc), file=sys.stderr)
        sys.exit(1)
