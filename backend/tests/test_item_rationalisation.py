from datetime import date
import io
import unittest
import zipfile

from app.api.routes_item_rationalisation import _xlsx_bytes
from app.services.item_rationalisation_service import (
    classify_item,
    filter_and_sort_items,
    normalize_description,
    score_duplicate_pair,
)


class ItemRationalisationTests(unittest.TestCase):
    def test_description_normalization_preserves_measurements(self):
        self.assertEqual(
            normalize_description("Pipe 6 MM x 2"),
            normalize_description("PIPE 6MM X 2"),
        )

    def test_duplicate_score_accounts_for_matching_and_conflicting_specs(self):
        base = {
            "item_code": "PIPE-01",
            "item_group_code": "PIPE",
            "alternative_code": None,
        }
        matching = score_duplicate_pair({
            **base,
            "item_description": "Stainless Steel Pipe 6 MM",
        }, {
            **base,
            "item_code": "PIPE-02",
            "item_description": "SS pipe 6MM",
        })
        conflicting = score_duplicate_pair({
            **base,
            "item_description": "Pipe 6 MM",
        }, {
            **base,
            "item_code": "PIPE-02",
            "item_description": "Pipe 8 MM",
        })

        self.assertGreaterEqual(matching["score"], 75)
        self.assertIn("Dimensions / specifications", matching["matching_attributes"])
        self.assertLess(conflicting["score"], matching["score"])
        self.assertTrue(any(
            "Specifications differ" in text
            for text in conflicting["conflicting_attributes"]
        ))

    def test_one_sale_is_reviewed_and_not_excluded_for_frequency_alone(self):
        result = classify_item({
            "lifetime_sales_count": 1,
            "sales_count_12m": 0,
            "current_stock": 0,
            "outstanding_sales_qty": 0,
            "outstanding_purchase_qty": 0,
            "last_sale_date": "2025-01-01",
        }, reference_date=date(2026, 11, 4))

        self.assertIn("Once-Off", result["classification_flags"])
        self.assertEqual(result["migration_recommendation"], "REVIEW")

    def test_recent_sale_is_active_even_when_stock_exists(self):
        result = classify_item({
            "lifetime_sales_count": 1,
            "sales_count_12m": 1,
            "current_stock": 12,
            "outstanding_sales_qty": 0,
            "outstanding_purchase_qty": 0,
            "last_sale_date": "2026-10-01",
        }, reference_date=date(2026, 11, 4))

        self.assertEqual(result["classification"], "Active")
        self.assertEqual(result["migration_recommendation"], "RETAIN")

    def test_old_item_with_no_stock_or_commitments_is_exclude_candidate(self):
        result = classify_item({
            "lifetime_sales_count": 5,
            "sales_count_12m": 0,
            "current_stock": 0,
            "outstanding_sales_qty": 0,
            "outstanding_purchase_qty": 0,
            "last_sale_date": "2022-01-01",
        }, reference_date=date(2026, 11, 4))

        self.assertIn("Potentially Obsolete", result["classification_flags"])
        self.assertEqual(result["migration_recommendation"], "EXCLUDE")

    def test_open_stock_or_orders_are_held_for_resolution(self):
        result = classify_item({
            "lifetime_sales_count": 5,
            "sales_count_12m": 0,
            "current_stock": 0,
            "outstanding_sales_qty": 0,
            "outstanding_purchase_qty": 2,
            "last_sale_date": "2022-01-01",
        }, reference_date=date(2026, 11, 4))

        self.assertEqual(result["migration_recommendation"], "HOLD")

    def test_ungrouped_filter_does_not_match_named_item_groups(self):
        rows = [
            {"item_code": "ITEM-001", "item_group_code": None},
            {"item_code": "ITEM-002", "item_group_code": "PIPE"},
        ]

        result = filter_and_sort_items(rows, item_group="__ungrouped__")

        self.assertEqual([row["item_code"] for row in result], ["ITEM-001"])

    def test_excel_export_is_a_valid_workbook_with_filter_and_freeze_pane(self):
        data = _xlsx_bytes([
            ["Item Code", "Last Sale Date", "Stock"],
            ["ITEM-001", "2026-01-02", 2.5],
        ])

        with zipfile.ZipFile(io.BytesIO(data)) as workbook:
            self.assertIsNone(workbook.testzip())
            sheet = workbook.read("xl/worksheets/sheet1.xml").decode()
            self.assertIn('<autoFilter ref="A1:C2"/>', sheet)
            self.assertIn('state="frozen"', sheet)
            self.assertIn("ITEM-001", sheet)


if __name__ == "__main__":
    unittest.main()
