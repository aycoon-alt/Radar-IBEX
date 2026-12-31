"""IBEX Radar – private, CSV-based research and paper trading."""
import csv, io, os, re, json, sqlite3, math, hmac, unicodedata, threading
from datetime import datetime, date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib.request import urlopen, Request
from urllib.parse import urlparse
from xml.etree import ElementTree as ET
from email.utils import parsedate_to_datetime
from flask import Flask, request, jsonify, Response, send_from_directory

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
PASSWORD = os.getenv("APP_PASSWORD", "")
def now(): return datetime.now(TZ)
def db():
    c = sqlite3.connect(DB, timeout=10)
    c.execute("CREATE TABLE IF NOT EXISTS state (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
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
    if not PASSWORD:
        if os.getenv("RENDER"): return Response("Configura APP_PASSWORD para acceder.",503)
        return
    a=request.authorization
    if not a or not hmac.compare_digest(a.username or "",os.getenv("APP_USER","admin")) or not hmac.compare_digest(a.password or "",PASSWORD):
        return Response("Acceso privado",401,{"WWW-Authenticate":'Basic realm="IBEX Radar"'})
    # Reject browser cross-origin writes, Basic Auth credentials may be cached.
    if request.method=="POST":
        origin=request.headers.get("Origin")
        if origin and urlparse(origin).netloc!=request.host: return fail("Origen no permitido",403)

def norm(s):
    return "".join(x for x in unicodedata.normalize("NFKD",str(s).lower().strip()) if not unicodedata.combining(x))
def num(s):
    s=str(s or "").strip().replace(" ","").replace("\u00a0","").replace("%","").replace("−","-").replace("€","")
    mul=1
    if s and s[-1].upper() in "KMB":
        mul={"K":1e3,"M":1e6,"B":1e9}[s[-1].upper()];s=s[:-1]
    if "," in s:
        if "." in s and s.rfind(".")>s.rfind(","): s=s.replace(",","")
        else: s=s.replace(".","").replace(",",".")
    elif re.fullmatch(r"[+-]?\d{1,3}(\.\d{3})+",s) and mul==1:
        # In Investing price fields a dot may be decimal; use plain decimal.
        pass
    try:
        v=float(s)*mul
        return v if math.isfinite(v) else None
    except ValueError: return None
def parse_csv(raw,session):
    try: content=raw.decode("utf-8-sig")
    except UnicodeDecodeError: content=raw.decode("cp1252")
    try: dialect=csv.Sniffer().sniff(content[:5000],delimiters=",;\t")
    except csv.Error: dialect=csv.excel
    reader=csv.reader(io.StringIO(content),dialect)
    headers=next(reader,[])
    h=[norm(x) for x in headers]
    def pick(row,*names):
        for name in names:
            if norm(name) in h:
                i=h.index(norm(name))
                return row[i].strip() if i<len(row) else ""
        return ""
    if not any(x in h for x in ("simbolo","symbol","ticker")) or not any(x in h for x in ("ultimo","last","price","precio")):
        raise ValueError("CSV sin columnas Símbolo y Último. Exporta todas las pestañas de Investing.")
    out={}; warnings=[]
    for row in reader:
        if not any(row): continue
        t=pick(row,"Símbolo","Symbol","Ticker").upper().replace(".MC","")
        p=num(pick(row,"Último","Last","Price","Precio"))
        market=pick(row,"Mercado","Exchange","Market")
        if not t or p is None or p<=0:
            warnings.append(f"{t or 'Fila sin símbolo'}: precio no válido");continue
        def n(*names): return num(pick(row,*names))
        q={"ticker":t,"name":pick(row,"Nombre","Name") or t,"market":market,"sector":SECTORS.get(t,"Otros / sin clasificar"),"price":p,
           "bid":n("Compra","Bid"),"ask":n("Venta","Ask"),"open":n("Apertura","Open"),"prev":n("Anterior","Prev. Close","Previous Close"),
           "high":n("Máximo","High"),"low":n("Mínimo","Low"),"change":n("% var.","Change %","Chg %"),"volume":n("Vol.","Volume"),
           "avgvol":n("Vol. promedio (3m)","Avg. Volume (3m)"),"cap":n("Cap. mercado","Market Cap"),
           "technical":{k:pick(row,*v) for k,v in {"5m":["5 minutos","5 Minutes"],"15m":["15 minutos","15 Minutes"],"30m":["30 minutos","30 Minutes"],"1h":["1 hora","1 Hour"],"5h":["5 horas","5 Hours"],"day":["Diario","Daily"]}.items()},
           "session":session,"time":pick(row,"Fecha/Hora","Time","Date/Time"),"imported":now().isoformat()}
        if q["change"] is None and q["prev"] and q["prev"]>0: q["change"]=(p/q["prev"]-1)*100
        ts=None
        if re.fullmatch(r"\d{1,2}:\d{2}(:\d{2})?",q["time"]):
            try: ts=datetime.fromisoformat(session+"T"+q["time"]).replace(tzinfo=TZ).isoformat()
            except ValueError: pass
        q["timestamp"]=ts
        out[t]=q
    if not out: raise ValueError("No hay cotizaciones válidas en el archivo.")
    return out,warnings
def clip(v): return max(-1,min(1,v))
SIGN={"compra fuerte":1,"compra":.6,"neutral":0,"venta":-.6,"venta fuerte":-1,"strong buy":1,"buy":.6,"sell":-.6,"strong sell":-1}
POS=("supera previsiones","eleva previsiones","aumenta beneficio","beneficio crece","nuevo contrato","mejora recomendacion","record de beneficios")
NEG=("recorta previsiones","reduce beneficio","caida del beneficio","profit warning","suspende dividendo","rebaja recomendacion","perdidas")
def sentiment(text):
    s=norm(text)
    return clip(sum(k in s for k in POS)-sum(k in s for k in NEG))
def scores(quotes,news):
    output=[]
    for t,q0 in quotes.items():
        q=dict(q0); p=q["price"]
        age=(now()-datetime.fromisoformat(q["timestamp"])).total_seconds() if q["timestamp"] else None
        q["age"]=round(age) if age is not None else None
        q["fresh"]=age is not None and 0<=age<=120
        q["spread"]=(q["ask"]-q["bid"])/p*100 if q["ask"] and q["bid"] and 0<q["bid"]<=q["ask"] else None
        peers=[v["change"] for tk,v in quotes.items() if tk!=t and v["sector"]==q["sector"] and v["sector"]!="Otros / sin clasificar" and v["session"]==q["session"] and v["change"] is not None]
        market=[v["change"] for tk,v in quotes.items() if tk!=t and tk in SECTORS and v["session"]==q["session"] and v["change"] is not None]
        recent=[n for n in news if n["ticker"]==t and n["session"]==q["session"]]
        tech=[SIGN[norm(q["technical"].get(k,""))] for k in ("5m","15m","1h") if norm(q["technical"].get(k,"")) in SIGN]
        vals={}
        def add(key,w,v):
            if v is not None: vals[key]={"weight":w,"value":round(clip(v),4)}
        add("Técnico",30,sum(tech)/len(tech) if tech else None)
        add("Desde apertura",20,((p/q["open"]-1)*100)/1.5 if q["open"] and q["open"]>0 else None)
        add("Rango diario",10,2*(p-q["low"])/(q["high"]-q["low"])-1 if q["high"] and q["low"] and q["high"]>q["low"] else None)
        # Compare with intraday expected daily volume, linear approximation.
        ratio=None
        if q["timestamp"] and q["volume"] is not None and q["avgvol"] and q["avgvol"]>0:
            dt=datetime.fromisoformat(q["timestamp"])
            mins=dt.hour*60+dt.minute-540
            duration=300 if (dt.month,dt.day) in [(12,24),(12,31)] else 510
            if mins>=15: ratio=q["volume"]/(q["avgvol"]*min(1,mins/duration))
        q["relative_volume"]=round(ratio,2) if ratio is not None else None
        add("Volumen y dirección",15,max(0,clip((ratio-1)/2))*clip((q["change"] or 0)/.5) if ratio is not None and q["change"] is not None else None)
        peer=sum(peers)/len(peers) if peers else None
        bench=sum(market)/len(market) if market else None
        q["sector_change"]=peer; q["benchmark_change"]=bench
        add("Sector",10,peer/1.5 if peer is not None else None)
        add("Fortaleza relativa",5,(q["change"]-bench)/1.5 if bench is not None and q["change"] is not None else None)
        add("Noticias",10,sum(n["sentiment"] for n in recent)/len(recent) if recent else None)
        coverage=sum(v["weight"] for v in vals.values())
        q["coverage"]=coverage
        q["score"]=round(50+50*sum(v["weight"]*v["value"] for v in vals.values())/100,1) if coverage>=40 else None
        q["factors"]=vals;q["news"]=recent
        q["signal"]="Sin datos suficientes" if q["score"] is None else "Datos antiguos / sin hora" if not q["fresh"] else "Vigilancia alcista" if q["score"]>=70 and coverage>=70 else "Vigilancia bajista" if q["score"]<=30 and coverage>=70 else "Neutral"
        output.append(q)
    return sorted(output,key=lambda q:(q["score"] is not None,q["score"] or 0),reverse=True)

@app.get("/health")
def health():return jsonify(ok=True)
@app.get("/")
def index():return send_from_directory(ROOT,"index.html")
@app.get("/api/state")
def state():
    with db() as c:
        q=get(c,"quotes",{}); news=get(c,"news",[]); settings=get(c,"settings",{"cash":10000,"fee":1,"tax":0,"slip":0})
        return jsonify(quotes=scores(q,news),history=get(c,"history",{}),news=news,trades=get(c,"trades",[]),settings=settings,import_info=get(c,"import_info",{}),sectors=SECTORS,now=now().isoformat(),rss_configured=bool(os.getenv("NEWS_RSS_URLS")), predictions=get(c,"predictions",[]))
@app.post("/api/import")
def import_prices():
    f=request.files.get("file"); session=request.form.get("session","")
    if not f:return fail("Selecciona un CSV.")
    try:
        if date.fromisoformat(session)>now().date():raise ValueError("Fecha futura")
        quotes,warnings=parse_csv(f.read(),session)
    except (ValueError,csv.Error) as e:return fail(str(e))
    with LOCK,db() as c:
        history=get(c,"history",{}); current=get(c,"quotes",{})
        for t,q in quotes.items():
            previous=current.get(t)
            if previous and (previous["session"]>session or (previous.get("timestamp") and q.get("timestamp") and previous["timestamp"]>q["timestamp"])):
                warnings.append(f"{t}: instantánea anterior; conservada solo en historial")
            else: current[t]=q
            if q["timestamp"]:
                data=history.setdefault(t,[])
                point={"time":q["timestamp"],"price":q["price"],"bid":q["bid"],"ask":q["ask"]}
                data=[x for x in data if x["time"]!=point["time"]]+[point]
                history[t]=sorted(data,key=lambda x:x["time"])[-3000:]
        # Register the first qualifying observation per 15-minute window.
        predictions=get(c,"predictions",[])
        for pred in predictions:
            nq=quotes.get(pred["ticker"])
            if pred.get("result") is not None or pred.get("expired") or not nq or not nq["timestamp"] or nq["session"]!=pred["session"]:continue
            delta=(datetime.fromisoformat(nq["timestamp"])-datetime.fromisoformat(pred["time"])).total_seconds()
            if 900<=delta<=1800 and nq.get("bid") and nq["bid"]>0:
                pred["exit"]=nq["bid"];pred["exit_time"]=nq["timestamp"]
                pred["result"]=round(100*(nq["bid"]/pred["entry"]-1),4)
            elif delta>1800:pred["expired"]=True
        keys={(p["ticker"],p["time"][:10],p["bucket"]) for p in predictions}
        for q in scores(current,get(c,"news",[])):
            if q["ticker"] not in quotes or q["timestamp"]!=quotes[q["ticker"]]["timestamp"] or not q["timestamp"] or not q["ask"] or not q["bid"] or not 0<q["bid"]<=q["ask"]:continue
            if q["score"] is None or q["score"]<70 or q["coverage"]<70:continue
            dt=datetime.fromisoformat(q["timestamp"]);bucket=dt.hour*4+dt.minute//15
            key=(q["ticker"],q["session"],bucket)
            if key not in keys:
                predictions.append({"ticker":q["ticker"],"session":q["session"],"time":q["timestamp"],"bucket":bucket,"entry":q["ask"],"score":q["score"],"coverage":q["coverage"],"result":None,"expired":False});keys.add(key)
        put(c,"predictions",predictions[-3000:])
        put(c,"history",history);put(c,"quotes",current);put(c,"import_info",{"at":now().isoformat(),"session":session,"count":len(quotes),"warnings":warnings})
    return jsonify(count=len(quotes),warnings=warnings)
@app.post("/api/news")
def add_news():
    j=request.get_json(silent=True) or {}; t=str(j.get("ticker","")).upper(); title=str(j.get("title","")).strip()[:500]; session=str(j.get("session",""))
    if not t or not title:return fail("Falta símbolo o titular.")
    try: date.fromisoformat(session)
    except ValueError:return fail("Fecha inválida")
    with LOCK,db() as c:
        ns=get(c,"news",[])
        x={"ticker":t,"title":title,"session":session,"sentiment":sentiment(title),"source":"Entrada manual","url":""}
        if not any(n["ticker"]==t and n["title"]==title and n["session"]==session for n in ns): ns.append(x)
        put(c,"news",ns[-2000:])
    return jsonify(ok=True)
@app.post("/api/rss")
def rss():
    urls=[u.strip() for u in os.getenv("NEWS_RSS_URLS","").split(",") if u.strip()]
    if not urls:return fail("Configura NEWS_RSS_URLS con canales RSS cuya reutilización esté autorizada. También puedes registrar titulares manualmente.")
    errors=[]; collected=[]; matched=0
    with db() as c: quotes=get(c,"quotes",{})
    for url in urls[:5]:
        try:
            if urlparse(url).scheme!="https":raise ValueError("Solo HTTPS")
            with urlopen(Request(url,headers={"User-Agent":"IBEXRadar/1.0 RSS reader"}),timeout=7) as r: raw=r.read(1000001)
            if len(raw)>1000000 or b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():raise ValueError("XML no permitido")
            for x in ET.fromstring(raw).findall(".//item")[:100]:
                title=x.findtext("title","").strip()[:500]; link=x.findtext("link","")
                if not title:continue
                try: day=parsedate_to_datetime(x.findtext("pubDate","")).astimezone(TZ).date().isoformat()
                except Exception:continue
                for t,q in quotes.items():
                    names=[norm(t),norm(q["name"]).split(" s.a")[0]]
                    if any(len(n)>=3 and re.search(r"(?<!\w)"+re.escape(n)+r"(?!\w)",norm(title)) for n in names):
                        collected.append({"ticker":t,"title":title,"session":day,"sentiment":sentiment(title),"source":urlparse(url).netloc,"url":link if urlparse(link).scheme=="https" else ""});matched+=1
        except Exception as e:errors.append(f"{urlparse(url).netloc}: {type(e).__name__}")
    with LOCK,db() as c:
        ns=get(c,"news",[]); keys={(n["ticker"],n["title"],n["session"]) for n in ns}
        for n in collected:
            key=(n["ticker"],n["title"],n["session"])
            if key not in keys:ns.append(n);keys.add(key)
        put(c,"news",ns[-2000:])
    return jsonify(matched=matched,errors=errors)
@app.post("/api/settings")
def settings():
    j=request.get_json(silent=True) or {}
    try:
        x={k:float(j[k]) for k in ["cash","fee","tax","slip"]}
        if not all(math.isfinite(v) and v>=0 for v in x.values()) or x["cash"]<=0 or x["tax"]>10 or x["slip"]>10:raise ValueError()
    except Exception:return fail("Costes o capital no válidos.")
    with LOCK,db() as c:
        if get(c,"trades",[]):return fail("Para cambiar costes reinicia el simulador.")
        put(c,"settings",x)
    return jsonify(ok=True)
@app.post("/api/trade")
def trade():
    j=request.get_json(silent=True) or {}; t=str(j.get("ticker","")).upper(); action=j.get("action")
    try:
        qty=int(j.get("qty",0))
        if qty<=0 or qty>10000000 or float(j["qty"])!=qty:raise ValueError()
    except Exception:return fail("Número de acciones inválido.")
    with LOCK,db() as c:
        q=get(c,"quotes",{}).get(t); tr=get(c,"trades",[]); s=get(c,"settings",{"cash":10000,"fee":1,"tax":0,"slip":0})
        if not q or not q["timestamp"]:return fail("Falta una cotización con hora verificable.")
        if not j.get("historical") and not 0<=(now()-datetime.fromisoformat(q["timestamp"])).total_seconds()<=120:return fail("Cotización antigua. Activa simulación histórica expresamente.")
        if action not in ["buy","sell"]:return fail("Operación inválida")
        price=q["ask"] if action=="buy" else q["bid"]
        if price is None or price<=0:return fail("Falta precio de compra/venta. No se simula con último precio.")
        if q["bid"] and q["ask"] and q["bid"]>q["ask"]:return fail("Horquilla inválida.")
        if tr and q["timestamp"]<tr[-1]["time"]:return fail("No puedes simular operaciones retrocediendo en el tiempo.")
        own=sum(x["qty"]*(1 if x["action"]=="buy" else -1) for x in tr if x["ticker"]==t)
        cash=s["cash"]+sum(x["net"] for x in tr)
        price*=1+s["slip"]/100 if action=="buy" else 1-s["slip"]/100
        amount=qty*price
        net=-(amount*(1+s["tax"]/100)+s["fee"]) if action=="buy" else amount-s["fee"]
        if action=="buy" and -net>cash+1e-8:return fail("Saldo insuficiente.")
        if action=="sell" and qty>own:return fail("No tienes tantas acciones.")
        x={"ticker":t,"qty":qty,"action":action,"price":round(price,6),"net":round(net,4),"time":q["timestamp"],"fee":s["fee"],"historical":bool(j.get("historical"))}
        tr.append(x);put(c,"trades",tr)
    return jsonify(trade=x)
@app.post("/api/reset")
def reset():
    with LOCK,db() as c:put(c,"trades",[])
    return jsonify(ok=True)
if __name__=="__main__":app.run(host="0.0.0.0",port=int(os.getenv("PORT","8000")))
