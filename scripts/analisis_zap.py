r"""Dirige OWASP ZAP (modo servicio) contra el prototipo local en tres fases: sin sesión, beneficiario y administrador.

Solo analiza el prototipo local (https://127.0.0.1:8443). El análisis activo envía formularios: respaldar la base antes.
Requiere ZAP 2.17.0 iniciado como servicio en el puerto 8090, con la clave de su API en la variable ZAP_API_KEY.

Uso: .venv\Scripts\python.exe scripts\analisis_zap.py <etiqueta> [fases...]   fases: anonimo beneficiario administrador
Los resultados quedan en .evidencias/zap/<etiqueta>/. Los archivos de sesión de ZAP contienen cookies: no se publican.
"""
import http.cookiejar
import json
import os
import re
import ssl
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from beneficios.demo_credentials import ADMIN_PASSWORD, BENEFICIARY_PASSWORD  # noqa: E402

API = 'http://127.0.0.1:8090'
KEY = os.environ.get('ZAP_API_KEY', '')
TARGET = 'https://127.0.0.1:8443'
ACCOUNTS = {'beneficiario': ('beneficiario', BENEFICIARY_PASSWORD), 'administrador': ('administrador', ADMIN_PASSWORD)}
# Rutas que terminarían la sesión usada por el análisis o cambiarían la contraseña de esa cuenta.
EXCLUDE = [r'.*/salir/.*', r'.*/cuenta/clave/.*', r'.*/cuenta/sesiones/cerrar-otras/.*', r'.*/static/.*']
SCAN_MINUTES = {'anonimo': 15, 'beneficiario': 20, 'administrador': 20}


def zap(path, **params):
    params['apikey'] = KEY
    url = f'{API}/JSON/{path}/?{urllib.parse.urlencode(params)}'
    with urllib.request.urlopen(url, timeout=120) as response:
        return json.load(response)


def log(text):
    print(time.strftime('%H:%M:%S'), text, flush=True)


def wait(view, scan_id, label):
    while True:
        status = int(zap(view, scanId=scan_id)['status'])
        log(f'{label}: {status} %')
        if status >= 100:
            return
        time.sleep(15)


def wait_passive():
    while int(zap('pscan/view/recordsToScan')['recordsToScan']) > 0:
        time.sleep(3)


def login(name):
    """Ingresa a través del proxy de ZAP y devuelve el encabezado Cookie de la sesión."""
    user, password = ACCOUNTS[name]
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE  # ZAP presenta su propio certificado como proxy local.
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({'https': API, 'http': API}),
        urllib.request.HTTPSHandler(context=context), urllib.request.HTTPCookieProcessor(jar))
    page = opener.open(f'{TARGET}/ingresar/', timeout=60).read().decode('utf-8')
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page).group(1)
    data = urllib.parse.urlencode({'csrfmiddlewaretoken': token, 'username': user, 'password': password}).encode()
    request = urllib.request.Request(f'{TARGET}/ingresar/', data=data, headers={'Referer': f'{TARGET}/ingresar/'})
    response = opener.open(request, timeout=60)
    final = response.geturl()
    if '/ingresar/' in final or '/cuenta/clave/' in final:
        raise SystemExit(f'No se pudo ingresar como {name}: terminó en {final}')
    cookies = '; '.join(f'{c.name}={c.value}' for c in jar)
    log(f'Sesión iniciada como {name} ({len(list(jar))} cookies), página final {urllib.parse.urlsplit(final).path}')
    return cookies


def phase(name, out):
    zap('core/action/newSession', name=str(out / f'sesion_{name}'), overwrite='true')
    for rule in zap('replacer/view/rules')['rules']:
        zap('replacer/action/removeRule', description=rule['description'])
    for regex in EXCLUDE:
        zap('spider/action/excludeFromScan', regex=regex)
        zap('ascan/action/excludeFromScan', regex=regex)
    if name != 'anonimo':
        cookie = login(name)
        zap('replacer/action/addRule', description=f'cookie-{name}', enabled='true', matchType='REQ_HEADER',
            matchRegex='false', matchString='Cookie', replacement=cookie, initiators='')
    zap('core/action/accessUrl', url=f'{TARGET}/', followRedirects='true')
    zap('spider/action/setOptionMaxDuration', Integer='5')
    scan = zap('spider/action/scan', url=f'{TARGET}/', recurse='true')['scan']
    wait('spider/view/status', scan, f'[{name}] exploración')
    urls = zap('core/view/urls', baseurl=TARGET)['urls']
    log(f'[{name}] direcciones encontradas: {len(urls)}')
    wait_passive()
    zap('ascan/action/setOptionMaxScanDurationInMins', Integer=str(SCAN_MINUTES[name]))
    zap('ascan/action/setOptionMaxRuleDurationInMins', Integer='4')
    zap('ascan/action/setOptionThreadPerHost', Integer='4')
    scan = zap('ascan/action/scan', url=f'{TARGET}/', recurse='true', inScopeOnly='false')['scan']
    wait('ascan/view/status', scan, f'[{name}] análisis activo')
    progress = zap('ascan/view/scanProgress', scanId=scan)
    (out / f'reglas_{name}.json').write_text(json.dumps(progress, ensure_ascii=False, indent=1), encoding='utf-8')
    wait_passive()
    alerts = zap('core/view/alerts', baseurl=TARGET, start='0', count='5000')['alerts']
    (out / f'alertas_{name}.json').write_text(json.dumps(alerts, ensure_ascii=False, indent=1), encoding='utf-8')
    (out / f'urls_{name}.json').write_text(json.dumps(urls, ensure_ascii=False, indent=1), encoding='utf-8')
    zap('reports/action/generate', title=f'Prototipo Pluxee: {name}', template='traditional-html',
        reportDir=str(out), reportFileName=f'reporte_zap_{name}', sites=TARGET)
    summary = {}
    for alert in alerts:
        summary.setdefault((alert['risk'], alert['alert']), set()).add(alert['url'])
    log(f'[{name}] alertas: {len(alerts)}')
    for (risk, title), where in sorted(summary.items()):
        log(f'   {risk:13} {title} ({len(where)} URL)')


def main():
    if len(sys.argv) < 2 or not KEY:
        raise SystemExit(__doc__)
    label = sys.argv[1]
    phases = sys.argv[2:] or ['anonimo', 'beneficiario', 'administrador']
    out = ROOT / '.evidencias' / 'zap' / label
    out.mkdir(parents=True, exist_ok=True)
    log('ZAP ' + zap('core/view/version')['version'])
    for name in phases:
        phase(name, out)
    log('Terminado.')


if __name__ == '__main__':
    main()
