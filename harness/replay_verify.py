import os
import json
import random
import time
from pathlib import Path

import httpx
import psycopg

db = os.environ["DATABASE_URL"]
bases = [
    os.getenv("TEST_URL", "http://api1:8000"),
    os.getenv("TEST_URL_2", "http://api2:8000")
]

rng = random.Random(42)
errors = []
matched = 0
start = time.monotonic()

def order_snapshot():
    with psycopg.connect(db) as conn:
        return set(conn.execute(
            "SELECT id, reservation_id FROM orders"
        ).fetchall())

with psycopg.connect(db) as conn:
    rows = conn.execute("""
        SELECT i.key, i.status, i.response, o.reservation_id
        FROM idempotency i
        JOIN orders o
          ON o.id::text = i.response->>'order_id'
        WHERE i.key LIKE '%-c-%'
          AND i.status = 202
        ORDER BY i.key
    """).fetchall()

if len(rows) < 500:
    raise RuntimeError("Insufficient successful checkout keys")

sample = rng.sample(rows, 500)
before = order_snapshot()

with httpx.Client(timeout=30) as client:
    for index, (key, status, expected, rid) in enumerate(sample):
        original_replica = int(key.rsplit("-", 1)[1]) % 2
        target = bases[1 - original_replica]

        try:
            response = client.post(
                target + "/checkout",
                json={"reservation_id": str(rid)},
                headers={"Idempotency-Key": key}
            )

            if response.status_code == status and response.json() == expected:
                matched += 1
            else:
                errors.append({
                    "key": key,
                    "expected_status": status,
                    "actual_status": response.status_code,
                    "expected": expected,
                    "actual": response.json()
                })

        except Exception as exc:
            errors.append({"key": key, "error": repr(exc)})

        if (index + 1) % 100 == 0:
            print(f"Verified {index + 1}/500", flush=True)

after = order_snapshot()

report = {
    "seed": 42,
    "eligible_checkout_keys": len(rows),
    "sampled_keys": len(sample),
    "identical_responses": matched,
    "orders_before": len(before),
    "orders_after": len(after),
    "new_orders": len(after - before),
    "missing_orders": len(before - after),
    "seconds": round(time.monotonic() - start, 3),
    "errors": errors,
    "passed": (
        matched == 500
        and before == after
        and not errors
    )
}

Path("evidence").mkdir(exist_ok=True)
Path("evidence/replay-verification.json").write_text(
    json.dumps(report, indent=2)
)

print(json.dumps(report, indent=2))
raise SystemExit(0 if report["passed"] else 1)
