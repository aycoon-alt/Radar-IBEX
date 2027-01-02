import threading,webbrowser
from werkzeug.serving import make_server
from server import app

if __name__=='__main__':
    http=make_server('127.0.0.1',8000,app,threaded=True)
    print('IBEX Radar 3.0  http://127.0.0.1:8000   Ctrl+C para cerrar.')
    threading.Timer(1,lambda:webbrowser.open('http://127.0.0.1:8000')).start()
    http.serve_forever()
