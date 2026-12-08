import os
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
import psycopg

BASE = os.environ.get("TEST_URL", "http://localhost:8081")
OTHER = os.environ.get("TEST_URL_2", "http://localhost:8082")


def test_last_unit_and_replay():
    sku = "TEST-LAST-" + uuid.uuid4().hex
    keys = [str(uuid.uuid4()), str(uuid.uuid4())]

    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        conn.execute(
            """
            INSERT INTO inventory
            (node, sku, initial, available, reserved, sold, safety)
            VALUES (%s, %s, 1, 1, 0, 0, 0)
            """,
            ("W1", sku),
        )

    payload = {"lines": [{"sku": sku, "quantity": 1}]}

    def request(i):
        return httpx.post(
            [BASE, OTHER][i] + "/reservations",
            json=payload,
            headers={"Idempotency-Key": keys[i]},
            timeout=30,
        )

    with ThreadPoolExecutor(2) as executor:
        results = list(executor.map(request, range(2)))

    assert sorted(r.status_code for r in results) == [201, 409]

    for i, original in enumerate(results):
        replay = httpx.post(
            [OTHER, BASE][i] + "/reservations",
            json=payload,
            headers={"Idempotency-Key": keys[i]},
            timeout=30,
        )
        assert replay.status_code == original.status_code
        assert replay.json() == original.json()

    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        row = conn.execute(
            """
            SELECT initial, available, reserved, sold
            FROM inventory WHERE sku = %s
            """,
            (sku,),
        ).fetchone()

        assert row == (1, 0, 1, 0)
