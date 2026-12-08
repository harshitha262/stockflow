"""Independent durable mock provider; one outcome per order."""
import sqlite3, random, os
from fastapi import FastAPI, HTTPException
app = FastAPI()
PATH = os.getenv('PAYMENT_DB', '/payments/provider.db')

def connect():
    c = sqlite3.connect(PATH, timeout=10)
    c.execute('CREATE TABLE IF NOT EXISTS payments (id TEXT PRIMARY KEY, outcome TEXT NOT NULL)')
    return c

@app.post('/charge/{order_id}')
def charge(order_id: str):
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        old = c.execute('SELECT outcome FROM payments WHERE id=?', (order_id,)).fetchone()
        if old:
            return {'outcome': old[0]}
        r = random.random()
        outcome = 'DECLINED' if r < .15 else ('NOT_CHARGED' if r < .175 else 'CHARGED')
        c.execute('INSERT INTO payments VALUES (?,?)', (order_id, outcome))
    if .15 <= r < .20:
        raise HTTPException(504, 'UNKNOWN')
    return {'outcome': outcome}

@app.get('/charge/{order_id}')
def lookup(order_id: str):
    with connect() as c:
        row = c.execute('SELECT outcome FROM payments WHERE id=?', (order_id,)).fetchone()
    return {'outcome': row[0] if row else 'MISSING'}
