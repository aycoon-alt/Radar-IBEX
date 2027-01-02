"""Carga una copia del receptor en IBEX Radar 3.0 local sin modificar avisos o simulaciones."""
import gzip,json,sys,sqlite3
from pathlib import Path
from datetime import datetime
import server,archivo

def importar(path):
    with server.db() as c,gzip.open(path,'rt',encoding='utf8') as f:
        c.execute('BEGIN IMMEDIATE')
        before=c.execute('SELECT count(*) FROM ticks').fetchone()[0]
        for i,line in enumerate(f,1):
            try:
                raw=json.loads(line)
                when=datetime.fromisoformat(raw['timestamp'])
                if when.tzinfo is None:raise ValueError('Falta zona horaria')
                # Validar con el reloj de la observación. No enviar históricos al canal en vivo.
                batch,_=server.parse_quotes(dict(quotes=[raw],source=raw.get('source','investing-browser')),reference=when)
                received=datetime.fromisoformat(raw['imported'].replace('Z','+00:00'))
                if received.tzinfo is None:raise ValueError('Falta zona horaria de captura')
                for q in batch.values():q['imported']=received.isoformat()
                archivo.save(c,batch)
            except Exception as exc:raise ValueError(f'Fila {i} incorrecta. Se cancela la importación de este archivo.') from exc
        return c.execute('SELECT count(*) FROM ticks').fetchone()[0]-before
if __name__=='__main__':
    files=sys.argv[1:]
    if not files:
        import tkinter as tk
        from tkinter import filedialog
        tk.Tk().withdraw()
        files=filedialog.askopenfilenames(title='Copia de IBEX Radar',filetypes=[('Radar','*.jsonl.gz')])
    for name in files:print(Path(name).name,importar(name),'capturas nuevas')
