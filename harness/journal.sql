BEGIN;
CREATE TABLE IF NOT EXISTS inventory_journal (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 node text NOT NULL, sku text NOT NULL,
 before_state jsonb, after_state jsonb,
 transaction_id bigint NOT NULL DEFAULT txid_current(),
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE OR REPLACE FUNCTION record_inventory_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP = 'INSERT' THEN
 INSERT INTO inventory_journal(node,sku,after_state) VALUES (NEW.node,NEW.sku,to_jsonb(NEW));
 ELSIF TG_OP = 'DELETE' THEN
 INSERT INTO inventory_journal(node,sku,before_state) VALUES (OLD.node,OLD.sku,to_jsonb(OLD));
 ELSIF OLD IS DISTINCT FROM NEW THEN
 INSERT INTO inventory_journal(node,sku,before_state,after_state) VALUES (NEW.node,NEW.sku,to_jsonb(OLD),to_jsonb(NEW));
 END IF;
 RETURN NULL;
END; $$;
LOCK TABLE inventory IN SHARE ROW EXCLUSIVE MODE;
INSERT INTO inventory_journal(node,sku,after_state)
SELECT i.node,i.sku,to_jsonb(i) FROM inventory i
WHERE NOT EXISTS (SELECT 1 FROM inventory_journal j WHERE j.node=i.node AND j.sku=i.sku);
DROP TRIGGER IF EXISTS inventory_change ON inventory;
CREATE TRIGGER inventory_change AFTER INSERT OR UPDATE OR DELETE ON inventory FOR EACH ROW EXECUTE FUNCTION record_inventory_change();
COMMIT;
