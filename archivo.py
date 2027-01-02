"""Archivo append-only. Los puntos del navegador son observaciones, no operaciones."""
import json, math, zipfile, tempfile, sqlite3, csv, io, statistics
from datetime import date, timedelta
from pathlib import Path
from flask import send_file

ROOT=Path(__file__).parent
BASE=json.loads((ROOT/'tramos.json').read_text())
OMIT={'2026-07-01','2026-12-11','2026-12-14','2026-12-24','2026-12-31'}
SLOTS=[540,570,600,660,720,780,840,900,960,1040]
LABELS=[f'{m//60:02}:{m%60:02}' for m in SLOTS]

def schema(c):
    c.execute('CREATE TABLE IF NOT EXISTS signals(ticker TEXT, bucket TEXT, ts TEXT, price REAL, score REAL, source TEXT, PRIMARY KEY(ticker,bucket))')
    c.execute('''CREATE TABLE IF NOT EXISTS ticks(
      id INTEGER PRIMARY KEY, ticker TEXT, ts TEXT, source TEXT, received TEXT,
      price REAL, volume REAL, payload TEXT, UNIQUE(ticker,ts,source,payload))''')
    c.execute("CREATE INDEX IF NOT EXISTS por_valor_dia ON ticks(ticker,substr(ts,1,10),price)")
    c.execute('CREATE INDEX IF NOT EXISTS por_fecha ON ticks(ts)')
    c.execute('''CREATE TABLE IF NOT EXISTS edges(
      day TEXT,ticker TEXT,slot INTEGER,ts TEXT,price REAL,source TEXT,
      PRIMARY KEY(day,ticker,slot))''')

def save(c,quotes):
    for t,q in quotes.items():
        ts=q['timestamp']
        raw=json.dumps({k:v for k,v in q.items() if k!='imported'},sort_keys=True,separators=(',',':'),ensure_ascii=False)
        row=c.execute('INSERT OR IGNORE INTO ticks(ticker,ts,source,received,price,volume,payload) VALUES(?,?,?,?,?,?,?)',
                      (t,ts,q['source'],q['imported'],q['price'],q['volume'],raw))
        if not row.rowcount or q['universe']!='ibex' or ts[:10] in BASE or date.fromisoformat(ts[:10]).weekday()>4:continue
        minute=int(ts[11:13])*60+int(ts[14:16])
        for i,m in enumerate(SLOTS):
            if m<=minute<m+5:
                c.execute('''INSERT INTO edges VALUES(?,?,?,?,?,?) ON CONFLICT(day,ticker,slot)
                  DO UPDATE SET ts=excluded.ts,price=excluded.price,source=excluded.source
                  WHERE excluded.ts<=edges.ts''',(ts[:10],t,i,ts,q['price'],q['source']))

def export(c,full):
    f=tempfile.TemporaryFile()
    with zipfile.ZipFile(f,'w',8,allowZip64=True) as z:
        if full:
            with zipfile.ZipFile(ROOT/'bme.zip') as src:
                for name in src.namelist():z.writestr('bme/'+name,src.read(name))
        z.writestr('isin.json',(ROOT/'isin.json').read_bytes())
        z.writestr('LEEME.txt','BME/Sparcero: velas de un minuto, hora final UTC, julio-diciembre 2026 si se incluye bme/. Uso privado. Capturas: hora de mercado con desfase Madrid, volumen acumulado comunicado, no volumen de cada minuto. Extremos observados, no ejecuciones. Se omiten duplicados exactos. Los huecos no se rellenan. No incluye credenciales ni cartera.')
        z.writestr('senales.csv','ticker,hora,precio,puntos,fuente\n'+''.join(','.join(map(str,row))+'\n' for row in c.execute('SELECT ticker,ts,price,score,source FROM signals ORDER BY ts')))
        with z.open('capturas.jsonl','w',force_zip64=True) as out:
            for raw,at in c.execute('SELECT payload,received FROM ticks ORDER BY ts,id'):
                out.write((raw[:-1]+',"imported":'+json.dumps(at)+'}\n').encode())
        with z.open('minutos_observados.csv','w',force_zip64=True) as out:
            out.write(b'ticker,fuente,inicio_madrid,open,high,low,close,vol_acumulado_final,muestras\n')
            def emit(k,b):
                if k:out.write((','.join(map(str,(*k,*b)))+'\n').encode())
            key=None;b=[]
            for t,src,ts,p,v in c.execute('SELECT ticker,source,ts,price,volume FROM ticks ORDER BY ticker,source,ts,id'):
                k=(t,src,ts[:16]+':00'+ts[-6:])
                if k!=key:
                    emit(key,b)
                    key=k;b=[p,p,p,p,'',0]
                b[1]=max(p,b[1]);b[2]=min(p,b[2]);b[3]=p;b[4]=v if v is not None else '';b[5]+=1
            emit(key,b)
    f.seek(0)
    return send_file(f,mimetype='application/zip',as_attachment=True,download_name='IBEX_'+('completo' if full else 'capturas')+'.zip')


def outcomes(c):
    result=[]
    for t,ts,p,score,source in c.execute('SELECT ticker,ts,price,score,source FROM signals ORDER BY ts DESC LIMIT 50'):
        estimates=[]
        from datetime import datetime
        for mins in (15,30,60,120):
            start=datetime.fromisoformat(ts)+timedelta(minutes=mins)
            end=start+timedelta(seconds=90)
            r=c.execute('SELECT price,ts FROM ticks WHERE ticker=? AND source=? AND ts>=? AND ts<? ORDER BY ts,id LIMIT 1',
                        (t,source,start.isoformat(),end.isoformat())).fetchone()
            estimates.append(100*(r[0]/p-1) if r and r[1][:10]==ts[:10] and r[1][11:16]<'17:30' else None)
        result.append(dict(t=t,ts=ts,score=score,values=estimates))
    return result

def snapshot(dbpath,directory,day):
    """Una instantánea diaria, rotación de tres copias terminadas."""
    directory=Path(directory)
    directory.mkdir(parents=True,exist_ok=True)
    target=directory/f'ibex-{day}.sqlite3'
    if target.exists():return
    temp=target.with_suffix('.partial')
    src=sqlite3.connect(dbpath)
    try:
        dst=sqlite3.connect(temp)
        try:src.backup(dst,pages=256)
        finally:dst.close()
    finally:src.close()
    temp.replace(target)
    for old in sorted(directory.glob('ibex-????-??-??.sqlite3'))[:-3]:old.unlink()
