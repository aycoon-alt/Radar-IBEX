import os, io, tempfile, unittest
from datetime import timedelta
import server

HEADER='Nombre,Símbolo,Mercado,Último,Compra,Venta,Apertura,Anterior,Máximo,Mínimo,% var.,Vol.,Vol. promedio (3m),Fecha/Hora,5 minutos,15 minutos,1 hora\n'
def fixture(price='10,00', clock='10:00:00'):
    return (HEADER+f'Banco prueba,BBVA,BME,"{price}","9,99","10,01","9,90","9,80","10,10","9,80","2,04",2M,10M,{clock},Compra fuerte,Compra fuerte,Compra\n').encode()
class RadarTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        server.DB=self.tmp.name+'/test.db';server.PASSWORD=''
        self.client=server.app.test_client(); self.day=server.now().date().isoformat()
    def tearDown(self): self.tmp.cleanup()
    def upload(self,data,day=None):return self.client.post('/api/import',data={'session':day or self.day,'file':(io.BytesIO(data),'test.csv')},content_type='multipart/form-data')
    def state(self):return self.client.get('/api/state').json
    def test_import_scoring(self):
        self.assertEqual(self.upload(fixture()).status_code,200)
        q=self.state()['quotes'][0]
        self.assertEqual(q['price'],10);self.assertEqual(q['ask'],10.01);self.assertEqual(q['volume'],2e6)
        self.assertGreater(q['score'],50);self.assertLess(q['coverage'],100)
        self.assertEqual(self.upload(fixture('10,10','10:05:00')).status_code,200)
        self.assertEqual(len(self.state()['history']['BBVA']),2)
        self.upload(fixture('9,90','09:50:00'))
        self.assertEqual(self.state()['quotes'][0]['price'],10.1)
    def test_rejects_bad(self):
        self.assertEqual(self.upload(b'Foo,Bar\nx,y').status_code,400)
    def test_paper(self):
        old=(server.now().date()-timedelta(days=1)).isoformat()
        self.upload(fixture(),old)
        self.assertEqual(self.client.post('/api/trade',json={'ticker':'BBVA','action':'buy','qty':10}).status_code,400)
        p=self.client.post('/api/trade',json={'ticker':'BBVA','action':'buy','qty':10,'historical':True})
        self.assertEqual(p.status_code,200);self.assertAlmostEqual(p.json['trade']['net'],-101.1)
        p=self.client.post('/api/trade',json={'ticker':'BBVA','action':'sell','qty':10,'historical':True})
        self.assertEqual(p.status_code,200);self.assertAlmostEqual(p.json['trade']['net'],98.9)
        self.assertEqual(self.client.post('/api/trade',json={'ticker':'BBVA','action':'sell','qty':1,'historical':True}).status_code,400)
    def test_news(self):
        self.upload(fixture())
        r=self.client.post('/api/news',json={'ticker':'BBVA','title':'BBVA eleva previsiones','session':self.day})
        self.assertEqual(r.status_code,200);self.assertEqual(self.state()['quotes'][0]['news'][0]['sentiment'],1)
    def test_prediction_tracking(self):
        csv1=fixture().replace(b'Banco prueba,BBVA',b'Banco prueba,BBVA')
        peer=fixture().splitlines()[1].replace(b'Banco prueba,BBVA',b'Santander,SAN')
        self.assertEqual(self.upload(csv1+peer+b'\n').status_code,200)
        preds=self.state()['predictions']
        self.assertTrue(preds)
        self.assertIsNone(preds[0]['result'])
        self.upload(fixture('10,10','10:20:00'))
        self.assertTrue(any(x['result'] is not None for x in self.state()['predictions']))
    def test_home(self):
        with self.client.get('/') as r:
            self.assertEqual(r.status_code,200);self.assertIn(b'IBEX',r.data)
    def test_auth(self):
        server.PASSWORD='test-password'
        self.assertEqual(self.client.get('/').status_code,401)
        self.assertEqual(self.client.get('/health').status_code,200)
        import base64
        with self.client.get('/',headers={'Authorization':'Basic '+base64.b64encode(b'admin:test-password').decode()}) as r:
            self.assertEqual(r.status_code,200)
if __name__=='__main__':unittest.main()
