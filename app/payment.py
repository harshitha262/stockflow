"""Durable mock provider with test-only outcome overrides and refunds."""
import sqlite3, random, os
from contextlib import contextmanager, closing
from fastapi import FastAPI, HTTPException
app = FastAPI()
PATH = os.getenv('PAYMENT_DB', '/payments/provider.db')
MODES = {'success': .5, 'decline': .1, 'unknown_charged': .19, 'unknown_not_charged': .16}

@contextmanager
def connect():
    with closing(sqlite3.connect(PATH, timeout=10)) as c, c:
        c.execute('CREATE TABLE IF NOT EXISTS payments (id TEXT PRIMARY KEY, outcome TEXT NOT NULL)')
        c.execute('CREATE TABLE IF NOT EXISTS refunds (id TEXT PRIMARY KEY REFERENCES payments(id))')
        yield c

@app.post('/charge/{order_id}')
def charge(order_id: str, mode: str = 'random'):
    if mode != 'random' and (os.getenv('ENABLE_TEST_FAULTS') != '1' or mode not in MODES):
        raise HTTPException(400, 'INVALID_TEST_MODE')
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        old = c.execute('SELECT outcome FROM payments WHERE id=?', (order_id,)).fetchone()
        if old:
            return {'outcome': old[0]}
        r = MODES[mode] if mode != 'random' else random.random()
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

@app.post('/refund/{order_id}')
def refund(order_id: str):
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        row = c.execute('SELECT outcome FROM payments WHERE id=?', (order_id,)).fetchone()
        if not row or row[0] != 'CHARGED':
            raise HTTPException(409, 'NOT_CHARGED')
        c.execute('INSERT OR IGNORE INTO refunds VALUES (?)', (order_id,))
    return {'outcome': 'REFUNDED'}
