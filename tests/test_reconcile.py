import contextlib
import io
import json
import os
import tempfile
import unittest

from app.reconcile import reconcile
from app.warehouse import Warehouse


class ReconcileTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.temp_dir.name, "warehouse.db")
        self.export = os.path.join(self.temp_dir.name, "spanner.jsonl")

    def tearDown(self):
        self.temp_dir.cleanup()

    def write_export(self, orders):
        with open(self.export, "w", encoding="utf-8") as export:
            for order in orders:
                export.write(json.dumps(order) + "\n")

    def write_orders(self, rows):
        warehouse = Warehouse(self.db, fail_every=0)
        try:
            for row in rows:
                warehouse.write(
                    "INSERT INTO orders (order_id, customer_id, status, amount_cents, commit_ts) "
                    "VALUES (?, ?, ?, ?, ?)",
                    row)
        finally:
            warehouse.db.close()

    def test_matching_orders_return_zero_and_list_empty_categories(self):
        expected = {
            "order_id": "O-1",
            "customer_id": "C-1",
            "status": "PAID",
            "amount_cents": 2450,
            "commit_ts": "2026-10-27T08:00:00.000000Z",
        }
        self.write_export([expected])
        self.write_orders([("O-1", "C-1", "PAID", 2450, expected["commit_ts"])])
        output = io.StringIO()

        with contextlib.redirect_stdout(output):
            result = reconcile(self.db, self.export)

        self.assertEqual(result, 0)
        self.assertIn("Missing orders (0): none", output.getvalue())
        self.assertIn("Extra orders (0): none", output.getvalue())
        self.assertIn("Duplicated orders:\n  none", output.getvalue())
        self.assertIn("Outdated orders:\n  none", output.getvalue())

    def test_differences_are_reported_and_return_one(self):
        expected = [
            {"order_id": "O-1", "customer_id": "C-1", "status": "PAID",
             "amount_cents": 2450, "commit_ts": "2026-10-27T08:00:00.000000Z"},
            {"order_id": "O-2", "customer_id": "C-2", "status": "CREATED",
             "amount_cents": 3999, "commit_ts": "2026-10-27T08:01:00.000000Z"},
            {"order_id": "O-4", "customer_id": "C-4", "status": "SHIPPED",
             "amount_cents": 5000, "commit_ts": "2026-10-27T08:03:00.000000Z"},
        ]
        self.write_export(expected)
        self.write_orders([
            ("O-1", "C-1", "PAID", 2450, expected[0]["commit_ts"]),
            ("O-1", "C-1", "CREATED", 2450, "2026-10-27T07:59:00.000000Z"),
            ("O-3", "C-3", "PAID", 1299, "2026-10-27T08:02:00.000000Z"),
            ("O-4", "C-4", "PAID", 5000, "2026-10-27T08:02:00.000000Z"),
        ])
        output = io.StringIO()

        with contextlib.redirect_stdout(output):
            result = reconcile(self.db, self.export)

        self.assertEqual(result, 1)
        report = output.getvalue()
        self.assertIn("Missing orders (1): O-2", report)
        self.assertIn("Extra orders (1): O-3", report)
        self.assertIn("O-1: 2 rows", report)
        self.assertIn("O-4:", report)


if __name__ == "__main__":
    unittest.main()
