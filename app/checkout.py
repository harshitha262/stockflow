
"""Durable saga; row lock owns each bounded recovery attempt."""

import os, uuid, hashlib, logging, asyncio
import httpx
from fastapi import Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from psycopg.types.json import Jsonb
from app.allocator import allocate

URL = os.getenv('PAYMENT_URL', 'http://payment:8000')

RECOVERY_WORKERS = 4
RECOVERY_ACTIVE_DELAY = 0.025
RECOVERY_IDLE_DELAY = 0.25
RECOVERY_ERROR_DELAY = 0.25

DDL = """
ALTER TABLE reservations DROP CONSTRAINT IF EXISTS reservations_status_check;
ALTER TABLE reservations ADD CONSTRAINT reservations_status_check CHECK(status IN ('RESERVED','EXPIRED','CHECKOUT','SOLD','RELEASED'));
CREATE TABLE IF NOT EXISTS orders(id uuid PRIMARY KEY, reservation_id uuid UNIQUE NOT NULL REFERENCES reservations(id), state text NOT NULL, explanation jsonb, updated_at timestamptz NOT NULL DEFAULT now());
ALTER TABLE orders ADD COLUMN IF NOT EXISTS test_mode text NOT NULL DEFAULT 'random';

CREATE INDEX IF NOT EXISTS orders_recovery_idx
ON orders(updated_at, id)
WHERE state IN ('PENDING','PAYMENT_UNKNOWN','PAID','REFUND_PENDING');
"""


class Checkout(BaseModel):
    reservation_id: uuid.UUID
    test_mode: str = "random"


def install(app, pool):

    @app.post('/checkout')
    def checkout(
        body: Checkout,
        key: str = Header(
            alias='Idempotency-Key',
            min_length=1,
            max_length=200
        )
    ):
        rid = body.reservation_id

        if body.test_mode != 'random' and (
            os.getenv('ENABLE_TEST_FAULTS') != '1'
            or body.test_mode not in (
                'success',
                'decline',
                'unknown_charged',
                'unknown_not_charged',
                'allocation_failure'
            )
        ):
            raise HTTPException(400, 'INVALID_TEST_MODE')

        fingerprint = hashlib.sha256(
            (
                'checkout:' + str(rid)
                + (
                    ':' + body.test_mode
                    if body.test_mode != 'random'
                    else ''
                )
            ).encode()
        ).hexdigest()

        with pool.connection() as c:

            c.execute(
                'INSERT INTO idempotency(key,fingerprint) '
                'VALUES (%s,%s) ON CONFLICT DO NOTHING',
                (key, fingerprint)
            )

            old, status, response = c.execute(
                'SELECT fingerprint,status,response '
                'FROM idempotency WHERE key=%s FOR UPDATE',
                (key,)
            ).fetchone()

            if old != fingerprint:
                raise HTTPException(
                    409, 'IDEMPOTENCY_KEY_REUSED'
                )

            if status is not None:
                return JSONResponse(
                    response, status_code=status
                )

            row = c.execute(
                'SELECT status,expires_at>now() '
                'FROM reservations WHERE id=%s FOR UPDATE',
                (rid,)
            ).fetchone()

            existing = c.execute(
                'SELECT id FROM orders WHERE reservation_id=%s',
                (rid,)
            ).fetchone()

            if existing:
                status, response = 202, {
                    'order_id': str(existing[0]),
                    'status': 'ACCEPTED'
                }

            elif not row or row != ('RESERVED', True):
                status, response = 409, {
                    'error': 'RESERVATION_UNAVAILABLE'
                }

            else:
                oid = uuid.uuid4()

                c.execute(
                    "UPDATE reservations SET status='CHECKOUT' "
                    "WHERE id=%s",
                    (rid,)
                )

                c.execute(
                    "INSERT INTO orders"
                    "(id,reservation_id,state,test_mode) "
                    "VALUES (%s,%s,'PENDING',%s)",
                    (oid, rid, body.test_mode)
                )

                status, response = 202, {
                    'order_id': str(oid),
                    'status': 'ACCEPTED'
                }

            c.execute(
                'UPDATE idempotency SET status=%s,response=%s '
                'WHERE key=%s',
                (status, Jsonb(response), key)
            )

            return JSONResponse(
                response, status_code=status
            )

    @app.get('/orders/{order_id}')
    def order(order_id: uuid.UUID):

        with pool.connection() as c:
            row = c.execute(
                'SELECT state,explanation FROM orders WHERE id=%s',
                (order_id,)
            ).fetchone()

        if not row:
            raise HTTPException(404, 'ORDER_NOT_FOUND')

        return {
            'order_id': str(order_id),
            'status': row[0],
            'allocation': row[1]
        }


def migrate(pool):
    with pool.connection() as c:
        c.execute('SELECT pg_advisory_xact_lock(712023)')
        c.execute(DDL)


def advance(pool, client=None):
    """Process one durable saga transition."""

    if client is None:
        with httpx.Client(timeout=2) as temporary_client:
            return advance(pool, temporary_client)

    with pool.connection() as c:

        row = c.execute(
            """
            SELECT id,reservation_id,state,test_mode
            FROM orders
            WHERE state IN (
                'PENDING',
                'PAYMENT_UNKNOWN',
                'PAID',
                'REFUND_PENDING'
            )
            AND (
                state NOT IN ('PAYMENT_UNKNOWN','REFUND_PENDING')
                OR updated_at <= now() - interval '1 second'
            )
            ORDER BY updated_at,id
            LIMIT 1
            FOR UPDATE SKIP LOCKED
            """
        ).fetchone()

        if not row:
            return False

        oid, rid, state, mode = row

        def update(new_state):
            c.execute(
                'UPDATE orders SET state=%s,updated_at=now() '
                'WHERE id=%s',
                (new_state, oid)
            )

        # Refund compensation

        if state == 'REFUND_PENDING':

            try:
                r = client.post(f'{URL}/refund/{oid}')
                r.raise_for_status()

                if r.json()['outcome'] != 'REFUNDED':
                    update('REFUND_PENDING')
                    return True

            except (httpx.HTTPError, ValueError, KeyError):
                update('REFUND_PENDING')
                return True

        # Payment and reconciliation

        elif state != 'PAID':

            try:
                r = client.get(f'{URL}/charge/{oid}')
                r.raise_for_status()

                outcome = r.json()['outcome']

                if outcome == 'MISSING':

                    r = client.post(
                        f'{URL}/charge/{oid}',
                        params={
                            'mode': (
                                'success'
                                if mode == 'allocation_failure'
                                else mode
                            )
                        }
                    )

                    r.raise_for_status()
                    outcome = r.json()['outcome']

            except (httpx.HTTPError, ValueError, KeyError):
                update('PAYMENT_UNKNOWN')
                return True

            if outcome == 'CHARGED':
                update('PAID')
                return True

            if outcome not in ('DECLINED', 'NOT_CHARGED'):
                update('PAYMENT_UNKNOWN')
                return True

        # Lock reservation and retrieve its inventory holds

        c.execute(
            'SELECT id FROM reservations WHERE id=%s FOR UPDATE',
            (rid,)
        )

        holds = c.execute(
            'SELECT node,sku,qty FROM holds '
            'WHERE reservation_id=%s ORDER BY sku,node',
            (rid,)
        ).fetchall()

        demand = {}
        own = {}

        for n, s, q in holds:
            demand[s] = demand.get(s, 0) + q
            own[n, s] = q

        # Release stock after payment decline or refund

        if state != 'PAID':

            for n, s, q in holds:
                c.execute(
                    'UPDATE inventory '
                    'SET available=available+%s,'
                    'reserved=reserved-%s '
                    'WHERE node=%s AND sku=%s',
                    (q, q, n, s)
                )

            c.execute(
                "UPDATE reservations SET status='RELEASED' "
                "WHERE id=%s",
                (rid,)
            )

            update(
                'REFUNDED'
                if state == 'REFUND_PENDING'
                else 'PAYMENT_DECLINED'
            )

            return True

        # Allocation with deterministic inventory lock ordering

        capacities = {}
        distances = {}

        for s in sorted(demand):

            rows = c.execute(
                'SELECT node,available-safety FROM inventory '
                'WHERE sku=%s ORDER BY node FOR UPDATE',
                (s,)
            ).fetchall()

            for n, free in rows:
                capacities.setdefault(n, {})[s] = (
                    free + own.get((n, s), 0)
                )

                distances[n] = {
                    'W1': 10,
                    'S7': 5,
                    'W2': 40
                }.get(n, 50)

        if mode == 'allocation_failure':
            update('REFUND_PENDING')
            return True

        result = allocate(
            demand,
            capacities,
            distances
        )

        if result['status'] == 'INFEASIBLE':

            logging.error(
                'Own holds unexpectedly infeasible for %s',
                oid
            )

            update('REFUND_PENDING')
            return True

        # Release original reservation holds

        for n, s, q in holds:

            c.execute(
                'UPDATE inventory '
                'SET available=available+%s,'
                'reserved=reserved-%s '
                'WHERE node=%s AND sku=%s',
                (q, q, n, s)
            )

        c.execute(
            'DELETE FROM holds WHERE reservation_id=%s',
            (rid,)
        )

        # Atomically commit the selected allocation

        for n, s, q in result['plan']:

            c.execute(
                'UPDATE inventory '
                'SET available=available-%s,sold=sold+%s '
                'WHERE node=%s AND sku=%s',
                (q, q, n, s)
            )

            c.execute(
                'INSERT INTO holds VALUES (%s,%s,%s,%s)',
                (rid, n, s, q)
            )

        c.execute(
            "UPDATE reservations SET status='SOLD' WHERE id=%s",
            (rid,)
        )

        c.execute(
            "UPDATE orders SET state='CONFIRMED',"
            "explanation=%s,updated_at=now() WHERE id=%s",
            (Jsonb(result), oid)
        )

        return True


async def recovery_worker(pool, worker_id):
    """Independent worker with reusable payment connections."""

    with httpx.Client(timeout=2) as client:

        while True:

            try:
                operation = asyncio.create_task(
                    asyncio.to_thread(advance, pool, client)
                )

                try:
                    processed = await asyncio.shield(operation)
                except asyncio.CancelledError:
                    await asyncio.gather(
                        operation, return_exceptions=True
                    )
                    raise

                if processed:
                    await asyncio.sleep(RECOVERY_ACTIVE_DELAY)
                else:
                    await asyncio.sleep(RECOVERY_IDLE_DELAY)

            except asyncio.CancelledError:
                raise

            except Exception:

                logging.exception(
                    'Recovery worker %s failed; retrying',
                    worker_id
                )

                await asyncio.sleep(RECOVERY_ERROR_DELAY)


async def recovery_loop(pool):
    """Run parallel recovery workers on each replica."""

    logging.info(
        'Starting %s parallel recovery workers',
        RECOVERY_WORKERS
    )

    workers = [
        asyncio.create_task(
            recovery_worker(pool, worker_id)
        )
        for worker_id in range(RECOVERY_WORKERS)
    ]

    try:
        await asyncio.gather(*workers)

    finally:

        for worker in workers:
            worker.cancel()

        await asyncio.gather(
            *workers,
            return_exceptions=True
        )
