"""Durable saga; row lock owns each bounded recovery attempt."""
import os, uuid, hashlib, logging, asyncio
import httpx
from fastapi import Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from psycopg.types.json import Jsonb
from app.allocator import allocate

URL = os.getenv('PAYMENT_URL', 'http://payment:8000')
DDL = """
ALTER TABLE reservations DROP CONSTRAINT IF EXISTS reservations_status_check;
ALTER TABLE reservations ADD CONSTRAINT reservations_status_check CHECK(status IN ('RESERVED','EXPIRED','CHECKOUT','SOLD','RELEASED'));
CREATE TABLE IF NOT EXISTS orders(id uuid PRIMARY KEY, reservation_id uuid UNIQUE NOT NULL REFERENCES reservations(id), state text NOT NULL, explanation jsonb, updated_at timestamptz NOT NULL DEFAULT now());
"""
class Checkout(BaseModel):
    reservation_id: uuid.UUID

def install(app, pool):
    @app.post('/checkout')
    def checkout(body: Checkout, key: str = Header(alias='Idempotency-Key', min_length=1,max_length=200)):
        rid = body.reservation_id
        fingerprint = hashlib.sha256(('checkout:'+str(rid)).encode()).hexdigest()
        with pool.connection() as c:
            c.execute('INSERT INTO idempotency(key,fingerprint) VALUES (%s,%s) ON CONFLICT DO NOTHING',(key,fingerprint))
            old,status,response = c.execute('SELECT fingerprint,status,response FROM idempotency WHERE key=%s FOR UPDATE',(key,)).fetchone()
            if old != fingerprint:
                raise HTTPException(409,'IDEMPOTENCY_KEY_REUSED')
            if status is not None:
                return JSONResponse(response,status_code=status)
            row = c.execute('SELECT status,expires_at>now() FROM reservations WHERE id=%s FOR UPDATE',(rid,)).fetchone()
            existing = c.execute('SELECT id FROM orders WHERE reservation_id=%s',(rid,)).fetchone()
            if existing:
                status,response = 202,{'order_id':str(existing[0]),'status':'ACCEPTED'}
            elif not row or row != ('RESERVED',True):
                status,response = 409,{'error':'RESERVATION_UNAVAILABLE'}
            else:
                oid = uuid.uuid4()
                c.execute("UPDATE reservations SET status='CHECKOUT' WHERE id=%s",(rid,))
                c.execute("INSERT INTO orders(id,reservation_id,state) VALUES (%s,%s,'PENDING')",(oid,rid))
                status,response = 202,{'order_id':str(oid),'status':'ACCEPTED'}
            c.execute('UPDATE idempotency SET status=%s,response=%s WHERE key=%s',(status,Jsonb(response),key))
            return JSONResponse(response,status_code=status)

    @app.get('/orders/{order_id}')
    def order(order_id: uuid.UUID):
        with pool.connection() as c:
            row=c.execute('SELECT state,explanation FROM orders WHERE id=%s',(order_id,)).fetchone()
        if not row: raise HTTPException(404,'ORDER_NOT_FOUND')
        return {'order_id':str(order_id),'status':row[0],'allocation':row[1]}

def migrate(pool):
    with pool.connection() as c:
        c.execute('SELECT pg_advisory_xact_lock(712023)')
        c.execute(DDL)

def advance(pool):
    with pool.connection() as c:
        row=c.execute("SELECT id,reservation_id,state FROM orders WHERE state IN ('PENDING','PAYMENT_UNKNOWN','PAID') ORDER BY updated_at,id LIMIT 1 FOR UPDATE SKIP LOCKED").fetchone()
        if not row: return
        oid,rid,state=row
        def update(state):
            c.execute('UPDATE orders SET state=%s,updated_at=now() WHERE id=%s',(state,oid))
        if state != 'PAID':
            try:
                with httpx.Client(timeout=2) as client:
                    r=client.get(f'{URL}/charge/{oid}')
                    r.raise_for_status()
                    outcome=r.json()['outcome']
                    if outcome=='MISSING':
                        r=client.post(f'{URL}/charge/{oid}')
                        r.raise_for_status()
                        outcome=r.json()['outcome']
            except (httpx.HTTPError, ValueError, KeyError):
                update('PAYMENT_UNKNOWN'); return
            if outcome=='CHARGED':
                update('PAID'); return
            if outcome not in ('DECLINED','NOT_CHARGED'):
                update('PAYMENT_UNKNOWN'); return
        c.execute('SELECT id FROM reservations WHERE id=%s FOR UPDATE',(rid,))
        holds=c.execute('SELECT node,sku,qty FROM holds WHERE reservation_id=%s ORDER BY sku,node',(rid,)).fetchall()
        demand={}; own={}
        for n,s,q in holds:
            demand[s]=demand.get(s,0)+q; own[n,s]=q
        if state != 'PAID':
            for n,s,q in holds:
                c.execute('UPDATE inventory SET available=available+%s,reserved=reserved-%s WHERE node=%s AND sku=%s',(q,q,n,s))
            c.execute("UPDATE reservations SET status='RELEASED' WHERE id=%s",(rid,))
            update('PAYMENT_DECLINED'); return
        capacities={}; distances={}
        for s in sorted(demand):
            for n,free in c.execute('SELECT node,available-safety FROM inventory WHERE sku=%s ORDER BY node FOR UPDATE',(s,)).fetchall():
                capacities.setdefault(n,{})[s]=free+own.get((n,s),0)
                distances[n]={'W1':10,'S7':5,'W2':40}.get(n,50)
        result=allocate(demand,capacities,distances)
        if result['status']=='INFEASIBLE': raise RuntimeError('Own holds must remain feasible')
        for n,s,q in holds:
            c.execute('UPDATE inventory SET available=available+%s,reserved=reserved-%s WHERE node=%s AND sku=%s',(q,q,n,s))
        c.execute('DELETE FROM holds WHERE reservation_id=%s',(rid,))
        for n,s,q in result['plan']:
            c.execute('UPDATE inventory SET available=available-%s,sold=sold+%s WHERE node=%s AND sku=%s',(q,q,n,s))
            c.execute('INSERT INTO holds VALUES (%s,%s,%s,%s)',(rid,n,s,q))
        c.execute("UPDATE reservations SET status='SOLD' WHERE id=%s",(rid,))
        c.execute("UPDATE orders SET state='CONFIRMED',explanation=%s,updated_at=now() WHERE id=%s",(Jsonb(result),oid))

async def recovery_loop(pool):
    while True:
        try: await asyncio.to_thread(advance,pool)
        except Exception: logging.exception('Checkout recovery failed; retrying')
        await asyncio.sleep(.25)
