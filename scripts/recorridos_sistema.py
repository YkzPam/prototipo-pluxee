r"""Recorridos de sistema S01-S04 contra el prototipo servido por Waitress (HTTP local, SQLite nueva, datos ficticios).

Reproduce los casos de la Prueba 3 del informe y deja un registro legible para la evidencia.
Uso: .venv\Scripts\python.exe scripts\recorridos_sistema.py
La base desechable queda en .runtime/ y el registro en .evidencias/ (Git ignora ambas carpetas).
"""
import json
import os
import re
import subprocess
import sys
import time
import uuid
from datetime import datetime
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
STAMP = f'{datetime.now():%Y%m%d_%H%M%S}'
OUTPUT = ROOT / '.evidencias' / f'recorridos_sistema_{STAMP}.json'
PY = sys.executable
PORT = 8768
BASE = f'http://127.0.0.1:{PORT}'
DB = ROOT / '.runtime' / f'sistema_{STAMP}.sqlite3'
ENV = dict(os.environ, DJANGO_SETTINGS_MODULE='config.settings.development', PLUXEE_DB=str(DB),
           PROTOTYPE_PORT=str(PORT), PYTHONUTF8='1', PYTHONUNBUFFERED='1')
LOG = []


def out(text=''):
    print(text, flush=True)
    LOG.append(text)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Client:
    def __init__(self):
        self.jar = CookieJar()
        self.opener = build_opener(HTTPCookieProcessor(self.jar), NoRedirect())

    def request(self, method, path, data=None):
        url = path if path.startswith('http') else BASE + path
        body = urlencode(data).encode() if data is not None else None
        req = Request(url, data=body, method=method, headers={'Referer': url, 'Origin': BASE})
        try:
            with self.opener.open(req, timeout=30) as r:
                return r.status, dict(r.headers), r.read()
        except HTTPError as e:
            payload = e.read()
            headers = dict(e.headers)
            e.close()
            return e.code, headers, payload

    def get(self, path):
        return self.request('GET', path)

    def csrf(self, path):
        status, _, html = self.get(path)
        m = re.search(rb'name="csrfmiddlewaretoken" value="([^"]+)"', html)
        assert m, f'Sin token CSRF en {path} ({status})'
        return m.group(1).decode()

    def post(self, path, data, form_page=None):
        token = self.csrf(form_page or path)
        return self.request('POST', path, {**data, 'csrfmiddlewaretoken': token})

    def login(self, username, password):
        status, headers, _ = self.post('/ingresar/', {'username': username, 'password': password})
        assert status == 302, f'Ingreso fallido para {username}: {status}'
        return headers.get('Location')


def django_shell(code):
    r = subprocess.run([PY, 'manage.py', 'shell', '-c', code], cwd=ROOT, env=ENV, check=True,
                       capture_output=True, text=True, encoding='utf-8')
    return r.stdout.strip().splitlines()[-1]


def main():
    DB.parent.mkdir(exist_ok=True)
    OUTPUT.parent.mkdir(exist_ok=True)
    subprocess.run([PY, 'manage.py', 'migrate', '--noinput', '--verbosity', '0'], cwd=ROOT, env=ENV, check=True)
    subprocess.run([PY, 'manage.py', 'preparar_demo'], cwd=ROOT, env=ENV, check=True, capture_output=True)
    info = json.loads(django_shell(
        "import json; from beneficios.models import BenefitAccount, Merchant; "
        "from beneficios.demo_credentials import ADMIN_PASSWORD as a, BENEFICIARY_PASSWORD as b; "
        "acc=BenefitAccount.objects.get(user__username='beneficiario'); m=Merchant.objects.filter(active=True).order_by('pk').first(); "
        "print(json.dumps({'account': acc.pk, 'merchant': m.pk, 'code': m.code, 'name': m.name, 'a': a, 'b': b}))"))
    server = subprocess.Popen([PY, 'servidor.py'], cwd=ROOT, env=ENV, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    try:
        for _ in range(150):
            try:
                if Client().get('/ingresar/')[0] == 200:
                    break
            except OSError:
                time.sleep(0.2)
        out(f'Servidor Waitress en {BASE} | base SQLite nueva | datos ficticios de preparar_demo')
        acc = info['account']
        saldo, movs = f'/api/cuentas/{acc}/saldo/', f'/api/cuentas/{acc}/movimientos/'

        # S01 Inicio y consultas
        out('')
        out('S01 Inicio y consultas')
        ben = Client()
        ben.login('beneficiario', info['b'])
        s, _, b = ben.get(saldo)
        data = json.loads(b)['data']
        out(f'  GET {saldo:<28} -> HTTP {s} | saldo {data["balance"]:,} CLP'.replace(',', '.'))
        s, _, b = ben.get(movs)
        out(f'  GET {movs:<28} -> HTTP {s} | {json.loads(b)["data"]["total"]} movimientos')
        adm = Client()
        adm.login('administrador', info['a'])
        s, _, _ = adm.get('/seguimiento/')
        out(f'  GET /seguimiento/ (administrador)    -> HTTP {s} | panel de seguimiento')

        # S02 Pago QR
        out('')
        out(f'S02 Pago QR simulado de 2.500 CLP en {info["name"]}')
        key = str(uuid.uuid4())
        s, h, _ = ben.post('/pagar/', {'payment_step': 'review', 'method': 'qr', 'merchant': info['merchant'],
                                       'amount': '2500', 'qr_code': info['code'].lower(), 'pin': '4826',
                                       'idempotency_key': key})
        s2, _, page = ben.get(h['Location'])
        token = re.search(rb'name="review_token" value="([^"]+)"', page).group(1).decode()
        out(f'  POST /pagar/ (revisión)              -> HTTP {s} | resumen HTTP {s2}')
        s, h, _ = ben.request('POST', '/pagar/', {'payment_step': 'confirm', 'review_token': token,
                                                  'csrfmiddlewaretoken': ben.csrf(h['Location'])})
        receipt = h.get('Location')
        out(f'  POST /pagar/ (confirmación)          -> HTTP {s} | comprobante {receipt.rsplit("/", 2)[-2][:8]}…')
        s, h2, _ = ben.request('POST', '/pagar/', {'payment_step': 'confirm', 'review_token': token,
                                                   'csrfmiddlewaretoken': ben.csrf('/pagar/')})
        out(f'  POST /pagar/ (confirmación repetida) -> HTTP {s} | mismo comprobante: {h2.get("Location") == receipt}')
        s, hp, _ = ben.get(receipt + 'pdf/')
        out(f'  GET comprobante PDF                  -> HTTP {s} | {hp.get("Content-Type")}')
        s, _, b = ben.get(saldo)
        bal_after = json.loads(b)['data']['balance']
        s3, _, b3 = ben.get(movs)
        out(f'  GET saldo y movimientos              -> HTTP {s} | saldo {bal_after:,} CLP | '
            f'{json.loads(b3)["data"]["total"]} movimientos'.replace(',', '.'))

        # S03 Reporte de soporte
        out('')
        out('S03 Reporte de soporte')
        s, _, _ = ben.post('/reportes/', {'category': 'balance',
                                          'description': 'Saldo pendiente después de pagar en el comercio'})
        out(f'  POST /reportes/ (beneficiario)       -> HTTP {s} | reporte registrado')
        _, _, inbox = adm.get('/seguimiento/reportes/')
        folio = re.search(rb'/seguimiento/reportes/([0-9a-f-]{36})/', inbox).group(1).decode()
        for status, text in (('review', 'Se revisó la consulta.'), ('resolved', 'La consulta volvió a responder.')):
            s, _, _ = adm.post(f'/seguimiento/reportes/{folio}/', {'status': status, 'response': text},
                               form_page='/seguimiento/reportes/')
            out(f'  POST estado «{status}» (administrador){" " * (9 - len(status))}-> HTTP {s}')
        _, _, mine = ben.get('/reportes/')
        out(f'  GET /reportes/ (beneficiario)        -> folio {folio[:8]}… visible: {folio.encode() in mine} | '
            f'respuesta visible: {"La consulta volvió a responder.".encode() in mine}')

        # S04 Recuperación de saldo
        out('')
        out('S04 Recuperación de saldo ante una interrupción')
        ben.get(saldo)
        s, _, _ = adm.post('/seguimiento/servicios/', {'service': 'balance', 'state': 'unavailable'}, form_page='/seguimiento/')
        out(f'  POST /seguimiento/servicios/ interrumpe saldo -> HTTP {s}')
        s, h, b = ben.get(saldo)
        payload = json.loads(b)
        last = payload.get('last_confirmed_balance') or payload.get('last_confirmed') or {}
        shown = last.get('balance') if isinstance(last, dict) else last
        out(f'  GET saldo durante la interrupción    -> HTTP {s} | estado {payload.get("status")} | '
            f'último saldo confirmado {shown} | Retry-After {h.get("Retry-After")}')
        s, h, _ = ben.get(saldo)
        out(f'  GET saldo (reintento inmediato)      -> HTTP {s} | Retry-After {h.get("Retry-After")}')
        s, _, _ = adm.post('/seguimiento/servicios/', {'service': 'balance', 'state': 'available'}, form_page='/seguimiento/')
        out(f'  POST /seguimiento/servicios/ restablece -> HTTP {s}')
        time.sleep(2.5)
        s, _, b = ben.get(saldo)
        out(f'  GET saldo tras el restablecimiento   -> HTTP {s} | saldo {json.loads(b)["data"]["balance"]:,} CLP'.replace(',', '.'))
        out('')
        out('4 recorridos ejecutados.')
        OUTPUT.write_text(json.dumps({'log': LOG, 'last_payload_s04': payload}, ensure_ascii=False, indent=2),
                          encoding='utf-8')
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == '__main__':
    main()
