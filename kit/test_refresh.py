#!/usr/bin/env python3
"""Offline tests for failure handling, validation, Sweet Buds and locking.
Run: python3 -B test_refresh.py
No network or hosting access is used.
"""
import contextlib
import copy
import datetime as dt
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import refresh as r


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="weedo-test-")
        self.private = os.path.join(self.tmp, "private")
        self.out = os.path.join(self.tmp, "public")
        os.makedirs(self.private)
        os.makedirs(self.out)
        self.seed = r.load_json(os.path.join(BASE, "seed-feed.json"))
        self.sb = [d for d in self.seed["dispensaries"] if d["id"] == r.SB_ID][0]
        self.sbpath = os.path.join(self.private, "sweetbuds.json")
        self.config = os.path.join(self.private, "config.json")
        self.write(self.sbpath, self.sb)
        self.write(os.path.join(self.out, "feed.json"), self.seed)
        self.write(self.config, {
            "output_dir": self.out,
            "sweetbuds_file": "sweetbuds.json",
            "seed_feed": os.path.join(BASE, "seed-feed.json"),
        })
        r.load_config(self.config)
        self.saved = (r.build_gleaf, r.build_gg, r.assign_ids)
        self.invalid = False
        seed = self.seed
        test = self

        def builder(did):
            def build(offline, timestamp):
                d = copy.deepcopy([x for x in seed["dispensaries"] if x["id"] == did][0])
                products = d.pop("products")
                d["fetched_at"] = timestamp
                for p in products:
                    p["fetched_at"] = timestamp
                if test.invalid:
                    products[0]["price_usd"] = "not a price"
                return d, products
            return build

        r.build_gleaf = builder(r.GLEAF_ID)
        r.build_gg = builder(r.GG_ID)
        r.assign_ids = lambda did, products: sorted(products, key=lambda p: p["id"])

    def tearDown(self):
        r.build_gleaf, r.build_gg, r.assign_ids = self.saved
        shutil.rmtree(self.tmp)

    def write(self, path, value):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(value, f)

    def run_refresh(self, simulate=None):
        with contextlib.redirect_stdout(io.StringIO()):
            code = r.run(simulate)
        return code, r.load_json(os.path.join(self.out, "status.json"))

    def feed_bytes(self):
        with open(os.path.join(self.out, "feed.json"), "rb") as f:
            return f.read()

    def shop(self, did):
        feed = r.load_json(os.path.join(self.out, "feed.json"))
        return [d for d in feed["dispensaries"] if d["id"] == did][0]

    def original(self, did):
        return [d for d in self.seed["dispensaries"] if d["id"] == did][0]

    def test_success_and_determinism(self):
        code, status = self.run_refresh()
        self.assertEqual(code, 0)
        self.assertTrue(status["feed_written"])
        first = r.load_json(os.path.join(self.out, "feed.json"))
        self.assertEqual(r.validate(first, r.load_json(os.path.join(BASE, "schema.json"))), [])
        self.run_refresh()
        second = r.load_json(os.path.join(self.out, "feed.json"))

        def strip(v):
            if isinstance(v, dict):
                return {k: strip(x) for k, x in v.items() if k not in ("fetched_at", "generated_at")}
            if isinstance(v, list):
                return [strip(x) for x in v]
            return v
        self.assertEqual(strip(first), strip(second))
        self.assertEqual(self.shop(r.SB_ID), self.sb)
        self.assertEqual(sorted(os.listdir(self.out)), ["feed.json", "status.json"])

    def test_one_shop_failure(self):
        for short, did in (("gleaf", r.GLEAF_ID), ("green-goods", r.GG_ID)):
            self.write(os.path.join(self.out, "feed.json"), self.seed)
            code, status = self.run_refresh([short])
            self.assertEqual(code, 2)
            self.assertEqual(status["status"], "degraded")
            self.assertEqual(status["shops"][did]["status"], "error")
            self.assertTrue(status["shops"][did]["kept_previous"])
            self.assertIn("simulated", status["shops"][did]["error"])
            self.assertEqual(self.shop(did), self.original(did))

    def test_both_live_shops_fail(self):
        before = self.feed_bytes()
        code, status = self.run_refresh(["gleaf", "green-goods"])
        self.assertEqual(code, 1)
        self.assertEqual(status["status"], "error")
        self.assertFalse(status["feed_written"])
        self.assertEqual(before, self.feed_bytes())

    def test_invalid_feed_not_published(self):
        before = self.feed_bytes()
        self.invalid = True
        code, status = self.run_refresh()
        self.assertEqual(code, 1)
        self.assertIn("validation failed", status["errors"][0])
        self.assertEqual(before, self.feed_bytes())

    def test_bad_sweetbuds(self):
        older = copy.deepcopy(self.sb)
        older["fetched_at"] = "2020-01-01T00:00:00Z"
        for p in older["products"]:
            p["fetched_at"] = "2020-01-01T00:00:00Z"
        for mode in ("missing", "corrupt", "older"):
            if mode == "missing":
                os.unlink(self.sbpath)
            elif mode == "corrupt":
                with open(self.sbpath, "w") as f:
                    f.write("{broken")
            else:
                self.write(self.sbpath, older)
            code, status = self.run_refresh()
            self.assertEqual(code, 2)
            self.assertEqual(status["shops"][r.SB_ID]["status"], "error")
            self.assertEqual(self.shop(r.SB_ID), self.sb)

    def test_new_sweetbuds_and_stale(self):
        newer = copy.deepcopy(self.sb)
        timestamp = r.now_utc()
        newer["fetched_at"] = timestamp
        newer["products"] = newer["products"][:-1]
        for p in newer["products"]:
            p["fetched_at"] = timestamp
        self.write(self.sbpath, newer)
        code, status = self.run_refresh(["gleaf", "green-goods"])
        self.assertEqual(code, 2)
        self.assertTrue(status["feed_written"])
        self.assertEqual(self.shop(r.SB_ID), newer)
        self.write(self.sbpath, self.sb)
        self.write(os.path.join(self.out, "feed.json"), self.seed)
        cfg = dict(r.CFG)
        original_now = r.now_utc
        try:
            future = r.parse_time(self.sb["fetched_at"]) + dt.timedelta(hours=30)
            r.now_utc = lambda: future.strftime("%Y-%m-%dT%H:%M:%SZ")
            code, status = self.run_refresh()
        finally:
            r.now_utc = original_now
            r.CFG = cfg
        self.assertTrue(status["sweetbuds"]["stale"])
        self.assertEqual(self.shop(r.SB_ID), self.sb)

    def test_corrupt_previous_feed(self):
        path = os.path.join(self.out, "feed.json")
        with open(path, "wb") as f:
            f.write(b"broken")
        code, status = self.run_refresh()
        self.assertEqual(code, 1)
        self.assertEqual(self.feed_bytes(), b"broken")

    def test_first_run_fallback(self):
        os.unlink(os.path.join(self.out, "feed.json"))
        code, status = self.run_refresh(["gleaf"])
        self.assertEqual(code, 2)
        self.assertEqual(self.shop(r.GLEAF_ID), self.original(r.GLEAF_ID))

    def test_atomic_write_failure(self):
        before = self.feed_bytes()
        saved = r.os.replace
        def fail_replace(a, b):
            if b == os.path.join(self.out, "feed.json"):
                raise OSError("simulated disk error")
            return saved(a, b)
        try:
            r.os.replace = fail_replace
            code, status = self.run_refresh()
        finally:
            r.os.replace = saved
        self.assertEqual(code, 1)
        self.assertEqual(before, self.feed_bytes())
        self.assertEqual(sorted(os.listdir(self.out)), ["feed.json", "status.json"])

    def test_lock(self):
        self.run_refresh()
        with open(os.path.join(self.out, "status.json"), "rb") as f:
            status_before = f.read()
        before = self.feed_bytes()
        lock = r.acquire_lock(r.CFG["lock_file"])
        try:
            p = subprocess.run([sys.executable, "-B", os.path.join(BASE, "refresh.py"),
                                "--config", self.config], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, universal_newlines=True)
        finally:
            lock.close()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("another refresh is running", p.stdout)
        self.assertEqual(before, self.feed_bytes())
        with open(os.path.join(self.out, "status.json"), "rb") as f:
            self.assertEqual(status_before, f.read())

    def test_eastern_window(self):
        def window(s):
            return r.in_eastern_window(r.parse_time(s))
        # Winter: UTC-5. Summer: UTC-4.
        self.assertFalse(window("2026-12-30T12:30:00Z"))
        self.assertTrue(window("2026-12-30T13:00:00Z"))
        self.assertTrue(window("2026-12-31T02:30:00Z"))
        self.assertFalse(window("2026-12-31T03:00:00Z"))
        self.assertTrue(window("2027-07-01T12:00:00Z"))
        self.assertFalse(window("2027-07-01T11:30:00Z"))
        self.assertFalse(window("2027-07-02T02:00:00Z"))

    def test_private_output_rejected(self):
        with self.assertRaises(ValueError):
            r.load_config(self.config, self.private)


class SizeGramsTests(unittest.TestCase):
    def parsers(self):
        parsers = [("selfhost", r.parse_size_g)]
        local = os.path.join(os.path.dirname(BASE), "weedo-feed", "refresh.py")
        if os.path.exists(local):
            import importlib.util
            spec = importlib.util.spec_from_file_location("weedo_local_refresh_test", local)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            parsers.append(("local", module.parse_size_g))
        return parsers

    def test_weights(self):
        cases = [
            ("3.5g", "Blue Dream", "flower", 3.5),
            ("1/8", "Blue Dream", "flower", 3.5),
            ("1/8 oz", "Blue Dream", "flower", 3.5),
            ("eighth", "Blue Dream", "flower", 3.5),
            ("1/4 oz", "Blue Dream", "flower", 7),
            ("quarter", "Blue Dream", "flower", 7),
            ("1/2 oz", "Blue Dream", "flower", 14),
            ("half oz", "Blue Dream", "flower", 14),
            ("1oz", "Blue Dream", "flower", 28),
            ("28g", "Blue Dream", "flower", 28),
            ("1g", "Blue Dream", "vape", 1),
            ("0.5g", "Blue Dream", "vape", 0.5),
            (".5g", "Blue Dream", "vape", 0.5),
            ("7g", "Blue Dream", "flower", 7),
            ("14g", "Blue Dream", "flower", 14),
            ("⅛ oz", "Blue Dream", "flower", 3.5),
            ("1 oz", "Blue Dream [28g]", "flower", 28),
            (None, "Blue Dream 3.5g", "flower", 3.5),
            (None, "Blue Dream [1/8]", "flower", 3.5),
            ("Each", "Blue Dream 7 grams", "flower", 7),
            ("5 x 0.5g", "Pre-Roll", "pre-roll", 2.5),
            ("0.5g x 5", "Pre-Roll", "pre-roll", 2.5),
            (None, "Pre-Rolls 5 × 0.5g", "pre-roll", 2.5),
            (".5g x 5 pre-rolls, 2.5g total", "Blue Z [2.5g]", "pre-roll", 2.5),
            ("1.75g", "Quickies 5pk of 0.35g Pre Rolls", "pre-roll", 1.75),
            (None, "Glitter Bomb [2pck x .5g]", "pre-roll", 1),
            (".5g", "Alien Burger [0.5g x 2]", "pre-roll", 1),
            ("1g", "AK-47 Pre-Roll 0.5g 2-Pack", "pre-roll", 1),
            ("2.5g total 5pk", "Pre-Roll", "pre-roll", 2.5),
            ("2g", "Blue Dream [2000mg]", "vape", 2),
            ("7g", "HiRoller Kit - 7g - 2x4", "flower", 7),
            ("3.5g", "10Gs", "flower", 3.5),
            ("1g", "Diamond - 1g - Isolate", "concentrate", 1),
        ]
        for label, parse in self.parsers():
            for size, name, category, expected in cases:
                with self.subTest(parser=label, size=size, name=name):
                    actual = parse(size, name, category)
                    self.assertEqual(actual, expected)
                    self.assertNotIsInstance(actual, bool)

    def test_unknown_or_ambiguous(self):
        cases = [
            ("100mg", "Gummies", "edible"),
            (".1g", "Chews 10ct of 10mg", "edible"),
            ("12oz", "Blue Razz [12oz] (10mg)", "edible"),
            ("1.75g", "Gut 44:18:1", "edible"),
            ("15ml", "Unwind", "other"),
            ("12 fl oz", "Tincture", "other"),
            ("1.2g", "Cosmec Healing Connect Tincture 1200MG CBD", "other"),
            (".1g", "10ct of 10mg RSO Capsules", "concentrate"),
            ("100mg", "Some product", "concentrate"),
            ("Each", "Bic lighter", "other"),
            ("5pk", "Pre-Rolls", "pre-roll"),
            ("10ct", "Product", "other"),
            (None, None, "flower"),
            (None, "Classic 1 1/4", "other"),
            (None, "1/2 Pound Ground Coffee", "other"),
            ("1/2 pound", "Product", "flower"),
            ("half", "Product", "flower"),
            (None, "Half Moonana", "flower"),
            ("12oz", "Product", "flower"),
            ("3/8 oz", "Product", "flower"),
            ("1/0 oz", "Product", "flower"),
            ("0g", "Product", "flower"),
            ("-1g", "Product", "flower"),
            ("0.75", "Cherry Maui Wowie", "pre-roll"),
            ("3.5g - 7g", "Product", "flower"),
            ("3-7g", "Product", "flower"),
            ("1g + 2g", "Product", "flower"),
            ("2 x 3 x 1g", "Product", "pre-roll"),
            ("1g 2pk", "Fruit Loot", "pre-roll"),
            (".5g (2pk)", "Duo", "vape"),
            (".5g", "AK-47 Pre-Roll 0.5g 2-Pack", "pre-roll"),
            ("2.5g", "5 Pack Pre-Roll | 2.5g", "pre-roll"),
            ("3.5g", "Apple Crisp [4.2g]", "flower"),
            (".5g", "Mexican Flan [1g]", "pre-roll"),
            (".5g x 5 pre-rolls, 3g total", "Product", "pre-roll"),
            ("2g", "5 x 0.5g", "pre-roll"),
        ]
        for label, parse in self.parsers():
            for size, name, category in cases:
                with self.subTest(parser=label, size=size, name=name):
                    self.assertIsNone(parse(size, name, category))

    def test_schema_optional_nullable(self):
        schema = r.load_json(os.path.join(BASE, "schema.json"))
        feed = r.load_json(os.path.join(BASE, "seed-feed.json"))
        self.assertEqual(feed["schema_version"], "1.3")
        self.assertEqual(r.validate(feed, schema), [])
        p = feed["dispensaries"][0]["products"][0]
        original = p["size"]
        for value in (None, 0.5, 3):
            p["size_g"] = value
            self.assertEqual(r.validate(feed, schema), [])
        p["size_g"] = "3.5"
        self.assertTrue(r.validate(feed, schema))
        del p["size_g"]
        self.assertEqual(r.validate(feed, schema), [])
        r.add_sizes(feed["dispensaries"])
        self.assertEqual(p["size"], original)


def _make_legacy(feed):
    feed = copy.deepcopy(feed)
    feed["schema_version"] = "1.0"
    for d in feed["dispensaries"]:
        for p in d["products"]:
            p.pop("size_g", None)
            p.pop("menu", None)
    return feed


class SizeMigrationTests(unittest.TestCase):
    setUp = RefreshTests.setUp
    tearDown = RefreshTests.tearDown
    write = RefreshTests.write
    run_refresh = RefreshTests.run_refresh
    feed_bytes = RefreshTests.feed_bytes
    shop = RefreshTests.shop
    original = RefreshTests.original

    def legacy(self):
        self.write(os.path.join(self.out, "feed.json"), _make_legacy(self.seed))
        sb = copy.deepcopy(self.sb)
        for p in sb["products"]:
            p.pop("size_g", None)
            p.pop("menu", None)
        self.write(self.sbpath, sb)

    def test_legacy_feed_is_upgraded(self):
        self.legacy()
        for info in self.seed["dispensaries"]:
            for p in info["products"]:
                p.pop("size_g", None)
                p.pop("menu", None)
        expected = copy.deepcopy(_make_legacy(self.seed))
        r.add_sizes(expected["dispensaries"])
        r.add_menus(expected["dispensaries"])
        r.add_v13(expected["dispensaries"])
        code, status = self.run_refresh(["gleaf"])
        self.assertEqual(code, 2, status)
        self.assertTrue(status["feed_written"])
        feed = r.load_json(os.path.join(self.out, "feed.json"))
        self.assertEqual(feed["schema_version"], "1.3")
        ids = lambda f: [[p["id"] for p in d["products"]] for d in f["dispensaries"]]
        self.assertEqual(ids(feed), ids(expected))
        for d in feed["dispensaries"]:
            self.assertEqual([p["id"] for p in d["products"]], sorted(p["id"] for p in d["products"]))
            for p in d["products"]:
                self.assertIn("size_g", p)
                self.assertEqual(p["size_g"], r.parse_size_g(p["size"], p["name"], p["category"]))
        self.assertEqual(self.shop(r.GLEAF_ID),
                         [d for d in expected["dispensaries"] if d["id"] == r.GLEAF_ID][0])

    def test_failed_legacy_upgrade_keeps_file(self):
        self.legacy()
        before = self.feed_bytes()
        code, status = self.run_refresh(["gleaf", "green-goods"])
        self.assertEqual(code, 1)
        self.assertFalse(status["feed_written"])
        self.assertEqual(before, self.feed_bytes())


def _menu_collectors():
    out = [("selfhost", r)]
    local = os.path.join(os.path.dirname(BASE), "weedo-feed", "refresh.py")
    if os.path.exists(local):
        import importlib.util
        spec = importlib.util.spec_from_file_location("weedo_local_menu_test", local)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        out.append(("local", module))
    return out


class MenuTests(unittest.TestCase):
    TS = "2026-12-29T23:00:00Z"

    def test_gleaf_menu(self):
        def product(vid, name, price, promo=None):
            return {"name": name, "category": {"name": "Flower"},
                    "variants": [{"id": vid, "name": "3.5g", "price": price,
                                  "promoPrice": promo, "availableQty": 1}]}
        data = {
            "Medical": {"list": [product(1, "Both", 30), product(2, "Medical only", 40),
                                 product(3, "Same price", 25)]},
            "Recreational": {"list": [product(1, "Both", 50, 35), product(3, "Same price", 25),
                                      product(4, "Adult only", 45)]},
        }
        for label, mod in _menu_collectors():
            with self.subTest(collector=label):
                rows = mod.assign_ids(mod.GLEAF_ID, mod.gleaf_products(data, self.TS))
                got = {p["name"]: (p["menu"], p["price_usd"]) for p in rows}
                self.assertEqual(got, {"Both": ("adult", 35), "Medical only": ("med", 40),
                                       "Same price": ("adult", 25), "Adult only": ("adult", 45)})

    def test_green_goods_menu(self):
        def product(pid, name, price):
            return {"product_id": pid, "name": name, "brand": "B", "kind": "flower",
                    "amount": "3.5g", "price_each": price}
        menus = {
            "au": [product(1, "Shared id", 40), product(2, "Shared name", 41), product(4, "Adult only", 42)],
            "med": [product(1, "Shared id", 30), product(20, "Shared name", 31), product(3, "Medical only", 32)],
        }
        for label, mod in _menu_collectors():
            with self.subTest(collector=label):
                rows = mod.assign_ids(mod.GG_ID, mod.gg_products(menus, self.TS))
                got = {p["name"]: (p["menu"], p["price_usd"]) for p in rows}
                self.assertEqual(got, {"Shared id": ("adult", 40), "Shared name": ("adult", 41),
                                       "Adult only": ("adult", 42), "Medical only": ("med", 32)})

    def test_sweetbuds_menu_requires_explicit_type(self):
        base = "https://dutchie.com/embedded-menu/sweetbuds-dispensary1"
        cases = [
            ({"name": "Medical Flowers", "page_url": base + "/product/medical-flowers"}, None, None),
            ({}, base, None),
            ({"menuType": "rec"}, None, "adult"),
            ({"pricingType": "med"}, None, "med"),
            ({"page_url": base + "/product/x?menuType=med"}, None, "med"),
            ({}, base + "?pricingType=rec", "adult"),
            ({"menuType": "rec", "pricingType": "rec"}, base, "adult"),
            ({"menuType": "rec"}, base + "?menuType=med", None),
            ({"menuType": "both"}, None, None),
        ]
        for label, mod in _menu_collectors():
            for row, url, expected in cases:
                with self.subTest(collector=label, row=row, url=url):
                    self.assertEqual(mod.sweetbuds_menu(row, url), expected)

    def test_menu_schema(self):
        schema = r.load_json(os.path.join(BASE, "schema.json"))
        feed = r.load_json(os.path.join(BASE, "seed-feed.json"))
        p = feed["dispensaries"][0]["products"][0]
        self.assertEqual(feed["schema_version"], "1.3")
        for value in ("adult", "med", None):
            p["menu"] = value
            self.assertEqual(r.validate(feed, schema), [])
        p["menu"] = "recreational"
        self.assertTrue(r.validate(feed, schema))
        del p["menu"]
        self.assertEqual(r.validate(feed, schema), [])


class MenuMigrationTests(unittest.TestCase):
    setUp = RefreshTests.setUp
    tearDown = RefreshTests.tearDown
    write = RefreshTests.write
    run_refresh = RefreshTests.run_refresh
    feed_bytes = RefreshTests.feed_bytes
    shop = RefreshTests.shop
    original = RefreshTests.original

    def test_fresh_and_retained_menus(self):
        # The fresh gLeaf result differs from the previous one; failed Green Goods keeps its old tags.
        previous = copy.deepcopy(self.seed)
        for d in previous["dispensaries"]:
            if d["id"] == r.GLEAF_ID:
                for p in d["products"]:
                    p["menu"] = "med"
        self.write(os.path.join(self.out, "feed.json"), previous)
        self.sb["products"][0]["menu"] = "med"
        self.write(self.sbpath, self.sb)
        code, status = self.run_refresh(["green-goods"])
        self.assertEqual(code, 2, status)
        self.assertEqual([p["menu"] for p in self.shop(r.GLEAF_ID)["products"]],
                         [p["menu"] for p in self.original(r.GLEAF_ID)["products"]])
        self.assertEqual(self.shop(r.GG_ID), self.original(r.GG_ID))
        self.assertEqual(self.shop(r.SB_ID)["products"][0]["menu"], "med")

    def test_upgrade_from_1_1(self):
        old = copy.deepcopy(self.seed)
        old["schema_version"] = "1.1"
        for d in old["dispensaries"]:
            for p in d["products"]:
                p.pop("menu", None)
        self.write(os.path.join(self.out, "feed.json"), old)
        sb = copy.deepcopy(old["dispensaries"])
        self.write(self.sbpath, [d for d in sb if d["id"] == r.SB_ID][0])

        before = self.feed_bytes()
        code, status = self.run_refresh(["gleaf", "green-goods"])
        self.assertEqual(code, 1)
        self.assertEqual(before, self.feed_bytes())

        code, status = self.run_refresh(["gleaf"])
        self.assertEqual(code, 2, status)
        feed = r.load_json(os.path.join(self.out, "feed.json"))
        self.assertEqual(feed["schema_version"], "1.3")
        self.assertTrue(all(p["menu"] is None for p in self.shop(r.GLEAF_ID)["products"]))
        pairs = lambda d: [(p["id"], p["menu"]) for p in d["products"]]
        self.assertEqual(pairs(self.shop(r.GG_ID)), pairs(self.original(r.GG_ID)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
