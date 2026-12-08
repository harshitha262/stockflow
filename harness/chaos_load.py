
"""Concurrent checkout workload with replica failover."""

import asyncio
import os
import random
import time
import uuid
import json

from pathlib import Path

import httpx
import psycopg

from harness.generator import generate
from harness.verify import audit


async def run():

    tag = uuid.uuid4().hex[:12]
    rng = random.Random(42)

    count = int(os.getenv('LOAD_COUNT', '5000'))

    bases = [
        os.getenv('TEST_URL', 'http://api1:8000'),
        os.getenv('TEST_URL_2', 'http://api2:8000')
    ]

    db = os.environ['DATABASE_URL']
    rows = generate()

    with psycopg.connect(db) as c:
        with c.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO inventory
                (node,sku,initial,available,safety)
                VALUES (%s,%s,%s,%s,%s)
                """,
                [
                    (
                        r['node'],
                        tag + '-' + r['sku'],
                        r['initial'],
                        r['initial'],
                        int(i % 10 == 0)
                    )
                    for i, r in enumerate(rows)
                ]
            )

    sem = asyncio.Semaphore(100)

    history = []
    errors = []
    orders = []
    lat = []

    completed = 0
    replay_completed = 0
    failover_count = 0

    unavailable_until = {}
    unavailable_replicas = set()

    timeout = httpx.Timeout(
        60.0,
        connect=1.0
    )

    async with httpx.AsyncClient(
        timeout=timeout,
        limits=httpx.Limits(max_connections=100)
    ) as client:

        async def post(base, path, body, key):

            nonlocal failover_count

            last = None

            for attempt_no in range(6):

                now = time.monotonic()

                candidates = [base] + [
                    b for b in bases if b != base
                ]

                healthy = [
                    b for b in candidates
                    if unavailable_until.get(b, 0) <= now
                ]

                target = (
                    healthy[0]
                    if healthy
                    else min(
                        candidates,
                        key=lambda b: unavailable_until.get(b, 0)
                    )
                )

                if target != base:
                    failover_count += 1

                try:

                    r = await client.post(
                        target + path,
                        json=body,
                        headers={
                            'Idempotency-Key': key
                        }
                    )

                    if r.status_code < 500:

                        unavailable_until.pop(target, None)

                        return r.status_code, r.json()

                    last = RuntimeError(
                        f'HTTP {r.status_code}'
                    )

                    unavailable_until[target] = (
                        time.monotonic() + 10
                    )

                except httpx.TransportError as exc:

                    last = exc

                    unavailable_until[target] = (
                        time.monotonic() + 30
                    )

                    if target not in unavailable_replicas:

                        unavailable_replicas.add(target)

                        print(
                            f'REPLICA UNAVAILABLE: {target}',
                            flush=True
                        )

                        print(
                            'Automatic failover activated',
                            flush=True
                        )

                await asyncio.sleep(
                    0.2 * (attempt_no + 1)
                )

            raise RuntimeError(
                f'Retries exhausted: {last}'
            )

        async def attempt(i, sku):

            nonlocal completed

            async with sem:

                start = time.monotonic()
                base = bases[i % 2]

                try:

                    body = {
                        'lines': [
                            {
                                'sku': sku,
                                'quantity': 1
                            }
                        ]
                    }

                    key = f'{tag}-r-{i}'

                    result = await post(
                        base,
                        '/reservations',
                        body,
                        key
                    )

                    history.append(
                        (
                            base,
                            '/reservations',
                            body,
                            key,
                            result
                        )
                    )

                    if result[0] not in (201, 409):

                        errors.append(
                            ['reserve', i, result]
                        )

                        return

                    reservation_accepted = result[0] == 201

                    rid = (
                        result[1]['reservation_id']
                        if reservation_accepted
                        else str(
                            uuid.uuid5(
                                uuid.NAMESPACE_URL,
                                key
                            )
                        )
                    )

                    body = {
                        'reservation_id': rid
                    }

                    key = f'{tag}-c-{i}'

                    result = await post(
                        base,
                        '/checkout',
                        body,
                        key
                    )

                    history.append(
                        (
                            base,
                            '/checkout',
                            body,
                            key,
                            result
                        )
                    )

                    if result[0] == 202:

                        orders.append(
                            result[1]['order_id']
                        )

                        if not reservation_accepted:
                            errors.append(
                                ['unexpected_checkout', i, result]
                            )

                    elif result[0] != 409:

                        errors.append(
                            ['checkout', i, result]
                        )

                    elif reservation_accepted:

                        errors.append(
                            ['accepted_reservation_rejected', i, result]
                        )

                except Exception as exc:

                    errors.append(
                        [i, repr(exc)]
                    )

                finally:

                    lat.append(
                        time.monotonic() - start
                    )

                    completed += 1

                    if completed % 500 == 0 or completed == count:

                        print(
                            f'WORKLOAD: {completed}/{count} '
                            f'completed | '
                            f'accepted={len(orders)} | '
                            f'errors={len(errors)}',
                            flush=True
                        )

        start = time.monotonic()

        print(
            f'CHAOS workload started: {tag}',
            flush=True
        )

        await asyncio.gather(
            *(
                attempt(
                    i,
                    tag + f'-FLASH-{rng.randrange(50):02d}'
                )
                for i in range(count)
            )
        )

        elapsed = time.monotonic() - start

        print(
            f'WORKLOAD COMPLETE: {elapsed:.2f}s',
            flush=True
        )

        # Verify idempotency across available replicas.

        sample = rng.sample(
            history,
            min(500, len(history))
        )

        replay_start = time.monotonic()

        print(
            f'Starting {len(sample)} idempotency replays',
            flush=True
        )

        for base, path, body, key, expected in sample:

            try:

                preferred = bases[
                    1 - bases.index(base)
                ]

                actual = await post(
                    preferred,
                    path,
                    body,
                    key
                )

                if actual != expected:

                    errors.append(
                        [
                            'replay',
                            key,
                            expected,
                            actual
                        ]
                    )

            except Exception as exc:

                errors.append(
                    ['replay', key, repr(exc)]
                )

            finally:

                replay_completed += 1

                if (
                    replay_completed % 50 == 0
                    or replay_completed == len(sample)
                ):

                    print(
                        f'REPLAY: {replay_completed}/'
                        f'{len(sample)} | '
                        f'errors={len(errors)}',
                        flush=True
                    )

        replay_elapsed = (
            time.monotonic() - replay_start
        )

        print(
            'Checking remaining inventory reservations',
            flush=True
        )

        recovery_start = time.monotonic()
        deadline = recovery_start + 360

        while True:

            with psycopg.connect(db) as c:

                pending = c.execute(
                    """
                    SELECT coalesce(sum(reserved),0)
                    FROM inventory
                    WHERE sku LIKE %s
                    """,
                    (tag + '-%',)
                ).fetchone()[0]

            print(
                f'RECOVERY: reserved_remaining={pending}',
                flush=True
            )

            if not pending or time.monotonic() >= deadline:
                break

            await asyncio.sleep(2)

        recovery_elapsed = (
            time.monotonic() - recovery_start
        )

    # Independent invariant verification.

    with psycopg.connect(db) as c:

        c.execute(
            'SET TRANSACTION ISOLATION LEVEL '
            'REPEATABLE READ READ ONLY'
        )

        inv = c.execute(
            """
            SELECT node,sku,initial,available,
                   reserved,sold,safety
            FROM inventory
            """
        ).fetchall()

        holds = c.execute(
            """
            SELECT h.reservation_id,h.node,h.sku,
                   h.qty,r.status
            FROM holds h
            JOIN reservations r
            ON r.id=h.reservation_id
            """
        ).fetchall()

        states = c.execute(
            """
            SELECT o.id,o.reservation_id,o.state,r.status
            FROM orders o
            JOIN reservations r
            ON r.id=o.reservation_id
            """
        ).fetchall()

    errors.extend(
        audit(inv, holds, states)
    )

    lat.sort()

    checkout_responses = sum(
        x[1] == '/checkout'
        for x in history
    )

    if len(orders) != len(set(orders)):

        errors.append(
            ['duplicate_order_ids']
        )

    latency_ms = {
        str(p): round(
            1000 * lat[
                min(
                    len(lat) - 1,
                    int(p * len(lat))
                )
            ],
            2
        )
        for p in (0.5, 0.95, 0.99)
    } if lat else {}

    report = {

        'run': tag,

        'attempts': count,

        'checkout_responses': checkout_responses,

        'accepted': len(orders),

        'unique_order_ids': len(set(orders)),

        'replays': replay_completed,

        'seconds': elapsed,

        'replay_seconds': replay_elapsed,

        'recovery_wait_seconds': recovery_elapsed,

        'attempts_per_second': (
            count / elapsed
        ),

        'latency_ms': latency_ms,

        'failover_requests': failover_count,

        'unavailable_replicas': sorted(
            unavailable_replicas
        ),

        'reserved_remaining': pending,

        'errors': errors,

        'passed': (
            not errors
            and not pending
            and replay_completed == 500
            and checkout_responses == count
        )
    }

    Path('evidence').mkdir(
        exist_ok=True
    )

    Path(
        'evidence/load-' + tag + '.json'
    ).write_text(
        json.dumps(report, indent=2)
    )

    print(
        json.dumps(report, indent=2),
        flush=True
    )

    return not report['passed']


if __name__ == '__main__':

    raise SystemExit(
        asyncio.run(run())
    )
