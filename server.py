"""IBEX Radar – research and paper trading with authenticated JSON quote feed."""
import os, re, json, sqlite3, math, hmac, unicodedata, threading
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
DOW_GROUPS = {"Tecnología":"MSFT CSCO AAPL NVDA IBM CRM", "Financiero":"GS JPM TRV AXP V", "Salud":"MRK AMGN JNJ UNH", "Industria":"BA CAT MMM HON", "Consumo":"DIS MCD AMZN HD NKE", "Consumo básico":"KO WMT PG", "Energía":"CVX", "Materiales":"SHW", "Comunicación":"GOOGL"}
DOW_SECTORS = {t:s for s,ts in DOW_GROUPS.items() for t in ts.split()}
ALL_SECTORS = {**SECTORS,**DOW_SECTORS}
def universe(t): return "dow" if t in DOW_SECTORS else "ibex"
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
    if request.path=="/api/quotes" and request.method=="POST":
        secret=os.getenv("RADAR_INGEST_TOKEN","")
        supplied=request.headers.get("Authorization","")
        if len(secret)<24: return fail("Canal automático sin configurar",503)
        if not hmac.compare_digest(supplied.encode(),("Bearer "+secret).encode()): return fail("Token de recepción incorrecto",401)
        return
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
def parse_quotes(payload):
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
            age=(now()-dt).total_seconds()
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

def clip(v): return max(-1,min(1,v))
SIGN={"compra fuerte":1,"compra":.6,"neutral":0,"venta":-.6,"venta fuerte":-1,"strong buy":1,"buy":.6,"sell":-.6,"strong sell":-1}
POS=("supera previsiones","eleva previsiones","aumenta beneficio","beneficio crece","nuevo contrato","mejora recomendacion","record de beneficios")
NEG=("recorta previsiones","reduce beneficio","caida del beneficio","profit warning","suspende dividendo","rebaja recomendacion","perdidas")
def sentiment(text):
    s=norm(text)
    return clip(sum(k in s for k in POS)-sum(k in s for k in NEG))
def scores(quotes,news,history=None):
    history=history or {}
    output=[]
    for t,q0 in quotes.items():
        q=dict(q0); p=q["price"]; q["universe"]=universe(t)
        age=(now()-datetime.fromisoformat(q["timestamp"])).total_seconds() if q["timestamp"] else None
        q["age"]=round(age) if age is not None else None
        q["fresh"]=age is not None and 0<=age<=120
        q["spread"]=(q["ask"]-q["bid"])/p*100 if q["ask"] and q["bid"] and 0<q["bid"]<=q["ask"] else None
        peers=[v["change"] for tk,v in quotes.items() if tk!=t and universe(tk)==universe(t) and v["sector"]==q["sector"] and v["sector"]!="Otros / sin clasificar" and v["session"]==q["session"] and v["change"] is not None]
        market=[v["change"] for tk,v in quotes.items() if tk!=t and tk in ALL_SECTORS and universe(tk)==universe(t) and v["session"]==q["session"] and v["change"] is not None]
        recent=[n for n in news if n["ticker"]==t and n["session"]==q["session"]]
        vals={};q["momentum"]={}
        def add(key,w,v):
            if v is not None: vals[key]={"weight":w,"value":round(clip(v),4)}
        end=datetime.fromisoformat(q["timestamp"])
        points=[(datetime.fromisoformat(x["time"]),x["price"]) for x in history.get(t,[]) if x["time"].startswith(q["session"]) and x["price"]>0]
        for k,minutes,weight,scale in [("5m",5,15,.5),("15m",15,10,1),("1h",60,5,2)]:
            # One slot per horizon. A single one-hour indicator cannot fill all 30 points.
            target=end-timedelta(minutes=minutes)
            prior=[(dt,v) for dt,v in points if target-timedelta(minutes=2)<=dt<=target]
            if prior:
                _,v=max(prior)
                q["momentum"][k]=100*(p/v-1)
            label=norm(q["technical"].get(k,""))
            if label in SIGN:add(f"Técnico {minutes} min",weight,SIGN[label])
            elif k in q["momentum"]:add(f"Impulso observado {minutes} min",weight,q["momentum"][k]/scale)
        add("Desde apertura",20,((p/q["open"]-1)*100)/1.5 if q["open"] and q["open"]>0 else None)
        add("Rango diario",10,2*(p-q["low"])/(q["high"]-q["low"])-1 if q["high"] and q["low"] and q["high"]>q["low"] else None)
        # Compare with intraday expected daily volume, linear approximation.
        ratio=None
        if q["timestamp"] and q["volume"] is not None and q["avgvol"] and q["avgvol"]>0:
            dt=datetime.fromisoformat(q["timestamp"])
            if t in DOW_SECTORS: dt=dt.astimezone(ZoneInfo("America/New_York"))
            mins=dt.hour*60+dt.minute-(570 if t in DOW_SECTORS else 540)
            duration=390 if t in DOW_SECTORS else (300 if (dt.month,dt.day) in [(12,24),(12,31)] else 510)
            if mins>=15: ratio=q["volume"]/(q["avgvol"]*min(1,mins/duration))
        q["relative_volume"]=round(ratio,2) if ratio is not None else None
        add("Volumen y dirección",15,max(0,clip((ratio-1)/2))*clip((q["change"] or 0)/.5) if ratio is not None and q["change"] is not None else None)
        peer=sum(peers)/len(peers) if peers else None
        bench=sum(market)/len(market) if market else None
        q["sector_change"]=peer; q["benchmark_change"]=bench
        add("Sector",10,peer/1.5 if peer is not None else None)
        add("Fortaleza relativa",5,(q["change"]-bench)/1.5 if bench is not None and q["change"] is not None else None)
        add("Noticias",10,sum(n["sentiment"] for n in recent)/len(recent) if recent and any(n["sentiment"]!=0 for n in recent) else None)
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
        return jsonify(quotes=scores(q,news,get(c,"history",{})),history=get(c,"history",{}),news=news,trades=get(c,"trades",[]),settings=settings,import_info=get(c,"import_info",{}),sectors=SECTORS,dow_sectors=DOW_SECTORS,feeds=get(c,"feeds",{}),now=now().isoformat(),rss_configured=bool(os.getenv("NEWS_RSS_URLS")), predictions=get(c,"predictions",[]))
@app.post("/api/quotes")
def receive_prices():
    payload=request.get_json(silent=True)
    try: quotes,source=parse_quotes(payload)
    except ValueError as e:return fail(str(e))
    warnings=[]
    session=max(q["session"] for q in quotes.values())
    with LOCK,db() as c:
        history=get(c,"history",{}); current=get(c,"quotes",{})
        ns=get(c,"news",[])
        # Browser can supply only linked public headlines, with an explicit same-session ticker.
        incoming=payload.get("news",[])
        if isinstance(incoming,list):
            seen={(n["ticker"],n["title"],n["session"]) for n in ns}
            for item in incoming[:100]:
                if not isinstance(item,dict):continue
                t=item.get("ticker"); title=item.get("title"); link=item.get("url"); day=item.get("session")
                if not isinstance(t,str) or t not in quotes or not isinstance(title,str) or not isinstance(link,str) or day!=quotes[t]["session"]:continue
                try: u=urlparse(link)
                except ValueError:continue
                if u.scheme!="https" or u.netloc!="es.investing.com" or not u.path.startswith("/news/") or len(title)>300 or len(title)<15:continue
                key=(t,title,day)
                if key not in seen:
                    ns.append({"ticker":t,"title":title,"session":day,"sentiment":sentiment(title),"source":"Investing · titular","url":link[:500]});seen.add(key)
            put(c,"news",ns[-2000:])
        for t,q in quotes.items():
            previous=current.get(t)
            if previous and (previous["session"]>q["session"] or (previous.get("timestamp") and q.get("timestamp") and previous["timestamp"]>q["timestamp"])):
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
        for q in scores(current,get(c,"news",[]),history):
            if q["ticker"] not in quotes or q["timestamp"]!=quotes[q["ticker"]]["timestamp"] or not q["timestamp"] or not q["ask"] or not q["bid"] or not 0<q["bid"]<=q["ask"]:continue
            if q["score"] is None or q["score"]<70 or q["coverage"]<70:continue
            dt=datetime.fromisoformat(q["timestamp"]);bucket=dt.hour*4+dt.minute//15
            key=(q["ticker"],q["session"],bucket)
            if key not in keys:
                predictions.append({"ticker":q["ticker"],"session":q["session"],"time":q["timestamp"],"bucket":bucket,"entry":q["ask"],"score":q["score"],"coverage":q["coverage"],"result":None,"expired":False});keys.add(key)
        put(c,"predictions",predictions[-3000:])
        put(c,"history",history);put(c,"quotes",current)
        info={"at":now().isoformat(),"session":session,"count":len(quotes),"warnings":warnings,"source":source}
        put(c,"import_info",info)
        feeds=get(c,"feeds",{})
        for market_key in {universe(t) for t in quotes}:
            feeds[market_key]={**info,"count":sum(universe(t)==market_key for t in quotes)}
        put(c,"feeds",feeds)
    return jsonify(count=len(quotes),warnings=warnings,source=source)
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
        if t in DOW_SECTORS:return fail("Simulador reservado al IBEX en euros.")
        if not q or not q["timestamp"]:return fail("Falta una cotización con hora verificable.")
        if q.get("source")=="investing-browser" and q.get("market")!="BME":return fail("Cotización orientativa: falta horquilla de BME verificada.")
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
