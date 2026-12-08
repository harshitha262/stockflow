from pathlib import Path
import json
from fastapi.responses import HTMLResponse

def install_dashboard(app, pool):
    @app.get('/dashboard', response_class=HTMLResponse)
    def dashboard():
        return Path(__file__).with_name('dashboard.html').read_text(encoding='utf-8')

    @app.get('/dashboard/data')
    def dashboard_data():
        with pool.connection() as c:
            c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            totals=c.execute('SELECT count(*),coalesce(sum(initial),0),coalesce(sum(available),0),coalesce(sum(reserved),0),coalesce(sum(sold),0),coalesce(sum(safety),0),count(*) FILTER (WHERE available<safety OR initial<>available+reserved+sold) FROM inventory').fetchone()
            states=dict(c.execute('SELECT state,count(*) FROM orders GROUP BY state').fetchall())
            rows=c.execute('SELECT node,sku,available,reserved,sold,safety FROM inventory ORDER BY reserved DESC,sku,node LIMIT 100').fetchall()
            orders=c.execute('SELECT id,state,updated_at,explanation FROM orders ORDER BY updated_at DESC LIMIT 50').fetchall()
        reports=[]
        for p in sorted(Path('evidence').glob('*.json')):
            if p.name.startswith(('hot-','load-')) or p.name in ('verification.json','journal.json','model_check.json'):
                try: reports.append({'file':p.name,'data':json.loads(p.read_text(encoding='utf-8-sig'))})
                except (ValueError,OSError): pass
        return {'inventory':dict(zip(('rows','initial','available','reserved','sold','safety','violations'),totals)), 'states':states,'rows':rows,'orders':orders,'reports':reports}
