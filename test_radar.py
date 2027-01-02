import os,tempfile,io,json,zipfile,unittest,sqlite3
from pathlib import Path
from unittest.mock import patch
from datetime import datetime,timedelta
import server,archivo
TOKEN='local-only-test-'+'X'*20
class Radar(unittest.TestCase):
 def setUp(self):
    work=tempfile.TemporaryDirectory()
    self.addCleanup(work.cleanup)
    self.path=Path(work.name)
    self.start=datetime.fromisoformat('2027-01-04T09:00:00+01:00')
    self.when=self.start
    for p in (patch.object(server,'DB',str(self.path/'test.db')),patch.object(server,'PASSWORD',''),patch.object(server,'now',lambda:self.when),patch.dict(os.environ,{'RADAR_INGEST_TOKEN':TOKEN,'RENDER':'','RADAR_BACKUP_DIR':''})):
        p.start();self.addCleanup(p.stop)
    self.web=server.app.test_client()
 def send(self,m=1,p=10,t='GRF',volume=1e5):
    self.when=self.start+timedelta(minutes=m)
    q=dict(ticker=t,price=p,currency='EUR',volume=volume,timestamp=self.when.isoformat(),change=1.5)
    r=self.web.post('/api/quotes',json={'source':'investing-browser','quotes':[q]},headers={'Authorization':'Bearer '+TOKEN})
    self.assertEqual(r.status_code,200,r.data)
 def test_3001(self):
    with server.db() as c:
        for i in range(3001):
            ts=(self.when+timedelta(seconds=i)).isoformat()
            archivo.save(c,{'BBVA':dict(price=10,volume=100,timestamp=ts,source='investing-browser',universe='ibex',imported=ts)})
    batch=self.web.get('/api/archivo/cambios').json
    self.assertTrue(batch['more'])
    self.assertEqual(len(batch['rows']),750)
    with server.db() as c:self.assertEqual(c.execute('select count(*) from ticks').fetchone()[0],3001)
 def test_duplicate(self):
    self.send(5);self.send(5);self.send(1);self.send(31,11)
    self.assertEqual(len(self.web.get('/api/archivo/cambios').json['rows']),3)
    self.assertEqual(self.web.get('/api/series').json['data']['2027-01-04']['GRF'][:2],[10,11])
 def test_security(self):
    self.assertEqual(self.web.post('/api/quotes',json={}).status_code,401)
    with patch.object(server,'PASSWORD','test'):
        for p in ('/','/api/series','/api/radar','/api/exportar','/api/archivo/cambios','/static/base.js'):
            self.assertEqual(self.web.get(p).status_code,401)
 def test_signal(self):
    r=self.web.post('/api/aviso',json=dict(t='GRF',level=10.51,factor=1.5))
    self.assertEqual(r.status_code,200)
    for i in range(17):self.send(i,10.52 if i>14 else 10,'GRF',1000000*(i+1))
    live=self.web.get('/api/radar').json
    self.assertEqual(len(live['events']),1)
    self.assertEqual(live['market']['GRF']['score'],100)
    self.send(30,11)
    self.assertAlmostEqual(self.web.get('/api/series').json['signals'][0]['values'][0],100*(11/10.52-1))
    self.when+=timedelta(minutes=3)
    self.assertFalse(self.web.get('/api/radar').json['market']['GRF']['fresh'])
 def test_no_volume(self):
    self.send(1,9);self.send(2,15)
    self.assertFalse(self.web.get('/api/radar').json['events'])
 def test_history(self):
    self.send()
    with self.web.get('/api/copia') as r:(self.path/'copy').write_bytes(r.data)
    with sqlite3.connect(self.path/'copy') as c:self.assertEqual(c.execute('select count(*) from ticks').fetchone()[0],1)
    with self.web.get('/api/exportar') as res,zipfile.ZipFile(io.BytesIO(res.data)) as z:
        self.assertIsNone(z.testzip())
        self.assertEqual(json.loads(z.read('capturas.jsonl'))['volume'],1e5)
    self.assertEqual(len(self.web.get('/api/archivo/fechas').json),131)
 def test_bad_rule(self):
    for p in [0,'x',-3,1e9]:
        self.assertEqual(self.web.post('/api/aviso',json=dict(t='IDR',level=p,factor=2)).status_code,400)
