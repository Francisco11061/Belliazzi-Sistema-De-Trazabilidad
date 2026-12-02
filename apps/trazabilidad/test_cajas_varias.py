from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from apps.usuarios.models import Rol, Usuario
from .forms import ComposicionCajaFormSet
from .models import Caja, ComposicionCaja
from .selectors import lotes_con_empaque
from .test_cajas import DatosCajas


class ArmarVariasCajasTests(DatosCajas, TestCase):
    def setUp(self):
        self.preparar_cajas()  # lote de 125 kg

    def datos(self, pesos, filas=None):
        datos = self.datos_caja(filas if filas is not None else [(self.bolsa5.pk, "5")])
        del datos["peso_neto_kg"]
        datos |= {"cajas-TOTAL_FORMS": str(len(pesos)), "cajas-INITIAL_FORMS": "0",
                  "cajas-MIN_NUM_FORMS": "1", "cajas-MAX_NUM_FORMS": "50"}
        for i, peso in enumerate(pesos):
            datos[f"cajas-{i}-peso_neto_kg"] = peso
        return datos

    def test_crea_todas_las_cajas_con_su_peso_y_la_misma_composicion(self):
        self.client.force_login(self.usuario)
        respuesta = self.client.post(self.url_lote("crear_varias_cajas", self.lote.pk),
                                     self.datos(["25.00", "24.90", "24.80"]))
        cajas = list(Caja.objects.order_by("pk"))
        self.assertEqual([c.peso_neto_kg for c in cajas], [Decimal("25.00"), Decimal("24.90"), Decimal("24.80")])
        for caja in cajas:
            self.assertEqual(list(caja.composiciones.values_list("presentacion_id", "cantidad")), [(self.bolsa5.pk, 5)])
        ids = ",".join(str(c.pk) for c in cajas)
        self.assertRedirects(respuesta, f"{self.url_lote('cajas_creadas', self.lote.pk)}?cajas={ids}")
        self.assertEqual(lotes_con_empaque().get(pk=self.lote.pk).disponible_empacar, Decimal("50.30"))
        resultado = self.client.get(respuesta.url)
        self.assertContains(resultado, "3 cajas registradas")
        self.assertContains(resultado, f"{reverse('producto_terminado:imprimir_cajas_qr')}?cajas={ids}")
        impresion = self.client.get(f"{reverse('producto_terminado:imprimir_cajas_qr')}?cajas={ids}")
        for caja in cajas:
            self.assertContains(impresion, f"Caja #{caja.pk}")
            self.assertContains(impresion, reverse("producto_terminado:caja_qr_png", args=[caja.pk]))

    def test_si_no_alcanza_lo_disponible_no_crea_ninguna(self):
        self.client.force_login(self.usuario)
        respuesta = self.client.post(self.url_lote("crear_varias_cajas", self.lote.pk),
                                     self.datos(["25.00"] * 6))  # 150 kg > 125 kg
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "125 kg disponibles para empacar")
        self.assertFalse(Caja.objects.exists())
        self.assertFalse(ComposicionCaja.objects.exists())

    def test_validaciones_de_peso_y_composicion(self):
        self.client.force_login(self.usuario)
        url = self.url_lote("crear_varias_cajas", self.lote.pk)
        for datos in (self.datos(["25.01"]), self.datos(["0"]), self.datos([]),
                      self.datos(["10"], filas=[(self.bolsa5.pk, "6")])):
            self.assertEqual(self.client.post(url, datos).status_code, 200)
        self.assertFalse(Caja.objects.exists())

    def test_una_sola_fila_de_presentacion_por_defecto(self):
        self.assertEqual(len(ComposicionCajaFormSet(prefix="composiciones").forms), 1)
        self.client.force_login(self.usuario)
        for nombre in ("crear_caja", "crear_varias_cajas"):
            respuesta = self.client.get(self.url_lote(nombre, self.lote.pk))
            self.assertEqual(len(respuesta.context["composiciones"].forms), 1)

    def test_impresion_ignora_ids_invalidos_y_permisos(self):
        caja = self.caja()
        self.client.force_login(self.usuario)
        url = reverse("producto_terminado:imprimir_cajas_qr")
        respuesta = self.client.get(f"{url}?cajas={caja.pk},abc,-1,{caja.pk},999999")
        self.assertEqual(len(respuesta.context["cajas"]), 1)
        self.client.logout()
        self.assertEqual(self.client.get(f"{url}?cajas={caja.pk}").status_code, 302)
        rol = Rol.objects.create(codigo="CONSULTOR", nombre="Consultor")
        self.client.force_login(Usuario.objects.create_user(username="consultor_cajas", rol=rol))
        for direccion in (f"{url}?cajas={caja.pk}", self.url_lote("crear_varias_cajas", self.lote.pk),
                          self.url_lote("cajas_creadas", self.lote.pk)):
            self.assertEqual(self.client.get(direccion).status_code, 403)
