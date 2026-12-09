CREATE TABLE inventory (
 node text NOT NULL, sku text NOT NULL, initial integer NOT NULL,
 available integer NOT NULL, reserved integer NOT NULL DEFAULT 0,
 sold integer NOT NULL DEFAULT 0, safety integer NOT NULL DEFAULT 0,
 PRIMARY KEY(node,sku), CHECK(safety >= 0 AND available >= safety AND reserved >= 0 AND sold >= 0),
 CHECK(initial = available + reserved + sold)
);
CREATE INDEX inventory_sku ON inventory(sku,node);
CREATE TABLE reservations(id uuid PRIMARY KEY, status text NOT NULL CHECK(status IN ('RESERVED','EXPIRED')), expires_at timestamptz NOT NULL);
CREATE TABLE holds(reservation_id uuid REFERENCES reservations(id), node text, sku text, qty integer CHECK(qty>0), PRIMARY KEY(reservation_id,node,sku), FOREIGN KEY(node,sku) REFERENCES inventory(node,sku));
CREATE TABLE idempotency(key text PRIMARY KEY, fingerprint text NOT NULL, status integer, response jsonb);
INSERT INTO inventory(node,sku,initial,available,safety) VALUES ('W1','A',10,10,0),('W1','B',1,1,0),('S7','A',3,3,2),('W2','C',10,10,0);

CREATE INDEX IF NOT EXISTS reservations_expiry_idx
ON reservations(expires_at)
WHERE status='RESERVED';
