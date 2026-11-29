r"""Recorridos de autenticación (AU01-AU13) y de autorización (AZ01-AZ10) contra el prototipo en ejecución.

Reproduce los casos de las Pruebas 5 y 6 del informe con Waitress, SQLite nueva y datos ficticios.
Uso: .venv\Scripts\python.exe scripts\recorridos_acceso.py
La base desechable queda en .runtime/ y el registro en .evidencias/ (Git ignora ambas carpetas).
Termina con código 1 si algún caso no obtiene el resultado esperado.
"""
import json
import re
import subprocess
import sys
import time
import uuid
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.request import HTTPCookieProcessor, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parent))
import recorridos_sistema as base  # noqa: E402 - reutiliza el cliente HTTP y la preparación de la Prueba 3

PORT = 8769
base.BASE = BASE = f'http://127.0.0.1:{PORT}'
DB = base.ROOT / '.runtime' / f'acceso_{base.STAMP}.sqlite3'
ENV = dict(base.ENV, PLUXEE_DB=str(DB), PROTOTYPE_PORT=str(PORT))
base.ENV = ENV
OUTPUT = base.ROOT / '.evidencias' / f'recorridos_acceso_{base.STAMP}.json'
COOKIE = 'pluxee_academico_session'
LOG, RESULTS = [], {}
NUEVA = 'PortalSeguro49!'


def out(text=''):
    print(text, flush=True)
    LOG.append(text)


def caso(code, title):
    out('')
    out(f'{code} {title}')
    RESULTS[code] = True
    caso.actual = code


def check(text, observed, expected):
    ok = observed == expected
    RESULTS[caso.actual] &= ok
    out(f'  {text} -> {observed}' + ('' if ok else f'   [NO CUMPLE: se esperaba {expected}]'))


class Client(base.Client):
    def copia(self):
        """Otro cliente con la misma cookie de sesión, como si alguien la hubiera copiado."""
        other = Client()
        other.jar = CookieJar()
        for cookie in self.jar:
            other.jar.set_cookie(cookie)
        other.opener = build_opener(HTTPCookieProcessor(other.jar), base.NoRedirect())
        return other

    def sesion(self):
        return next((c.value for c in self.jar if c.name == COOKIE), None)

    def try_login(self, username, password, **extra):
        return self.post('/ingresar/', {'username': username, 'password': password, **extra})

    def post_as(self, path, data, form_page):
        return self.post(path, data, form_page=form_page)


def errors(html):
    found = re.findall(r'<(?:ul|div|p|span|li)[^>]*class="[^"]*error[^"]*"[^>]*>(.*?)</(?:ul|div|p|span|li)>',
                       html.decode('utf-8'), re.S)
    return ' | '.join(re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', x)).strip() for x in found)


def shell(code):
    return json.loads(base.django_shell('import json; from django.contrib.auth import get_user_model; '
                                        'from beneficios.models import *; U=get_user_model(); ' + code))


def start(**env):
    process = subprocess.Popen([base.PY, 'servidor.py'], cwd=base.ROOT, env={**ENV, **env}, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    for _ in range(150):
        try:
            if Client().get('/ingresar/')[0] == 200:
                return process
        except OSError:
            time.sleep(0.2)
    raise RuntimeError('El servidor no respondió.')


def stop(process):
    process.terminate()
    process.wait(timeout=10)


def register(username, password=NUEVA, **extra):
    c = Client()
    s, h, html = c.post('/crear-usuario/', {'username': username, 'first_name': 'Prueba', 'last_name': 'Acceso',
                                            'password1': password, 'password2': password, 'pin': '4826', **extra})
    return s, h, html


def logged(username, password):
    c = Client()
    c.login(username, password)
    return c


def autenticacion(info):
    ben, adm = ('beneficiario', info['b']), ('administrador', info['a'])
    saldo = f'/api/cuentas/{info["account"]}/saldo/'

    caso('AU01', 'Ingreso correcto y sesión nueva')
    c = Client()
    c.get('/ingresar/')
    before = c.sesion()
    s, h, _ = c.try_login(*ben)
    check('POST /ingresar/ con credenciales correctas', f'HTTP {s} a {h.get("Location")}', 'HTTP 302 a /')
    raw = h.get('Set-Cookie', '')
    s2, headers, _ = logged(*ben).get('/')
    check('Página de inicio con la sesión', f'HTTP {s2}', 'HTTP 200')
    attrs = next((x for x in all_cookies(ben) if x.startswith(COOKIE)), raw)
    check('Cookie de sesión HttpOnly y SameSite=Lax', 'HttpOnly' in attrs and 'SameSite=Lax' in attrs, True)
    check('El identificador de sesión es nuevo', c.sesion() not in (None, before), True)
    fixed = Client()
    fixed.get('/ingresar/')
    planted = 'a' * 32
    fixed.opener.addheaders = [('Cookie', f'{COOKIE}={planted}')]
    s, h, _ = fixed.try_login(*ben)
    check('Identificador impuesto antes del ingreso (fijación) se conserva', fixed.sesion() == planted, False)
    check('GET saldo con el identificador impuesto', f'HTTP {with_cookie(planted, saldo)}', 'HTTP 401')

    caso('AU02', 'Credenciales incorrectas con mensaje único')
    x1, x2 = Client(), Client()
    s1, _, h1 = x1.try_login(ben[0], 'Incorrecta!123')
    s2, _, h2 = x2.try_login('cuenta.inexistente', 'Incorrecta!123')
    check('Contraseña incorrecta', f'HTTP {s1}, sesión: {x1.get("/")[0] == 200}', 'HTTP 200, sesión: False')
    check('Usuario inexistente', f'HTTP {s2}, sesión: {x2.get("/")[0] == 200}', 'HTTP 200, sesión: False')
    msg = 'No fue posible ingresar con esas credenciales'.encode()
    check('Ambos muestran el mismo mensaje', msg in h1 and msg in h2 and errors(h1) == errors(h2), True)

    times = {}
    for label, user in (('existente', ben[0]), ('inexistente', 'cuenta.inexistente')):
        samples = []
        for _ in range(4):
            x = Client()
            token = x.csrf('/ingresar/')
            started = time.perf_counter()
            x.request('POST', '/ingresar/', {'username': user, 'password': 'Incorrecta!123', 'csrfmiddlewaretoken': token})
            samples.append((time.perf_counter() - started) * 1000)
        times[label] = sorted(samples)[:3][1]
        shell(f"LoginThrottle.objects.all().delete(); print('0')")
    out(f'  Tiempo de respuesta (mediana): usuario existente {times["existente"]:.0f} ms | inexistente {times["inexistente"]:.0f} ms')
    check('Diferencia menor a 100 ms', abs(times['existente'] - times['inexistente']) < 100, True)

    caso('AU03', 'Entradas inválidas o maliciosas')
    for label, data in (('usuario vacío', ('', 'x')), ("usuario ' OR 1=1 --", ("' OR 1=1 --", 'x')),
                        ('usuario de 151 caracteres', ('a' * 151, 'x')), ('contraseña de 129 caracteres', (ben[0], 'x' * 129))):
        x = Client()
        s, _, _ = x.try_login(*data)
        check(f'POST /ingresar/ con {label}', f'HTTP {s}, sesión: {x.get("/")[0] == 200}', 'HTTP 200, sesión: False')
    s, h, _ = Client().try_login(*ben, next='https://example.invalid/recibir')
    check('Redirección a un sitio externo después del ingreso', h.get('Location'), '/')

    caso('AU04', 'Bloqueo por intentos fallidos')
    check('Registro de la cuenta de prueba', f"HTTP {register('bloqueo.demo')[0]}", 'HTTP 302')
    check('Ingreso antes de los intentos', f"HTTP {Client().try_login('bloqueo.demo', NUEVA)[0]}", 'HTTP 302')
    for n in range(1, 6):
        s, _, _ = Client().try_login('bloqueo.demo', 'Incorrecta!123')
    out(f'  5 intentos con contraseña incorrecta -> HTTP {s}')
    s, _, h = Client().try_login('bloqueo.demo', NUEVA)
    check('Sexto intento con la contraseña CORRECTA', 'rechazado' if s == 200 and msg in h else f'HTTP {s}', 'rechazado')
    minutes = shell("from django.utils import timezone as t; x=LoginThrottle.objects.filter(blocked_until__isnull=False).first();"
                    "print(json.dumps(round((x.blocked_until-t.now()).total_seconds()/60) if x else 0))")
    check('Duración del bloqueo (minutos)', minutes, 15)

    caso('AU05', 'Política de contraseñas en el registro')
    for i, (label, value) in enumerate((('corta (8 caracteres)', 'Corta#26'), ('solo números', '8362947105826391'),
                                        ('sin número ni símbolo', 'SoloLetrasLargasAqui'), ('sin símbolo', 'LetrasYNumeros2026'),
                                        ('igual al usuario', 'politica.demo5#1'))):
        name = 'politica.demo5#1'.split('#')[0] if i == 4 else f'politica.demo{i}'
        s, _, _ = register(name, value)
        check(f'Contraseña {label}', 'rechazada' if s == 200 else f'HTTP {s}', 'rechazada')
    s, h, _ = register('politica.ok', NUEVA)
    check('Contraseña de 15 caracteres con letras, número y símbolo', 'aceptada' if s == 302 else f'HTTP {s}', 'aceptada')
    stored = shell("u=U.objects.get(username='politica.ok'); print(json.dumps(u.password.split('$')[0]))")
    check('Formato guardado', stored, 'pbkdf2_sha256')

    caso('AU06', 'Contraseña temporal asignada por administración')
    uid = shell("print(json.dumps(U.objects.get(username='politica.ok').pk))")
    old = logged('politica.ok', NUEVA)
    admin = logged(*adm)
    temp = 'Temporal#2026x'
    s, _, _ = admin.post(f'/seguimiento/usuarios/{uid}/', {'action': 'password', 'password-password1': temp, 'password-password2': temp})
    check('Administrador asigna la contraseña temporal', f'HTTP {s}', 'HTTP 302')
    check('La sesión anterior del usuario', f'HTTP {old.get("/api/consultas/estado/")[0]}', 'HTTP 401')
    c = Client()
    s, h, _ = c.try_login('politica.ok', temp)
    check('Ingreso con la contraseña temporal', f'HTTP {s} a {h.get("Location")}', 'HTTP 302 a /cuenta/clave/')
    s, h, _ = c.get('/pagar/')
    check('Intento de usar Pagar sin cambiarla', f'HTTP {s} a {h.get("Location")}', 'HTTP 302 a /cuenta/clave/')
    change = lambda o, n: c.post('/cuenta/clave/', {'old_password': o, 'new_password1': n, 'new_password2': n})[0]  # noqa: E731
    check('Cambio por la misma contraseña temporal', 'rechazado' if change(temp, temp) == 200 else 'aceptado', 'rechazado')
    check('Cambio con la contraseña actual equivocada', 'rechazado' if change('Otra#2026xyz', 'Definitiva#2027y') == 200 else 'aceptado', 'rechazado')
    check('Cambio por una contraseña nueva y segura', 'aceptado' if change(temp, 'Definitiva#2027y') == 302 else 'rechazado', 'aceptado')
    check('Inicio después del cambio', f'HTTP {c.get("/")[0]}', 'HTTP 200')

    caso('AU07', 'Cambio de contraseña y cierre de las otras sesiones')
    a, b = logged('politica.ok', 'Definitiva#2027y'), logged('politica.ok', 'Definitiva#2027y')
    s, _, _ = a.post('/cuenta/clave/', {'old_password': 'Definitiva#2027y', 'new_password1': 'Renovada#2028z', 'new_password2': 'Renovada#2028z'})
    check('Cambio de contraseña en la sesión A', f'HTTP {s}', 'HTTP 302')
    check('Sesión A después del cambio', f'HTTP {a.get("/")[0]}', 'HTTP 200')
    check('Sesión B después del cambio', f'HTTP {b.get("/api/consultas/estado/")[0]}', 'HTTP 401')
    b = logged('politica.ok', 'Renovada#2028z')
    s, _, _ = a.post('/cuenta/sesiones/cerrar-otras/', {}, form_page='/cuenta/sesiones/')
    check('«Cerrar otras sesiones» desde la sesión A', f'HTTP {s}', 'HTTP 302')
    check('Sesión B después de «Cerrar otras sesiones»', f'HTTP {b.get("/api/consultas/estado/")[0]}', 'HTTP 401')

    caso('AU08', 'Cuenta desactivada')
    c = logged('politica.ok', 'Renovada#2028z')
    s, _, _ = admin.post(f'/seguimiento/usuarios/{uid}/', {'action': 'state', 'state-state': 'inactive', 'confirm_deactivation': '1'})
    check('Administrador desactiva la cuenta', f'HTTP {s}', 'HTTP 302')
    check('Sesión que estaba abierta', f'HTTP {c.get("/api/consultas/estado/")[0]}', 'HTTP 401')
    s, _, h = Client().try_login('politica.ok', 'Renovada#2028z')
    check('Nuevo ingreso con la contraseña correcta', 'rechazado' if s == 200 and msg in h else f'HTTP {s}', 'rechazado')

    caso('AU09', 'Cierre de sesión')
    c = logged(*ben)
    copy = c.copia()
    check('Copia de la cookie antes del cierre', f'HTTP {copy.get(saldo)[0]}', 'HTTP 200')
    check('GET /salir/ (no permitido)', f'HTTP {c.get("/salir/")[0]}', 'HTTP 405')
    s, h, _ = c.post('/salir/', {}, form_page='/')
    check('POST /salir/', f'HTTP {s} a {h.get("Location")}', 'HTTP 302 a /ingresar/')
    check('Cookie anterior reutilizada en otro navegador', f'HTTP {copy.get(saldo)[0]}', 'HTTP 401')
    s, h, _ = logged(*ben).get('/')
    check('Cache-Control de las páginas privadas', h.get('Cache-Control'), 'no-store, private')

    caso('AU10', 'Protección CSRF')
    s, _, _ = Client().request('POST', '/ingresar/', {'username': ben[0], 'password': ben[1]})
    check('POST /ingresar/ sin token', f'HTTP {s}', 'HTTP 403')
    c = logged(*ben)
    check('POST /salir/ sin token', f'HTTP {c.request("POST", "/salir/", {})[0]}', 'HTTP 403')
    check('POST /cuenta/clave/ sin token', f'HTTP {c.request("POST", "/cuenta/clave/", {})[0]}', 'HTTP 403')

    caso('AU11', 'Clave dinámica que autoriza un pago')
    c, other = logged(*ben), logged(*ben)
    _, _, html = c.post('/pagar/clave-dinamica/', {'clave-pin': '4826'}, form_page='/pagar/')
    code = dynamic_code(html)
    check('Clave generada con el PIN', f'{len(code)} dígitos', '4 dígitos')
    left = shell("from django.utils import timezone as t; "
                 "print(json.dumps(round((DemoCard.objects.get(account__user__username='beneficiario').dynamic_expires_at-t.now()).total_seconds()/60)))")
    check('Vigencia (minutos)', left, 90)
    pay = lambda x, value: x.post('/pagar/', {'method': 'dynamic', 'merchant': info['merchant'], 'amount': '1000',  # noqa: E731
                                              'dynamic_code': value, 'idempotency_key': str(uuid.uuid4())})[0]
    check('Pago con una clave equivocada', f'HTTP {pay(c, f"{(int(code) + 1) % 10000:04d}")}', 'HTTP 400')
    check('Pago con la clave desde otra sesión', f'HTTP {pay(other, code)}', 'HTTP 400')
    check('Pago con la clave en la sesión que la generó', f'HTTP {pay(c, code)}', 'HTTP 302')
    check('Segundo pago con la misma clave', f'HTTP {pay(c, code)}', 'HTTP 400')


def dynamic_code(html):
    text = re.sub(r'<[^>]+>', ' ', html.decode('utf-8'))
    return re.search(r'Clave dinámica\s+((?:\d\s*){4})\s+Vence', text).group(1).replace(' ', '').strip()


def all_cookies(credentials):
    """Encabezados Set-Cookie completos del ingreso (urllib conserva solo el último en un diccionario)."""
    from http.client import HTTPConnection
    from urllib.parse import urlencode
    conn = HTTPConnection('127.0.0.1', PORT, timeout=30)
    conn.request('GET', '/ingresar/')
    r = conn.getresponse()
    csrf = r.headers.get('Set-Cookie').split(';')[0]
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', r.read().decode('utf-8')).group(1)
    body = urlencode({'username': credentials[0], 'password': credentials[1], 'csrfmiddlewaretoken': token})
    conn.request('POST', '/ingresar/', body, {'Content-Type': 'application/x-www-form-urlencoded', 'Cookie': csrf, 'Origin': BASE})
    r = conn.getresponse()
    r.read()
    conn.close()
    return r.headers.get_all('Set-Cookie') or []


def with_cookie(value, path):
    from http.client import HTTPConnection
    conn = HTTPConnection('127.0.0.1', PORT, timeout=30)
    conn.request('GET', path, headers={'Cookie': f'{COOKIE}={value}'})
    status = conn.getresponse().status
    conn.close()
    return status


def vencimiento(info):
    ben = ('beneficiario', info['b'])
    saldo = f'/api/cuentas/{info["account"]}/saldo/'
    limits = shell("from beneficios.parameters import current; from django.conf import settings as s; "
                   "print(json.dumps([current().session_idle_minutes, s.SESSION_MAX_SECONDS//3600]))")

    caso('AU12', 'Vencimiento por inactividad')
    check('Límite configurado (minutos)', limits[0], 15)
    server = start(SESSION_IDLE_SECONDS='4')
    try:
        c = logged(*ben)
        copy = c.copia()
        check('Consulta con la sesión activa', f'HTTP {c.get(saldo)[0]}', 'HTTP 200')
        check('Copia de la cookie con la sesión activa', f'HTTP {copy.get(saldo)[0]}', 'HTTP 200')
        time.sleep(5)
        s, _, b = c.get(saldo)
        check('Consulta tras superar el límite (reducido a 4 s)', f'HTTP {s}, {json.loads(b)["status"]}', 'HTTP 401, expired')
        check('Cookie vencida reutilizada', f'HTTP {copy.get(saldo)[0]}', 'HTTP 401')
        c = logged(*ben)
        for _ in range(3):
            time.sleep(1.8)
            c.get('/api/sesion/actividad/')
        check('Revisar el reloj no renueva la sesión', f'HTTP {c.get(saldo)[0]}', 'HTTP 401')
    finally:
        stop(server)

    caso('AU13', 'Duración máxima de la sesión')
    check('Límite configurado (horas)', limits[1], 8)
    server = start(SESSION_MAX_SECONDS='5')
    try:
        c = logged(*ben)
        for _ in range(3):
            time.sleep(1)
            s = c.get(saldo)[0]
        check('Consultas continuas antes del límite', f'HTTP {s}', 'HTTP 200')
        time.sleep(3)
        check('Consulta tras la duración máxima (reducida a 5 s)', f'HTTP {c.get(saldo)[0]}', 'HTTP 401')
    finally:
        stop(server)


def autorizacion(info):
    ben, adm = ('beneficiario', info['b']), ('administrador', info['a'])
    other = shell("a=BenefitAccount.objects.get(user__username='beneficiario2'); print(json.dumps([a.pk, a.user_id]))")
    saldo, movs = f'/api/cuentas/{info["account"]}/saldo/', f'/api/cuentas/{info["account"]}/movimientos/'
    own_pages = ['/', '/saldo/', '/movimientos/', '/comercios/', '/pagar/', '/perfil/', '/tarjeta/', '/ayuda/', '/reportes/',
                 '/notificaciones/', '/cuenta/clave/', '/cuenta/actividad/', '/cuenta/sesiones/', '/cuenta/apariencia/']
    admin_pages = ['/seguimiento/', '/seguimiento/bitacora/', '/seguimiento/parametros/', '/seguimiento/comercios/',
                   '/seguimiento/comercios/crear/', f'/seguimiento/comercios/{info["merchant"]}/', '/seguimiento/informes/',
                   '/seguimiento/informes/csv/', '/seguimiento/movimientos/hoy/', '/seguimiento/usuarios/',
                   '/seguimiento/usuarios/crear/', f'/seguimiento/usuarios/{other[1]}/', '/seguimiento/exportar/',
                   '/seguimiento/reportes/']
    api = [saldo, movs, '/api/consultas/estado/', '/api/movimientos/1/detalle/']

    caso('AZ01', 'Visitante sin sesión')
    pages = [Client().get(p) for p in own_pages + admin_pages]
    to_login = sum(1 for s, h, _ in pages if s == 302 and h.get('Location', '').startswith('/ingresar/'))
    check('Páginas protegidas que redirigen al ingreso', f'{to_login} de {len(pages)}', f'{len(pages)} de {len(pages)}')
    codes = [Client().get(p)[0] for p in api]
    check('Servicios de datos que responden HTTP 401', f'{codes.count(401)} de {len(api)}', f'{len(api)} de {len(api)}')

    caso('AZ02', 'Beneficiario en las páginas de administración')
    b = logged(*ben)
    codes = [b.get(p)[0] for p in admin_pages]
    check('Páginas de administración que responden HTTP 403', f'{codes.count(403)} de {len(codes)}', f'{len(codes)} de {len(codes)}')
    codes = [b.get(p)[0] for p in own_pages]
    check('Páginas propias que responden HTTP 200', f'{codes.count(200)} de {len(codes)}', f'{len(codes)} de {len(codes)}')

    caso('AZ03', 'Beneficiario intenta operaciones administrativas')
    state = ("print(json.dumps([ServiceState.objects.get(code='balance').available, U.objects.get(username='beneficiario2').password, "
             "Merchant.objects.count(), Movement.objects.count(), SystemParameters.objects.count(), U.objects.count()]))")
    before = shell(state)
    x = other[1]
    for label, path, data in (
            ('Interrumpir el servicio de saldo', '/seguimiento/servicios/', {'service': 'balance', 'state': 'unavailable'}),
            ('Cambiar la contraseña de otro usuario', f'/seguimiento/usuarios/{x}/',
             {'action': 'password', 'password-password1': 'Temporal#2026x', 'password-password2': 'Temporal#2026x'}),
            ('Abonar dinero a una cuenta', f'/seguimiento/usuarios/{info["uid"]}/',
             {'action': 'credit', 'credit-amount': '50000', 'credit-reference': str(uuid.uuid4())}),
            ('Cambiar los parámetros del sistema', '/seguimiento/parametros/', {'login_max_attempts': '10'}),
            ('Crear un usuario', '/seguimiento/usuarios/crear/', {'username': 'intruso.demo'}),
            ('Crear un comercio', '/seguimiento/comercios/crear/', {'name': 'Comercio Intruso'})):
        check(f'POST {label}', f'HTTP {b.post(path, data, form_page="/perfil/")[0]}', 'HTTP 403')
    check('Los datos no cambiaron', shell(state) == before, True)

    caso('AZ04', 'Acceso a la cuenta de otro beneficiario')
    for label, path in (('Saldo ajeno', f'/api/cuentas/{other[0]}/saldo/'), ('Movimientos ajenos', f'/api/cuentas/{other[0]}/movimientos/'),
                        ('Cuenta inexistente', '/api/cuentas/999999/saldo/')):
        s, _, body = b.get(path)
        check(f'GET {label} cambiando el identificador', f'HTTP {s}, con datos: {"data" in json.loads(body)}', 'HTTP 403, con datos: False')
    foreign = shell(f"print(json.dumps(Movement.objects.filter(account_id={other[0]}).first().pk))")
    s = b.get(f'/api/movimientos/{foreign}/detalle/')[0]
    check('GET Detalle de un movimiento ajeno', 'rechazado' if s in (403, 404) else f'HTTP {s}', 'rechazado')

    caso('AZ05', 'Comprobantes, reportes y notificaciones ajenos')
    key = str(uuid.uuid4())
    _, h, _ = b.post('/pagar/', {'payment_step': 'review', 'method': 'qr', 'merchant': info['merchant'], 'amount': '2500',
                                 'qr_code': info['code'].lower(), 'pin': '4826', 'idempotency_key': key})
    token = re.search(rb'name="review_token" value="([^"]+)"', b.get(h['Location'])[2]).group(1).decode()
    _, h, _ = b.request('POST', '/pagar/', {'payment_step': 'confirm', 'review_token': token, 'csrfmiddlewaretoken': b.csrf(h['Location'])})
    receipt = h['Location']
    b2 = logged('beneficiario2', info['b'])
    check('Titular abre su comprobante', f'HTTP {b.get(receipt)[0]}', 'HTTP 200')
    check('Otro beneficiario abre el mismo comprobante', f'HTTP {b2.get(receipt)[0]}', 'HTTP 404')
    check('Otro beneficiario descarga el PDF', f'HTTP {b2.get(receipt + "pdf/")[0]}', 'HTTP 404')
    text = 'Consulta de prueba del control de acceso'
    b.post('/reportes/', {'category': 'balance', 'description': text})
    check('Reporte propio visible para el titular', text.encode() in b.get('/reportes/')[2], True)
    check('Reporte visible para otro beneficiario', text.encode() in b2.get('/reportes/')[2], False)
    note = shell(f"n=Notification.objects.filter(user_id={info['uid']}).first() if 'Notification' in globals() else None; "
                 "print(json.dumps(n.pk if n else None))")
    if note is not None:
        check('Otro beneficiario marca como leída la notificación', f'HTTP {b2.post(f"/notificaciones/{note}/leer/", {}, form_page="/perfil/")[0]}', 'HTTP 404')

    caso('AZ06', 'Escalación de privilegios con campos agregados')
    roles = "print(json.dumps([u.is_staff or u.is_superuser for u in U.objects.filter(username__in=['{0}'])]))"
    register('escalacion.demo', is_staff='1', is_superuser='on', role='admin')
    check('Registro con is_staff=1: queda como administrador', shell(roles.format('escalacion.demo')), [False])
    b.post('/perfil/', {'first_name': 'Camila', 'last_name': 'Rojas', 'is_staff': '1', 'is_superuser': '1', 'username': 'administrador'})
    check('Perfil con is_staff=1: queda como administrador', shell(roles.format('beneficiario')), [False])
    check('GET /seguimiento/ después del intento', f'HTTP {b.get("/seguimiento/")[0]}', 'HTTP 403')

    caso('AZ07', 'Pago con la cuenta de otro usuario')
    count = f"print(json.dumps([Movement.objects.filter(account_id={other[0]}).count(), Payment.objects.filter(account_id={info['account']}).count()]))"
    before = shell(count)
    key = str(uuid.uuid4())
    _, h, _ = b.post('/pagar/', {'payment_step': 'review', 'method': 'qr', 'merchant': info['merchant'], 'amount': '1000',
                                 'qr_code': info['code'].lower(), 'pin': '4826', 'idempotency_key': key,
                                 'account': other[0], 'account_id': other[0], 'user': other[1], 'user_id': other[1]})
    token = re.search(rb'name="review_token" value="([^"]+)"', b.get(h['Location'])[2]).group(1).decode()
    b.request('POST', '/pagar/', {'payment_step': 'confirm', 'review_token': token, 'account': other[0], 'user': other[1],
                                  'csrfmiddlewaretoken': b.csrf(h['Location'])})
    after = shell(count)
    check('Cargos nuevos en la cuenta ajena', after[0] - before[0], 0)
    check('Pagos nuevos en la cuenta propia', after[1] - before[1], 1)

    caso('AZ08', 'Segregación: administrador en funciones del beneficiario')
    a = logged(*adm)
    codes = [a.get(p)[0] for p in admin_pages]
    check('Páginas de administración que responden HTTP 200', f'{codes.count(200)} de {len(codes)}', f'{len(codes)} de {len(codes)}')
    check('GET saldo de un beneficiario', f'HTTP {a.get(saldo)[0]}', 'HTTP 403')
    check('GET movimientos de un beneficiario', f'HTTP {a.get(movs)[0]}', 'HTTP 403')
    for path in ('/', '/pagar/', '/tarjeta/', '/comercios/', '/perfil/'):
        s, h, _ = a.get(path)
        check(f'GET {path}', f'HTTP {s} a {h.get("Location")}', 'HTTP 302 a /seguimiento/')
    before = shell("print(json.dumps(Payment.objects.count()))")
    a.post('/pagar/', {'payment_step': 'review', 'method': 'qr', 'merchant': info['merchant'], 'amount': '1000',
                       'qr_code': info['code'].lower(), 'pin': '4826', 'idempotency_key': str(uuid.uuid4())}, form_page='/seguimiento/usuarios/crear/')
    check('Pagos creados por el administrador', shell("print(json.dumps(Payment.objects.count()))") - before, 0)

    caso('AZ09', 'Segregación: el administrador no gestiona cuentas administrativas')
    aid = shell("print(json.dumps(U.objects.get(username='administrador').pk))")
    second = shell("u=U.objects.create_user(username='administrador.dos', is_staff=True); print(json.dumps(u.pk))")
    check('GET su propia ficha de usuario', f'HTTP {a.get(f"/seguimiento/usuarios/{aid}/")[0]}', 'HTTP 404')
    check('GET ficha de otro administrador', f'HTTP {a.get(f"/seguimiento/usuarios/{second}/")[0]}', 'HTTP 404')
    s = a.post(f'/seguimiento/usuarios/{second}/', {'action': 'state', 'state-state': 'inactive', 'confirm_deactivation': '1'},
               form_page='/seguimiento/usuarios/crear/')[0]
    check('POST desactivar a otro administrador', f'HTTP {s}', 'HTTP 404')
    s = a.post(f'/seguimiento/usuarios/{other[1]}/', {'action': 'is_staff', 'is_staff': '1'})[0]
    check('POST convertir a un beneficiario en administrador', shell(roles.format('beneficiario2')), [False])

    caso('AZ10', 'Registro de los intentos en la bitácora')
    denied = shell(f"print(json.dumps(AuditEvent.objects.filter(event_type='access', outcome='denied', actor_id={info['uid']}).count()))")
    out(f'  Accesos denegados del beneficiario en la bitácora -> {denied}')
    check('Quedaron registrados al menos los 20 intentos sobre administración', denied >= 20, True)
    check('La bitácora es visible para el administrador', f'HTTP {a.get("/seguimiento/bitacora/?outcome=denied")[0]}', 'HTTP 200')
    check('La bitácora es visible para el beneficiario', f'HTTP {b.get("/seguimiento/bitacora/")[0]}', 'HTTP 403')


def main():
    subprocess.run([base.PY, 'manage.py', 'migrate', '--noinput', '--verbosity', '0'], cwd=base.ROOT, env=ENV, check=True)
    subprocess.run([base.PY, 'manage.py', 'preparar_demo'], cwd=base.ROOT, env=ENV, check=True, capture_output=True)
    info = shell("from beneficios.demo_credentials import ADMIN_PASSWORD as a, BENEFICIARY_PASSWORD as b; "
                 "acc=BenefitAccount.objects.get(user__username='beneficiario'); m=Merchant.objects.filter(active=True).order_by('pk').first(); "
                 "print(json.dumps({'account': acc.pk, 'uid': acc.user_id, 'merchant': m.pk, 'code': m.code, 'a': a, 'b': b}))")
    out(f'Servidor Waitress en {BASE} | base SQLite nueva | datos ficticios de preparar_demo')
    server = start()
    try:
        autenticacion(info)
        stop(server)
        vencimiento(info)
        server = start()
        autorizacion(info)
    finally:
        stop(server)
    out('')
    ok = [code for code, passed in RESULTS.items() if passed]
    au = [c for c in RESULTS if c.startswith('AU')]
    az = [c for c in RESULTS if c.startswith('AZ')]
    out(f'Autenticación: {sum(RESULTS[c] for c in au)} de {len(au)} casos aprobados.')
    out(f'Autorización: {sum(RESULTS[c] for c in az)} de {len(az)} casos aprobados.')
    OUTPUT.parent.mkdir(exist_ok=True)
    OUTPUT.write_text(json.dumps({'log': LOG, 'resultados': RESULTS}, ensure_ascii=False, indent=2), encoding='utf-8')
    return 0 if len(ok) == len(RESULTS) else 1


if __name__ == '__main__':
    raise SystemExit(main())
