"""Hallazgos de la prueba de penetración con OWASP ZAP que se corrigen en el servidor HTTPS."""
from django.test import SimpleTestCase

from servidor_seguro import SERVER_NAME, LocalServer


def _application(environ, start_response):
    start_response('200 OK', [('Content-Type', 'text/plain')])
    return [b'ok']


class EncabezadoServidorTests(SimpleTestCase):
    """ZAP 10036: el encabezado Server no debe revelar el software ni su versión."""

    def test_nombre_generico_sin_version(self):
        self.assertEqual(SERVER_NAME, 'Prototipo')
        self.assertFalse(any(character.isdigit() for character in SERVER_NAME))

    def test_el_servidor_anuncia_el_nombre_generico(self):
        server = LocalServer(('127.0.0.1', 0), _application, server_name=SERVER_NAME)
        self.assertEqual(server.server_name, 'Prototipo')
        self.assertNotIn('Cheroot', server.server_name)
