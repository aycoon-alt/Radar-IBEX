"""IBEX Radar – research and paper trading with authenticated JSON quote feed."""
import os, json, sqlite3, math, hmac, threading
import archivo
from datetime import datetime, date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib.parse import urlparse
from flask import send_file, Flask, request, jsonify, Response, send_from_directory

ROOT = Path(__file__).resolve().parent
TZ = ZoneInfo("Europe/Madrid")
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 * 1024
DB = os.getenv("RADAR_DB", str(ROOT / "radar.sqlite3"))
LOCK = threading.RLock()
GROUPS = {
    "Banca": "SAN BBVA CABK SAB BKT UNI",
    "Eléctricas y renovables": "IBE ELE NTGY SLR",
    "Redes y gas": "RED ENG",
    "Petróleo": "REP",
    "Infraestructuras": "FER ACS ANA SCYR TRE",
    "Viajes": "AMS AENA IAG",
    "Telecomunicaciones": "TEF CLNX",
    "Industria": "MTS ACX FDR",
    "Inmobiliario": "MRL COL",
    "Salud": "GRF ROVI",
    "Consumo": "ITX PUIG LOG",
    "Seguros": "MAP", "Tecnología y defensa": "IDR"
}
SECTORS = {t:s for s, ts in GROUPS.items() for t in ts.split()}
DOW_GROUPS = {"Tecnología":"MSFT CSCO AAPL NVDA IBM CRM", "Financiero":"GS JPM TRV AXP V", "Salud":"MRK AMGN JNJ UNH", "Industria":"BA CAT MMM HON", "Consumo":"DIS MCD AMZN HD NKE", "Consumo básico":"KO WMT PG", "Energía":"CVX", "Materiales":"SHW", "Comunicación":"GOOGL"}
DOW_SECTORS = {t:s for s,ts in DOW_GROUPS.items() for t in ts.split()}
ALL_SECTORS = {**SECTORS,**DOW_SECTORS}
def universe(t): return "dow" if t in DOW_SECTORS else "ibex"
PASSWORD = os.getenv("APP_PASSWORD", "")
def now(): return datetime.now(TZ)
def db():
    c = sqlite3.connect(DB, timeout=10)
    c.execute("CREATE TABLE IF NOT EXISTS state (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
    c.execute("PRAGMA journal_mode=WAL")
    archivo.schema(c)
    return c
def get(c,k,default):
    r=c.execute("SELECT v FROM state WHERE k=?", (k,)).fetchone()
    return json.loads(r[0]) if r else default
def put(c,k,v):
    c.execute("INSERT OR REPLACE INTO state VALUES (?,?)",(k,json.dumps(v,ensure_ascii=False,allow_nan=False)))
def fail(msg,status=400): return jsonify(error=msg),status

@app.before_request
def auth():
    if request.path=="/health": return
    if request.path=="/api/quotes" and request.method=="POST":
        secret=os.getenv("RADAR_INGEST_TOKEN","")
        supplied=request.headers.get("Authorization","")
        if len(secret)<24: return fail("Canal automático sin configurar",503)
        if not hmac.compare_digest(supplied.encode(),("Bearer "+secret).encode()): return fail("Token de recepción incorrecto",401)
        return
    if request.method=='POST' and request.headers.get('Origin') and urlparse(request.headers['Origin']).netloc!=request.host:
        return fail('Origen no permitido',403)
    if not PASSWORD:
        if os.getenv("RENDER"): return Response("Configura APP_PASSWORD para acceder.",503)
        return
    a=request.authorization
    if not a or not hmac.compare_digest((a.username or "").encode(),os.getenv("APP_USER","admin").encode()) or not hmac.compare_digest((a.password or "").encode(),PASSWORD.encode()):
        return Response("Acceso privado",401,{"WWW-Authenticate":'Basic realm="IBEX Radar"'})
def parse_quotes(payload,reference=None):
    if not isinstance(payload,dict) or not isinstance(payload.get("quotes"),list):
        raise ValueError("Se requiere una lista de cotizaciones JSON.")
    source=str(payload.get("source",""))
    if source not in ("investing-browser","authorized-feed"):
        raise ValueError("Fuente no reconocida.")
    rows=payload["quotes"]
    if not 1<=len(rows)<=100: raise ValueError("Lote inválido.")
    out={}
    for row in rows:
        if not isinstance(row,dict): raise ValueError("Cotización inválida.")
        t=str(row.get("ticker","")).upper()
        if t not in ALL_SECTORS: raise ValueError("Símbolo fuera del universo: "+t[:20])
        if t in out: raise ValueError("Símbolo repetido: "+t)
        currency="USD" if t in DOW_SECTORS else "EUR"
        if row.get("currency")!=currency: raise ValueError("Moneda incorrecta: "+t)
        try:
            dt=datetime.fromisoformat(str(row["timestamp"]))
            if dt.tzinfo is None: raise ValueError()
            dt=dt.astimezone(TZ)
            age=((reference or now())-dt).total_seconds()
            if age < -15 or age>86400*7: raise ValueError()
        except (ValueError,TypeError,KeyError,OverflowError):
            raise ValueError("Hora de mercado inválida: "+t)
        def n(k,positive=False):
            v=row.get(k)
            if v is None or v=="":return None
            if isinstance(v,bool):raise ValueError("Dato numérico inválido: "+k)
            try:v=float(v)
            except (TypeError,ValueError,OverflowError):raise ValueError("Dato numérico inválido: "+k)
            if not math.isfinite(v) or (positive and v<=0): raise ValueError("Dato numérico inválido: "+k)
            return v
        p=n("price",True)
        if p is None:raise ValueError("Falta último precio: "+t)
        market=str(row.get("market","No verificado"))[:50]
        tech=row.get("technical",{})
        if not isinstance(tech,dict):raise ValueError("Indicadores no válidos.")
        q={"ticker":t,"name":str(row.get("name",t))[:100],"market":market,"sector":ALL_SECTORS[t],"price":p,
           "currency":currency,"universe":universe(t),"source":source,"bid":n("bid",True),"ask":n("ask",True),"open":n("open",True),"prev":n("prev",True),
           "high":n("high",True),"low":n("low",True),"change":n("change"),"volume":n("volume"),"avgvol":n("avgvol"),"cap":n("cap"),
           "technical":{k:str(tech.get(k,""))[:30] for k in ("5m","15m","30m","1h","5h","day")},
           "session":dt.date().isoformat(),"time":dt.strftime("%H:%M:%S"),"timestamp":dt.isoformat(),"imported":now().isoformat()}
        if q["volume"] is not None and q["volume"]<0:raise ValueError("Volumen inválido.")
        if q["bid"] and q["ask"] and q["bid"]>q["ask"]:raise ValueError("Horquilla inválida.")
        if q["high"] and q["low"] and q["high"]<q["low"]:raise ValueError("Rango inválido.")
        if q["change"] is None and q["prev"]:q["change"]=(p/q["prev"]-1)*100
        out[t]=q
    return out,source

@app.get('/api/archivo/cambios')
def changes():
    """El cursor incluye la identidad del archivo. Un disco nuevo reinicia la lectura."""
    try:after=int(request.args.get('desde','0'))
    except ValueError:return fail('Cursor inválido')
    if not 0<=after<2**63:return fail('Cursor inválido')
    with db() as c:
        uid=get(c,'archive_uid',None)
        if not uid:
            import uuid
            c.execute('INSERT OR IGNORE INTO state VALUES (?,?)',('archive_uid',json.dumps(uuid.uuid4().hex)))
            c.commit()
            uid=get(c,'archive_uid',None)
        if request.args.get('base')!=uid:after=0
        high=c.execute('SELECT coalesce(max(id),0) FROM ticks').fetchone()[0]
        if after>high:after=0
        rows=c.execute('SELECT id,payload,received FROM ticks WHERE id>? AND id<=? ORDER BY id LIMIT 750',(after,high)).fetchall()
        end=rows[-1][0] if rows else after
    return jsonify(base=uid,desde=end,more=end<high,rows=rows),200,{'Cache-Control':'private, no-store'}

@app.get('/api/archivo/bme/<day>')
def daily_bme(day):
    import zipfile
    if day not in archivo.BASE:return fail('Fecha no disponible',404)
    with zipfile.ZipFile(ROOT/'bme.zip') as z:data=z.read(day+'.csv')
    return Response(data,mimetype='text/csv',headers={'Content-Disposition':f'attachment; filename="BME_{day}.csv"'})

@app.get('/api/archivo/fechas')
def bme_dates():
    return jsonify(sorted(archivo.BASE,reverse=True))

@app.get('/api/exportar')
def exportar():
    with db() as c:return archivo.export(c,request.args.get('full')=='1')

@app.get('/api/copia')
def backup():
    import tempfile
    from flask import send_file
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/'snapshot.db'
        dest=sqlite3.connect(path)
        try:
            with db() as c:c.backup(dest)
        finally:dest.close()
        f=open(path,'rb') if os.name!='nt' else None
        if not f:
            import shutil
            f=tempfile.TemporaryFile()
            with open(path,'rb') as src:shutil.copyfileobj(src,f)
            f.seek(0)
        return send_file(f,mimetype='application/octet-stream',as_attachment=True,download_name='radar-'+now().date().isoformat()+'.sqlite3')

backup_lock=threading.Lock()
def daily_backup(folder,day):
    if (Path(folder)/f'ibex-{day}.sqlite3').exists() or not backup_lock.acquire(False):return
    def work():
        try:archivo.snapshot(DB,folder,day)
        except Exception:app.logger.exception('Error de copia diaria')
        finally:backup_lock.release()
    threading.Thread(target=work,daemon=True).start()

VOLUME=json.loads((ROOT/'volumen.json').read_text())
DEFAULT_LEVELS=json.loads((ROOT/'niveles.json').read_text())

def active(q,at):
    d=datetime.fromisoformat(q['timestamp'])
    return (at.date()==d.date() and at.weekday()<5 and 540<=at.hour*60+at.minute<1050
            and 0<=(at-d).total_seconds()<=90 and d.hour>=9)

def evaluate(c,q,at,rules):
    t=q['ticker']
    dt=datetime.fromisoformat(q['timestamp'])
    rows=c.execute('''SELECT ts,price,volume FROM ticks WHERE ticker=? AND source=? AND ts>=? AND ts<?
                     ORDER BY ts DESC,id DESC''',(t,q['source'],max((dt-timedelta(minutes=16)).isoformat(),q['session']+'T09:00'),q['timestamp'])).fetchall()
    points=[((dt-datetime.fromisoformat(ts)).total_seconds(),p,v) for ts,p,v in rows]
    prev=next((p for age,p,v in points if 900<=age<=960),None)
    mom=100*(q['price']/prev-1) if prev else None
    ratio=None
    five=[(0,q['volume'])]+[(age,v) for age,p,v in points if age<=330]
    offset=dt.hour*60+dt.minute-545
    if 0<=offset<len(VOLUME[t]) and VOLUME[t][offset]:
        stop=min(range(len(five)),key=lambda i:abs(five[i][0]-300))
        a,base=five[stop]
        if a>=270 and all(y-x<=90 and u is not None and v is not None and u>=v
                          for (x,u),(y,v) in zip(five[:stop],five[1:stop+1])):
            ratio=round((q['volume']-base)*300/a/VOLUME[t][offset],3)
    level,factor=rules.get(t,[DEFAULT_LEVELS[t],1.5])
    if t not in rules:
        cached=get(c,'auto_'+t,None)
        if cached and cached[0]==q['session']:
            level=cached[1]
        else:
            highs=[x[0] for x in c.execute('SELECT max(price) FROM ticks WHERE ticker=? AND substr(ts,1,10)<? GROUP BY substr(ts,1,10) ORDER BY substr(ts,1,10) DESC LIMIT 20',(t,q['session']))]
            if len(highs)>=20:level=max(highs)
            put(c,'auto_'+t,[q['session'],level])
    cross=bool(points and points[0][0]<=90 and points[0][1]<=level<q['price'])
    if cross and active(q,at):
        put(c,'cross_'+t,[level,q['timestamp'],q['source']])
    mark=get(c,'cross_'+t,None)
    if q['price']<=level and mark:put(c,'cross_'+t,None)
    hit=bool(mark and mark[0]==level and mark[2]==q['source'] and q['price']>level and
             0<=(dt-datetime.fromisoformat(mark[1])).total_seconds()<=300 and ratio is not None and ratio>=factor)
    score=sum([25*((q['change'] or 0)>0),25*((mom or 0)>0),25*(q['price']>level),25*((ratio or 0)>=factor)])
    if active(q,at) and hit:
        events=get(c,'hits',[])
        if not any(x['t']==t and x['cross']==mark[1] for x in events):
            events.insert(0,dict(t=t,cross=mark[1],ts=q['timestamp'],price=q['price'],level=level,ratio=ratio))
            put(c,'hits',events[:500])
    if active(q,at) and score==100:
        c.execute('INSERT OR IGNORE INTO signals VALUES(?,?,?,?,?,?)',(t,dt.strftime('%Y-%m-%dT%H:')+str(dt.minute//15),q['timestamp'],q['price'],score,q['source']))
    return dict(p=q['price'],ts=q['timestamp'],v=q['volume'],op=q['open'],pct=q['change'],low=q['low'],high=q['high'],ratio=ratio,mom=mom,level=level,factor=factor,score=score,hit=hit)

@app.post('/api/quotes')
def ingest():
    try:quotes,source=parse_quotes(request.get_json(silent=True))
    except ValueError as exc:return fail(str(exc))
    at=now()
    with LOCK,db() as c:
        archivo.save(c,quotes)
        market=get(c,'market3',{})
        rules=get(c,'rules3',{})
        for t,q in quotes.items():
            if t not in SECTORS or market.get(t,{}).get('ts','')>q['timestamp']:continue
            market[t]=evaluate(c,q,at,rules)
        put(c,'market3',market)
    folder=os.getenv('RADAR_BACKUP_DIR')
    if folder:daily_backup(folder,at.date().isoformat())
    return jsonify(count=len(quotes),source=source,warnings=[])

@app.get('/api/radar')
def radar():
    at=now()
    with db() as c:
        market=get(c,'market3',{})
        for a in market.values():a['fresh']=active({'timestamp':a['ts']},at)
        return jsonify(clock=at.isoformat(),market=market,events=get(c,'hits',[])[:20],rules=get(c,'rules3',{}),
                       folder=bool(os.getenv('RADAR_DB')),cloud=bool(os.getenv('RENDER'))),200,{'Cache-Control':'no-store'}

@app.get('/api/series')
def series():
    data={}
    with db() as c:
        for day,t,i,p in c.execute('SELECT day,ticker,slot,price FROM edges ORDER BY day'):
            data.setdefault(day,{}).setdefault(t,[None]*10)[i]=p
        return jsonify(data=data,signals=archivo.outcomes(c))

@app.get('/api/intradia/<t>')
def chart(t):
    if t not in SECTORS:return fail('Valor incorrecto')
    with db() as c:
        q=get(c,'market3',{}).get(t)
        if not q:return jsonify([])
        pts={}
        for ts,p,v in c.execute('SELECT ts,price,volume FROM ticks WHERE ticker=? AND ts>=? ORDER BY ts,id',(t,q['ts'][:10])):
            pts[ts[:16]]=[ts,p,v]
        return jsonify(list(pts.values()))

@app.post('/api/aviso')
def rule():
    d=request.get_json(silent=True)
    if not isinstance(d,dict) or not isinstance(d.get('t'),str) or d['t'] not in SECTORS:return fail('Valor incorrecto')
    t=d['t']
    with LOCK,db() as c:
        rules=get(c,'rules3',{})
        if d.get('reset') is True:rules.pop(t,None)
        else:
            p=d.get('level');v=d.get('factor')
            if type(p) not in (int,float) or type(v) not in (int,float) or not(0<p<100000 and 1<=v<=20):return fail('Nivel o volumen incorrecto')
            rules[t]=[p,v]
        put(c,'rules3',rules);put(c,'cross_'+t,None)
        market=get(c,'market3',{})
        if t in market:
            market[t].update(level=rules.get(t,[DEFAULT_LEVELS[t]])[0],factor=rules.get(t,[0,1.5])[1],score=None,hit=False)
            put(c,'market3',market)
    return jsonify(ok=True)

@app.get('/')
def home():return send_from_directory(ROOT,'index.html')
@app.get('/health')
def health():return jsonify(ok=True)
if __name__=='__main__':app.run(host='127.0.0.1',port=8000)
