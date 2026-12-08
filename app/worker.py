"""The order-sync worker: receives order changes from Pub/Sub and loads them into the `orders` table.

In production each instance of this service runs on Cloud Run and Pub/Sub pushes messages to it.
"""
import logging

from app.changes import parse
from app.warehouse import WarehouseUnavailable

log = logging.getLogger("order_sync")


class Worker:
    MAX_ATTEMPTS = 3

    def __init__(self, warehouse, name="instance-1"):
        self.warehouse = warehouse
        self.name = name
        self._seen = set()  # message ids this instance already handled

    def handle(self, message):
        if message.message_id in self._seen:  # Pub/Sub can deliver the same message twice
            message.ack()
            return

        change = parse(message.data)
        try:
            self.load(change)
        except WarehouseUnavailable as error:
            message.nack()
            log.warning("%s: BigQuery unavailable, retrying %s (%s)", self.name, change.order_id, error)
            return

        self._seen.add(message.message_id)
        message.ack()

    def load(self, change):
        if change.mod_type not in ("INSERT", "UPDATE", "DELETE"):
            return

        current = self._query(
            "SELECT commit_ts FROM orders WHERE order_id = ?",
            (change.order_id,))
        tombstone = self._query(
            "SELECT commit_ts FROM order_tombstones WHERE order_id = ?",
            (change.order_id,))
        latest_ts = max(
            [row[0] for row in current + tombstone],
            default=None)

        if change.mod_type == "DELETE":
            if latest_ts is not None and change.commit_ts < latest_ts:
                return
            self._write(
                "INSERT INTO order_tombstones (order_id, commit_ts) VALUES (?, ?) "
                "ON CONFLICT(order_id) DO UPDATE SET commit_ts = excluded.commit_ts "
                "WHERE excluded.commit_ts > order_tombstones.commit_ts",
                (change.order_id, change.commit_ts))
            self._write("DELETE FROM orders WHERE order_id = ?", (change.order_id,))
            return

        if latest_ts is not None and change.commit_ts <= latest_ts:
            return

        d = change.data
        if current:
            self._write(
                "UPDATE orders SET customer_id = ?, status = ?, amount_cents = ?, commit_ts = ? WHERE order_id = ?",
                (d.get("customer_id"), d.get("status"), d.get("amount_cents"), change.commit_ts, change.order_id))
        else:
            self._write(
                "INSERT INTO orders (order_id, customer_id, status, amount_cents, commit_ts) VALUES (?, ?, ?, ?, ?)",
                (change.order_id, d.get("customer_id"), d.get("status"), d.get("amount_cents"), change.commit_ts))

    def _query(self, sql, params):
        for attempt in range(self.MAX_ATTEMPTS):
            try:
                return self.warehouse.query(sql, params)
            except WarehouseUnavailable:
                if attempt == self.MAX_ATTEMPTS - 1:
                    raise

    def _write(self, sql, params):
        for attempt in range(self.MAX_ATTEMPTS):
            try:
                return self.warehouse.write(sql, params)
            except WarehouseUnavailable:
                if attempt == self.MAX_ATTEMPTS - 1:
                    raise
