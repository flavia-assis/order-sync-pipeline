"""Compare the local orders table with Spanner's daily export."""
import json
import os
import sys

from app.pubsub import load_jsonl
from app.warehouse import Warehouse

HERE = os.path.dirname(os.path.abspath(__file__))
SPANNER_EXPORT = os.path.join(HERE, "..", "data", "spanner_orders_2026-10-27.jsonl")
ORDER_FIELDS = ("customer_id", "status", "amount_cents", "commit_ts")


def _order_values(order):
    return tuple(order[field] for field in ORDER_FIELDS)


def _format_order(values):
    return json.dumps(dict(zip(ORDER_FIELDS, values)), sort_keys=True)


def compare_orders(actual_rows, expected_orders):
    expected = {order["order_id"]: _order_values(order) for order in expected_orders}
    actual = {}
    for row in actual_rows:
        actual.setdefault(row[0], []).append(tuple(row[1:]))

    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    duplicated = {
        order_id: len(rows)
        for order_id, rows in sorted(actual.items())
        if len(rows) > 1
    }
    outdated = {
        order_id: {
            "expected": expected[order_id],
            "actual": rows,
        }
        for order_id, rows in sorted(actual.items())
        if order_id in expected and any(row != expected[order_id] for row in rows)
    }
    return missing, extra, duplicated, outdated


def reconcile(db="warehouse.db", export=SPANNER_EXPORT):
    expected_orders = load_jsonl(export)
    warehouse = Warehouse(db)
    try:
        actual_rows = warehouse.query(
            "SELECT order_id, customer_id, status, amount_cents, commit_ts FROM orders")
    finally:
        warehouse.db.close()

    missing, extra, duplicated, outdated = compare_orders(actual_rows, expected_orders)
    print(f"Missing orders ({len(missing)}): {', '.join(missing) if missing else 'none'}")
    print(f"Extra orders ({len(extra)}): {', '.join(extra) if extra else 'none'}")
    print("Duplicated orders:")
    if duplicated:
        for order_id, count in duplicated.items():
            print(f"  {order_id}: {count} rows")
    else:
        print("  none")
    print("Outdated orders:")
    if outdated:
        for order_id, values in outdated.items():
            actual = ", ".join(_format_order(row) for row in values["actual"])
            print(f"  {order_id}: expected {_format_order(values['expected'])}; actual {actual}")
    else:
        print("  none")

    return int(bool(missing or extra or duplicated or outdated))


def main():
    return reconcile()


if __name__ == "__main__":
    sys.exit(main())
