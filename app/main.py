import os, hashlib, json, uuid, asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from psycopg_pool import ConnectionPool
from psycopg.types.json import Jsonb

pool = ConnectionPool(os.environ['DATABASE_URL'], min_size=1, max_size=int(os.getenv('DB_POOL_SIZE', '12')), open=False)

class Line(BaseModel):
    sku: str = Field(min_length=1,max_length=100)
    quantity: int = Field(gt=0,le=100000)

class Cart(BaseModel):
    lines: list[Line] = Field(min_length=1,max_length=50)

def expire():
    with pool.connection() as c:
        rows = c.execute("SELECT id FROM reservations WHERE status='RESERVED' AND expires_at<=now() ORDER BY expires_at LIMIT 1 FOR UPDATE SKIP LOCKED").fetchall()
        for (rid,) in rows:
            for node,sku,qty in c.execute('SELECT node,sku,qty FROM holds WHERE reservation_id=%s ORDER BY sku,node',(rid,)).fetchall():
                c.execute('UPDATE inventory SET available=available+%s,reserved=reserved-%s WHERE node=%s AND sku=%s',(qty,qty,node,sku))
            c.execute("UPDATE reservations SET status='EXPIRED' WHERE id=%s",(rid,))

async def expiry_loop():
    while True:
        try:
            await asyncio.to_thread(expire)
        except Exception:
            import logging
            logging.exception('Expiry worker failed; will retry')
        await asyncio.sleep(.25)

@asynccontextmanager
async def lifespan(app):
    pool.open(wait=True)
    from app.checkout import migrate, recovery_loop
    await asyncio.to_thread(migrate, pool)
    recovery = asyncio.create_task(recovery_loop(pool))
    task=asyncio.create_task(expiry_loop())
    try:
        yield
    finally:
        task.cancel()
        recovery.cancel()
        await asyncio.gather(recovery, return_exceptions=True)
        try:
            await task
        except asyncio.CancelledError:
            pass
        pool.close()

app=FastAPI(title='StockFlow',lifespan=lifespan)

@app.get('/health')
def health():
    with pool.connection() as c:
        c.execute('SELECT 1')
    return {'status':'ok'}

@app.post('/reservations')
def reserve(cart: Cart, key: str=Header(alias='Idempotency-Key',min_length=1,max_length=200)):
    demand={}
    for line in cart.lines:
        demand[line.sku]=demand.get(line.sku,0)+line.quantity
    fingerprint=hashlib.sha256(json.dumps(demand,sort_keys=True).encode()).hexdigest()
    with pool.connection() as c:
        c.execute('INSERT INTO idempotency(key,fingerprint) VALUES (%s,%s) ON CONFLICT DO NOTHING',(key,fingerprint))
        old,status,body=c.execute('SELECT fingerprint,status,response FROM idempotency WHERE key=%s FOR UPDATE',(key,)).fetchone()
        if old!=fingerprint:
            raise HTTPException(409,'IDEMPOTENCY_KEY_REUSED')
        if status is not None:
            return JSONResponse(body,status_code=status)
        # Atomic single-partition reservation fast path.
        if len(demand) == 1 and os.getenv('HOT_SKU_FAST', '0') == '1':
            sku, qty = next(iter(demand.items()))
            rid = uuid.uuid4()
            row = c.execute(
                '''
                WITH candidate AS (
                    SELECT node FROM inventory
                    WHERE sku=%s AND available-safety >= %s
                    ORDER BY node
                    LIMIT 1 FOR UPDATE SKIP LOCKED
                ), moved AS (
                    UPDATE inventory i
                    SET available=i.available-%s,
                        reserved=i.reserved+%s
                    FROM candidate n
                    WHERE i.node=n.node AND i.sku=%s
                    RETURNING i.node,i.sku
                ), reservation AS (
                    INSERT INTO reservations(id,status,expires_at)
                    SELECT %s,'RESERVED',now()+interval '5 minutes'
                    FROM moved
                    RETURNING id,expires_at
                ), hold AS (
                    INSERT INTO holds(reservation_id,node,sku,qty)
                    SELECT r.id,m.node,m.sku,%s
                    FROM reservation r CROSS JOIN moved m
                    RETURNING reservation_id
                )
                SELECT r.expires_at
                FROM reservation r JOIN hold h
                ON h.reservation_id=r.id
                ''',
                (sku,qty,qty,qty,sku,rid,qty)
            ).fetchone()
            if row:
                body = {
                    'reservation_id': str(rid),
                    'status': 'RESERVED',
                    'expires_at': row[0].isoformat()
                }
                c.execute(
                    'UPDATE idempotency SET status=201,response=%s WHERE key=%s',
                    (Jsonb(body),key)
                )
                return JSONResponse(body,status_code=201)

        plan=[]
        for sku,qty in sorted(demand.items()):
            rows=c.execute('SELECT node,available-safety FROM inventory WHERE sku=%s ORDER BY node FOR UPDATE',(sku,)).fetchall()
            for node,free in rows:
                take=min(qty,free)
                if take:
                    plan.append((node,sku,take))
                    qty-=take
                if not qty: break
            if qty:
                status,body=409,{'error':'OUT_OF_STOCK','sku':sku}
                break
        else:
            rid=uuid.uuid4()
            expiry=c.execute("INSERT INTO reservations VALUES (%s,'RESERVED',now()+interval '5 minutes') RETURNING expires_at",(rid,)).fetchone()[0]
            for node,sku,qty in plan:
                c.execute('UPDATE inventory SET available=available-%s,reserved=reserved+%s WHERE node=%s AND sku=%s',(qty,qty,node,sku))
                c.execute('INSERT INTO holds VALUES (%s,%s,%s,%s)',(rid,node,sku,qty))
            status,body=201,{'reservation_id':str(rid),'status':'RESERVED','expires_at':expiry.isoformat()}
        c.execute('UPDATE idempotency SET status=%s,response=%s WHERE key=%s',(status,Jsonb(body),key))
        return JSONResponse(body,status_code=status)

from app.checkout import install
install(app, pool)


from app.dashboard import install_dashboard
install_dashboard(app, pool)
