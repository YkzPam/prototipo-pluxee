"""Pruebas unitarias: cada clase revisa una función o componente aislado del prototipo.

Las clases SimpleTestCase no usan la base de datos. Las clases TestCase usan una base de datos
temporal solo porque la función revisada lee una tabla (parámetros, bloqueo de ingreso, estado de servicios).
"""
import uuid
from datetime import date
from types import SimpleNamespace

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import DataError
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from beneficios import parameters
from beneficios.balance_snapshot import last_confirmed_balance, remember_balance, snapshot_key
from beneficios.charts import _n, _nice_max, bar_chart, sparkline
from beneficios.context_processors import SECTION_BY_VIEW, greeting
from beneficios.csv_export import safe_csv_text
from beneficios.forms import LoginForm, MovementFilterForm
from beneficios.forms_extra import DynamicCodeForm
from beneficios.models import Movement, ServiceState, SystemParameters
from beneficios.policies import SessionPolicy, session_return_path
from beneficios.receipt_pdf import receipt_pdf
from beneficios.security import clear_login_failures, login_blocked, login_failed, throttle_keys
from beneficios.services import MockDataServiceAdapter, SourceUnavailable
from beneficios.templatetags.merchant_visuals import merchant_cover, merchant_slug
from beneficios.templatetags.moneda import clp
from beneficios.validators import DANGEROUS_CHARACTERS, PasswordCompositionValidator, reject_dangerous_characters


class ValidadorCaracteresPeligrososTests(SimpleTestCase):
    """OWASP A03 (inyección): todo carácter peligroso de la pauta termina en rechazo del dato."""

    def test_rechaza_cada_caracter_de_la_pauta_y_el_nulo(self):
        for character in '<>"\'%()&+\\\x00':
            with self.subTest(caracter=repr(character)):
                with self.assertRaises(ValidationError) as error:
                    reject_dangerous_characters(f'texto{character}final')
                self.assertEqual(error.exception.code, 'dangerous_characters')

    def test_la_lista_contiene_exactamente_los_caracteres_de_la_pauta(self):
        self.assertEqual(DANGEROUS_CHARACTERS, frozenset('<>"\'%()&+\\\x00'))

    def test_acepta_texto_normal_con_tildes_numeros_y_guiones(self):
        for value in ('Compra en Panadería Ñuñoa', 'Local 12-B', 'pago: 4.500 pesos', ''):
            with self.subTest(valor=value):
                self.assertIsNone(reject_dangerous_characters(value))


class ValidadorComposicionContrasenaTests(SimpleTestCase):
    """Política de contraseñas: letras, números y al menos un símbolo."""

    validator = PasswordCompositionValidator()

    def test_acepta_contrasena_con_letras_numeros_y_simbolo(self):
        for password in ('Prototipo2026!', 'clave#segura9', 'Ñandú_2026'):
            with self.subTest(contrasena=password):
                self.assertIsNone(self.validator.validate(password))

    def test_rechaza_contrasenas_incompletas(self):
        for password in ('SoloLetras', '1234567890', 'Letras123', '!!!???###', 'Clave 2026'):
            with self.subTest(contrasena=password):
                with self.assertRaises(ValidationError) as error:
                    self.validator.validate(password)
                self.assertEqual(error.exception.code, 'password_composition')

    def test_texto_de_ayuda(self):
        self.assertIn('símbolo', self.validator.get_help_text())


class FormularioIngresoTests(SimpleTestCase):
    """Validación del formulario de inicio de sesión antes de consultar credenciales."""

    def test_usuario_valido(self):
        form = LoginForm({'username': 'beneficiario', 'password': 'x'})
        self.assertTrue(form.is_valid())

    def test_usuario_con_largo_o_caracteres_invalidos(self):
        for username in ('ab', 'a' * 151, 'usuario<script>', "admin' OR '1'='1", 'con espacio'):
            with self.subTest(usuario=username):
                self.assertFalse(LoginForm({'username': username, 'password': 'x'}).is_valid())

    def test_contrasena_se_muestra_oculta_y_no_se_devuelve(self):
        html = str(LoginForm({'username': 'beneficiario', 'password': 'Secreta2026!'})['password'])
        self.assertIn('type="password"', html)
        self.assertNotIn('Secreta2026!', html)

    def test_contrasena_mas_larga_que_el_maximo(self):
        self.assertFalse(LoginForm({'username': 'beneficiario', 'password': 'x' * 129}).is_valid())


class FormularioFiltroMovimientosTests(SimpleTestCase):
    """Tipos, rangos y orden de fechas en los filtros de movimientos."""

    def test_rango_de_fechas_valido(self):
        form = MovementFilterForm({'desde': '2026-01-01', 'hasta': '2026-01-31', 'tipo': 'cargo'})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data['desde'], date(2026, 1, 1))

    def test_fecha_inicial_posterior_a_la_final(self):
        form = MovementFilterForm({'desde': '2026-02-01', 'hasta': '2026-01-01'})
        self.assertFalse(form.is_valid())
        self.assertIn('anterior o igual', str(form.non_field_errors()))

    def test_datos_fuera_de_tipo_o_rango(self):
        for data in ({'desde': '2026-13-01'}, {'desde': '01-01-2026'}, {'tipo': 'transferencia'},
                     {'page': '0'}, {'page': '100001'}, {'page': 'uno'}):
            with self.subTest(datos=data):
                self.assertFalse(MovementFilterForm(data).is_valid())


class FormularioPinTests(SimpleTestCase):
    """El PIN de pago acepta solo cuatro dígitos."""

    def test_pin_valido(self):
        self.assertTrue(DynamicCodeForm({'pin': '4826'}).is_valid())

    def test_pin_invalido(self):
        for pin in ('123', '12345', '12a4', ' 482', '48 6'):
            with self.subTest(pin=pin):
                self.assertFalse(DynamicCodeForm({'pin': pin}).is_valid())


class ExportacionCsvTests(SimpleTestCase):
    """Neutraliza fórmulas al abrir la bitácora en una hoja de cálculo (inyección CSV)."""

    def test_neutraliza_celdas_que_parecen_formulas(self):
        for value in ('=1+1', '+56912345678', '-2', '@SUMA(A1)', '  =HYPERLINK("x")', '\n=1', '\tdato', '\rdato'):
            with self.subTest(valor=repr(value)):
                self.assertEqual(safe_csv_text(value), "'" + value)

    def test_deja_igual_el_texto_normal(self):
        for value in ('Inicio de sesión', 'monto 4.500', 'a=b'):
            with self.subTest(valor=value):
                self.assertEqual(safe_csv_text(value), value)

    def test_convierte_otros_tipos_a_texto(self):
        self.assertEqual(safe_csv_text(1500), '1500')
        self.assertEqual(safe_csv_text(-1500), "'-1500")


class FormatoPesosTests(SimpleTestCase):
    """Filtro de plantilla que muestra montos en pesos chilenos."""

    def test_separador_de_miles(self):
        self.assertEqual(clp(1234567), '1.234.567')
        self.assertEqual(clp(0), '0')
        self.assertEqual(clp('48000'), '48.000')

    def test_valores_vacios_o_invalidos(self):
        for value in (None, 'abc', object()):
            with self.subTest(valor=value):
                self.assertEqual(clp(value), '—')


class CategoriaComercioTests(SimpleTestCase):
    """Ilustración fija según la categoría del comercio."""

    def test_categorias_con_tildes_y_mayusculas(self):
        self.assertEqual(merchant_slug('Cafetería'), 'cafe')
        self.assertEqual(merchant_slug('PANADERÍA'), 'bakery')
        self.assertEqual(merchant_slug('Verdulería'), 'produce')

    def test_categoria_desconocida_usa_la_ilustracion_general(self):
        self.assertEqual(merchant_slug('Farmacia'), 'grocery')
        self.assertEqual(merchant_cover('../../etc/passwd'), 'img/merchant-grocery.svg')

    def test_ruta_de_la_ilustracion(self):
        self.assertEqual(merchant_cover('Supermercado'), 'img/merchant-market.svg')


class GraficosTests(SimpleTestCase):
    """Cálculo de escalas y coordenadas de los gráficos generados en el servidor."""

    def test_maximo_redondeado_de_la_escala(self):
        for value, expected in ((0, 1), (-5, 1), (0.5, 1), (4, 5), (7, 10), (12, 20), (230, 250), (1000, 1000)):
            with self.subTest(valor=value):
                self.assertEqual(_nice_max(value), expected)

    def test_coordenadas_con_punto_decimal(self):
        self.assertEqual(_n(3.14159), '3.1')
        self.assertEqual(_n(2), '2.0')

    def test_grafico_de_barras_omite_ceros_y_suma_la_leyenda(self):
        chart = bar_chart(['Lun', 'Mar'], [('Compras', 'serie-a', [0, 500])], money=True)
        self.assertEqual(len(chart['bars']), 1)
        self.assertEqual(chart['bars'][0]['title'], 'Mar · Compras: $500')
        self.assertEqual(chart['legend'], [('Compras', 'serie-a', 500)])
        self.assertEqual([tick['text'] for tick in chart['y_ticks']], ['$0', '$250', '$500'])
        self.assertFalse(chart['empty'])

    def test_grafico_sin_datos(self):
        self.assertTrue(bar_chart([], [('Compras', 'serie-a', [])])['empty'])
        self.assertTrue(bar_chart(['Lun'], [('Compras', 'serie-a', [0])])['empty'])

    def test_etiquetas_del_eje_se_reducen_cuando_son_muchas(self):
        labels = [str(day) for day in range(1, 25)]
        chart = bar_chart(labels, [('Compras', 'serie-a', [1] * 24)], max_labels=12)
        self.assertEqual(len(chart['x_labels']), 12)

    def test_barras_apiladas_no_superan_el_alto_del_grafico(self):
        chart = bar_chart(['Lun'], [('A', 'a', [300]), ('B', 'b', [200])], stacked=True)
        tops = [float(bar['y']) for bar in chart['bars']]
        self.assertTrue(all(top >= 10 for top in tops))

    def test_linea_de_tendencia(self):
        self.assertEqual(sparkline([]), {'empty': True})
        self.assertTrue(sparkline([0, 0])['empty'])
        line = sparkline([1, 2, 3])
        self.assertEqual(len(line['line'].split()), 3)
        self.assertEqual((line['last_x'], line['last_y']), ('117.0', '3.0'))


class SaludoYSeccionesTests(SimpleTestCase):
    """Saludo según la hora y área visual de cada página."""

    def test_saludo_segun_la_hora(self):
        for hour, expected in ((5, 'Buenos días'), (11, 'Buenos días'), (12, 'Buenas tardes'),
                               (19, 'Buenas tardes'), (20, 'Buenas noches'), (0, 'Buenas noches'), (4, 'Buenas noches')):
            with self.subTest(hora=hour):
                self.assertEqual(greeting(hour), expected)

    def test_cada_pagina_pertenece_a_un_area(self):
        self.assertEqual(SECTION_BY_VIEW['pagar'], 'pagos')
        self.assertEqual(SECTION_BY_VIEW['admin_parametros'], 'ajustes')
        self.assertNotIn('ingresar', SECTION_BY_VIEW)


class PoliticaSesionTests(SimpleTestCase):
    """Tiempos de inactividad, duración máxima y retorno seguro después de reingresar."""

    def test_reloj_de_la_sesion(self):
        clock = SessionPolicy(idle_seconds=900, max_seconds=28800).clock(now=100, created=50, last=90)
        self.assertEqual(clock, {'now': 100000, 'idle': 990000, 'absolute': 28850000, 'warning': 60000})

    def test_aviso_antes_de_vencer_en_sesiones_cortas(self):
        self.assertEqual(SessionPolicy(idle_seconds=60, max_seconds=3600).clock(0, 0, 0)['warning'], 30000)

    def test_retorno_rechaza_destinos_externos_o_desconocidos(self):
        for target in ('', None, 'https://sitio-externo.cl/', '//sitio-externo.cl/', 'saldo/',
                       '/' + 'a' * 1024, '/admin/', '/pagar/'):
            with self.subTest(destino=target):
                self.assertEqual(session_return_path(target), '')

    def test_retorno_a_vista_de_lectura(self):
        self.assertEqual(session_return_path(reverse('saldo')), reverse('saldo'))
        self.assertEqual(session_return_path(reverse('saldo') + '?x=<b>'), reverse('saldo'))

    def test_retorno_conserva_solo_filtros_validos(self):
        path = reverse('movimientos')
        self.assertEqual(session_return_path(path + '?tipo=cargo&desde=2026-01-01&otro=1'),
                         path + '?desde=2026-01-01&tipo=cargo')
        self.assertEqual(session_return_path(path + '?desde=2026-13-01'), path)


class CampoCifradoTests(SimpleTestCase):
    """OWASP A02: cifrado AES-256-GCM de los campos sensibles en la base de datos."""

    amount = Movement._meta.get_field('amount')
    description = Movement._meta.get_field('description')

    def test_ida_y_vuelta(self):
        stored = self.amount.get_prep_value(4500)
        self.assertTrue(stored.startswith('enc:v1:'))
        self.assertNotIn('4500', stored)
        self.assertEqual(self.amount.from_db_value(stored, None, None), 4500)
        text = self.description.get_prep_value('Compra en Panadería')
        self.assertEqual(self.description.from_db_value(text, None, None), 'Compra en Panadería')

    def test_mismo_valor_produce_cifrados_distintos(self):
        self.assertNotEqual(self.amount.get_prep_value(4500), self.amount.get_prep_value(4500))

    def test_rechaza_dato_alterado(self):
        stored = self.description.get_prep_value('Compra en Panadería')
        altered = stored[:-4] + ('AAAA' if not stored.endswith('AAAA') else 'BBBB')
        with self.assertRaises(DataError):
            self.description.from_db_value(altered, None, None)

    def test_rechaza_cifrado_copiado_de_otra_columna(self):
        stored = self.description.get_prep_value('4500')
        with self.assertRaises(DataError):
            self.amount.from_db_value(stored, None, None)

    def test_rechaza_texto_sin_cifrar(self):
        for value in ('4500', 'enc:v1:corto', 'enc:v1:###'):
            with self.subTest(valor=value):
                with self.assertRaises(DataError):
                    self.amount.from_db_value(value, None, None)

    def test_nulo_se_mantiene_nulo(self):
        self.assertIsNone(self.amount.get_prep_value(None))
        self.assertIsNone(self.amount.from_db_value(None, None, None))

    def test_monto_fuera_de_rango_o_de_tipo(self):
        self.assertEqual(self.amount.to_python('15'), 15)
        for value in ('quince', 0, -1, 2_147_483_648, True, 1.5):
            with self.subTest(valor=value):
                with self.assertRaises(ValidationError):
                    self.amount.to_python(value)

    def test_solo_permite_buscar_por_nulo(self):
        self.assertIsNone(self.amount.get_lookup('exact'))
        self.assertIsNotNone(self.amount.get_lookup('isnull'))

    @override_settings(DATA_ENCRYPTION_KEY=b'clave-corta')
    def test_exige_clave_de_32_bytes(self):
        with self.assertRaises(ImproperlyConfigured):
            self.amount.get_prep_value(100)


class SaldoConfirmadoTests(SimpleTestCase):
    """Copia del último saldo confirmado que se muestra si el servicio se interrumpe."""

    def _request(self, session_key, user_pk=1):
        return SimpleNamespace(session=SimpleNamespace(session_key=session_key), user=SimpleNamespace(pk=user_pk))

    def test_clave_depende_de_sesion_usuario_y_cuenta(self):
        account = SimpleNamespace(pk=2)
        key = snapshot_key(self._request('sesion-a'), account)
        self.assertEqual(len(key), 64)
        self.assertNotEqual(key, snapshot_key(self._request('sesion-b'), account))
        self.assertNotEqual(key, snapshot_key(self._request('sesion-a', user_pk=9), account))
        self.assertNotEqual(key, snapshot_key(self._request('sesion-a'), SimpleNamespace(pk=3)))
        self.assertNotIn('sesion-a', key)

    def test_sin_sesion_no_hay_clave(self):
        self.assertIsNone(snapshot_key(self._request(None), SimpleNamespace(pk=2)))

    def test_guarda_y_recupera_el_saldo(self):
        key = uuid.uuid4().hex
        remember_balance(key, balance=48000, updated_at='10:00', timeout=60)
        self.assertEqual(last_confirmed_balance(key), {'last_confirmed': {'balance': 48000, 'updated_at': '10:00'}})

    def test_no_guarda_sin_clave_o_sin_tiempo(self):
        key = uuid.uuid4().hex
        remember_balance(key, balance=1, updated_at='x', timeout=0)
        remember_balance(None, balance=1, updated_at='x', timeout=60)
        self.assertEqual(last_confirmed_balance(key), {})
        self.assertEqual(last_confirmed_balance(None), {})


class ComprobantePdfTests(SimpleTestCase):
    """Generación del comprobante PDF del pago."""

    def _payment(self, name='Panadería Central'):
        return SimpleNamespace(
            pk=uuid.uuid4(), amount=4500, balance_after=43500, created_at=timezone.now(),
            merchant=SimpleNamespace(name=name, code='PAN001'), get_method_display=lambda: 'Pago en línea')

    def test_genera_un_pdf_valido(self):
        content = receipt_pdf(self._payment(), SimpleNamespace(number_suffix='4821')).read()
        self.assertTrue(content.startswith(b'%PDF-'))
        self.assertIn(b'%%EOF', content[-32:])

    def test_nombre_con_caracteres_especiales_no_rompe_el_documento(self):
        content = receipt_pdf(self._payment('Café <b>&</b> "Uno"'), SimpleNamespace(number_suffix='4821')).read()
        self.assertTrue(content.startswith(b'%PDF-'))


class ParametrosVigentesTests(TestCase):
    """Parámetros del sistema: valores del despliegue o los guardados por administración."""

    def test_sin_fila_usa_la_configuracion(self):
        SystemParameters.objects.all().delete()
        current = parameters.current()
        self.assertEqual(current.login_max_attempts, 5)
        self.assertEqual(current.session_idle_minutes, 15)
        self.assertEqual(current.payment_max_amount, parameters.PAYMENT_MAX_AMOUNT)

    def test_con_fila_usa_los_valores_guardados(self):
        SystemParameters.objects.update_or_create(pk=SystemParameters.SINGLETON_ID, defaults={
            'registration_initial_credit': 10000, 'login_max_attempts': 3,
            'session_idle_minutes': 10, 'payment_max_amount': 50000})
        current = parameters.current()
        self.assertEqual((current.login_max_attempts, current.session_idle_seconds, current.payment_max_amount),
                         (3, 600, 50000))

    def test_limites_permitidos(self):
        for name, (low, high) in parameters.LIMITS.items():
            with self.subTest(parametro=name):
                self.assertLess(low, high)
        self.assertEqual(parameters.LIMITS['login_max_attempts'], (3, 10))


class BloqueoIngresoTests(TestCase):
    """Bloqueo después de intentos fallidos (cinco por defecto) por cuenta y por dirección IP."""

    def setUp(self):
        SystemParameters.objects.all().delete()
        self.request = RequestFactory().post('/ingresar/', REMOTE_ADDR='10.0.0.8')

    def test_claves_no_exponen_usuario_ni_ip(self):
        (account_key, account_limit), (ip_key, ip_limit) = throttle_keys(self.request, 'Beneficiario')
        self.assertEqual((account_limit, ip_limit), (5, 30))
        self.assertNotIn('beneficiario', account_key.casefold())
        self.assertNotIn('10.0.0.8', ip_key)
        self.assertEqual(account_key, throttle_keys(self.request, 'BENEFICIARIO')[0][0])

    def test_bloquea_al_quinto_intento(self):
        for _ in range(4):
            login_failed(self.request, 'beneficiario')
        self.assertFalse(login_blocked(self.request, 'beneficiario'))
        login_failed(self.request, 'beneficiario')
        self.assertTrue(login_blocked(self.request, 'beneficiario'))
        self.assertFalse(login_blocked(self.request, 'otra_cuenta'))

    def test_ingreso_correcto_limpia_solo_el_contador_de_la_cuenta(self):
        for _ in range(3):
            login_failed(self.request, 'beneficiario')
        clear_login_failures(self.request, 'beneficiario')
        for _ in range(4):
            login_failed(self.request, 'beneficiario')
        self.assertFalse(login_blocked(self.request, 'beneficiario'))


class EstadoServiciosTests(TestCase):
    """Disponibilidad de los servicios de consulta antes de leer datos."""

    def test_servicio_disponible(self):
        ServiceState.objects.update_or_create(code='balance', defaults={'label': 'Saldo', 'available': True})
        self.assertIsNone(MockDataServiceAdapter.check_service('balance', database='default'))

    def test_servicio_interrumpido_o_inexistente(self):
        ServiceState.objects.update_or_create(code='balance', defaults={'label': 'Saldo', 'available': False})
        ServiceState.objects.filter(code='movements').delete()
        for code in ('balance', 'movements'):
            with self.subTest(servicio=code):
                with self.assertRaises(SourceUnavailable):
                    MockDataServiceAdapter.check_service(code, database='default')

    def test_periodos_del_resumen_mensual(self):
        periods = MockDataServiceAdapter.summary_periods()
        self.assertEqual(len(periods), 6)
        self.assertEqual(periods[0]['value'], timezone.localtime().strftime('%Y-%m'))
        self.assertEqual(len({period['value'] for period in periods}), 6)

    def test_periodo_no_disponible(self):
        with self.assertRaises(ValueError):
            MockDataServiceAdapter(use_primary=True).monthly_summary(None, '1999-01')
