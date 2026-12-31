#!/usr/bin/env python3
"""Tests for schema 1.3 source mapping. No network."""
import os
import sys
import unittest

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, "kit"))
import refresh as r


class Schema13Tests(unittest.TestCase):
    def test_schema_version(self):
        schema = r.load_json(os.path.join(ROOT, "kit", "schema.json"))
        r.check_schema_supported(schema)
        self.assertEqual(schema["properties"]["schema_version"]["const"], "1.3")

    def test_jane_zero_is_not_reported(self):
        self.assertIsNone(r.jane_reported(0))
        self.assertIsNone(r.jane_reported(0.0))
        self.assertEqual(r.jane_reported(1.25), 1.25)

    def test_jane_uses_weight_lab_and_drops_zeros(self):
        product = {
            "percent_thc": 11.1,
            "percent_cbd": 0,
            "terpenes": [],
            "lab_results": [
                {
                    "price_id": "half_ounce",
                    "lab_results": [
                        {"unit": "%", "value": 20.12, "unit_id": "THC"},
                        {"unit": "%", "value": 0, "unit_id": "CBD"},
                        {"unit": "%", "value": 0.44, "unit_id": "BetaCaryophyllene"},
                        {"unit": "%", "value": 0.16, "unit_id": "BetaMyrcene"},
                        {"unit": "%", "value": 0, "unit_id": "Limonene"},
                        {"unit": "%", "value": 1.97, "unit_id": "TotalTerpenes"},
                    ],
                },
                {
                    "price_id": "ounce",
                    "lab_results": [
                        {"unit": "%", "value": 21.97, "unit_id": "THC"},
                        {"unit": "%", "value": 0.10, "unit_id": "CBD"},
                        {"unit": "%", "value": 2.40, "unit_id": "TotalTerpenes"},
                    ],
                },
            ],
        }
        thc, cbd, terpenes, total = r.jane_labs(product, "half_ounce")
        self.assertEqual(thc, 20.12)
        self.assertIsNone(cbd)
        self.assertEqual(terpenes, [
            {"name": "BetaCaryophyllene", "pct": 0.44},
            {"name": "BetaMyrcene", "pct": 0.16},
        ])
        self.assertEqual(total, 1.97)
        thc2, cbd2, terpenes2, total2 = r.jane_labs(product, "ounce")
        self.assertEqual(thc2, 21.97)
        self.assertEqual(cbd2, 0.10)
        self.assertIsNone(terpenes2)
        self.assertEqual(total2, 2.40)

    def test_jane_falls_back_only_without_weight_lab(self):
        product = {"percent_thc": 18.5, "percent_cbd": 0, "terpenes": [], "lab_results": []}
        thc, cbd, terpenes, total = r.jane_labs(product, "gram")
        self.assertEqual(thc, 18.5)
        self.assertIsNone(cbd)
        self.assertIsNone(terpenes)
        self.assertIsNone(total)

    def test_jane_original_price_only_when_list_is_higher(self):
        product = {"price_gram": 49.95, "discounted_price_gram": 39.96}
        self.assertEqual(r.jane_original_price(product, "gram"), 49.95)
        self.assertIsNone(r.jane_original_price({"price_gram": 40, "discounted_price_gram": 40}, "gram"))
        self.assertIsNone(r.jane_original_price({"price_gram": 40}, "gram"))

    def test_gleaf_terpene_names_and_total(self):
        strain = {"terpenes": [{"name": "Myrcene"}, {"name": "Limonene"}]}
        self.assertEqual(r.gleaf_terpenes(strain), [
            {"name": "Limonene", "pct": None},
            {"name": "Myrcene", "pct": None},
        ])
        self.assertIsNone(r.gleaf_terpenes({}))
        self.assertEqual(r.gleaf_pct({"unitAbbr": "%", "value": [2.14]}), 2.14)
        self.assertIsNone(r.gleaf_pct({"unitAbbr": "%", "value": [1.0, 2.0]}))

    def test_gleaf_original_price_only_with_promo(self):
        self.assertEqual(r.gleaf_original_price({"price": 40, "promoPrice": 30}), 40)
        self.assertIsNone(r.gleaf_original_price({"price": 40, "promoPrice": None}))
        self.assertIsNone(r.gleaf_original_price({"price": 40, "promoPrice": 40}))

    def test_product_validates_with_new_fields(self):
        schema = r.load_json(os.path.join(ROOT, "kit", "schema.json"))
        feed = r.load_json(os.path.join(ROOT, "kit", "seed-feed.json"))
        product = feed["dispensaries"][0]["products"][0]
        product["terpenes"] = [{"name": "Myrcene", "pct": None}]
        product["total_terpenes_pct"] = 1.5
        product["original_price_usd"] = 9.99
        self.assertEqual(r.validate(feed, schema), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
