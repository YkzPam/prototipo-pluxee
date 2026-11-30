"""Observación OB-03: la bitácora registra cuando un administrador abre páginas del beneficiario."""
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from beneficios.models import AuditEvent


class AdministradorEnPaginasDelBeneficiarioTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create(username='administrador', is_staff=True)

    def setUp(self):
        self.client.force_login(self.admin)

    def _denied(self):
        return AuditEvent.objects.filter(
            actor=self.admin, event_type=AuditEvent.Type.ACCESS, outcome=AuditEvent.Outcome.DENIED,
        )

    def test_cada_pagina_del_beneficiario_redirige_y_queda_registrada(self):
        for name in ('saldo', 'movimientos', 'comercios', 'tarjeta', 'actividad_cuenta', 'reportar_problema'):
            with self.subTest(pagina=name):
                before = self._denied().count()
                response = self.client.get(reverse(name))
                self.assertRedirects(response, reverse('seguimiento'), fetch_redirect_response=False)
                self.assertEqual(self._denied().count(), before + 1)

    def test_el_registro_no_guarda_datos_de_la_solicitud(self):
        self.client.get(reverse('comercios'), {'q': 'dato-escrito-en-la-busqueda'})
        self.assertNotIn('dato-escrito', self._denied().get().detail)

    def test_el_inicio_no_se_registra_porque_ambos_perfiles_llegan_ahi_al_ingresar(self):
        response = self.client.get(reverse('inicio'))
        self.assertRedirects(response, reverse('seguimiento'), fetch_redirect_response=False)
        self.assertFalse(self._denied().exists())
