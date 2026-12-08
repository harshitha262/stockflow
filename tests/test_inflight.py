import os
import time
import uuid
import threading
from concurrent.futures import ThreadPoolExecutor

import httpx
import psycopg
import pytest

BASE = os.getenv("TEST_URL", "http://localhost:8081")
OTHER = os.getenv("TEST_URL_2", "http://localhost:8082")
DB = os.environ["DATABASE_URL"]


def seed_inventory():
    sku = "TEST-INFLIGHT-" + uuid.uuid4().hex

    with psycopg.connect(DB) as conn:
        conn.execute(
            """
            INSERT INTO inventory
            (node, sku, initial, available, reserved, sold, safety)
            VALUES (%s, %s, 3, 3, 0, 0, 2)
            """,
            ("W1", sku),
        )

    return sku


def concurrent_requests(path, payload, key, count=20):
    barrier = threading.Barrier(count)

    def send(i):
        base = BASE if i % 2 == 0 else OTHER

        with httpx.Client(timeout=60) as client:
            barrier.wait(timeout=30)

            response = client.post(
                base + path,
                json=payload,
                headers={"Idempotency-Key": key},
            )

            return response.status_code, response.json()

    with ThreadPoolExecutor(max_workers=count) as executor:
        return list(executor.map(send, range(count)))


def test_inflight_reservation_idempotency():
    sku = seed_inventory()
    key = str(uuid.uuid4())

    payload = {
        "lines": [{"sku": sku, "quantity": 1}]
    }

    results = concurrent_requests(
        "/reservations", payload, key
    )

    assert results[0][0] == 201, results
    assert all(r == results[0] for r in results)

    rid = results[0][1]["reservation_id"]

    with psycopg.connect(DB) as conn:
        row = conn.execute(
            """
            SELECT initial, available, reserved, sold, safety
            FROM inventory WHERE sku = %s
            """,
            (sku,),
        ).fetchone()

        assert row == (3, 2, 1, 0, 2)

        holds = conn.execute(
            """
            SELECT count(*), sum(qty)
            FROM holds WHERE sku = %s
            """,
            (sku,),
        ).fetchone()

        assert holds == (1, 1)

        assert conn.execute(
            "SELECT count(*) FROM reservations WHERE id=%s",
            (rid,),
        ).fetchone()[0] == 1

    print("PASS: 20 duplicate reservation requests, one hold")


def test_inflight_checkout_idempotency():
    sku = seed_inventory()

    reservation = httpx.post(
        BASE + "/reservations",
        json={"lines": [{"sku": sku, "quantity": 1}]},
        headers={"Idempotency-Key": str(uuid.uuid4())},
        timeout=30,
    )

    assert reservation.status_code == 201, reservation.text

    rid = reservation.json()["reservation_id"]
    key = str(uuid.uuid4())

    results = concurrent_requests(
        "/checkout",
        {"reservation_id": rid},
        key,
    )

    assert results[0][0] == 202, results
    assert all(r == results[0] for r in results)

    oid = results[0][1]["order_id"]

    deadline = time.monotonic() + 60
    status = None

    while time.monotonic() < deadline:
        response = httpx.get(
            BASE + "/orders/" + oid,
            timeout=5,
        )

        assert response.status_code == 200
        status = response.json()["status"]

        if status in (
            "CONFIRMED",
            "PAYMENT_DECLINED",
            "REFUNDED",
        ):
            break

        time.sleep(0.25)

    assert status in (
        "CONFIRMED",
        "PAYMENT_DECLINED",
        "REFUNDED",
    ), status

    with psycopg.connect(DB) as conn:
        assert conn.execute(
            "SELECT count(*) FROM orders WHERE reservation_id=%s",
            (rid,),
        ).fetchone()[0] == 1

        row = conn.execute(
            """
            SELECT initial, available, reserved, sold, safety
            FROM inventory WHERE sku=%s
            """,
            (sku,),
        ).fetchone()

        assert row[0] == row[1] + row[2] + row[3]
        assert row[1] >= row[4]
        assert row[2] == 0

        if status == "CONFIRMED":
            assert row[3] == 1
        else:
            assert row[3] == 0

    print("PASS: 20 duplicate checkout requests, one order")
