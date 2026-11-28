from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.reportes.test_dashboard import DatosDashboard
from .models import BodegaSernapesca, ComposicionCaja, Especie, PresentacionBolsa, UnidadFrio
from .services_configuracion import guardar_bodega, guardar_camara, guardar_especie, guardar_presentacion


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class ConfiguracionTests(DatosDashboard, TestCase):
    def setUp(self):
        self.client.force_login(self.jefe)

    def editar_especie(self, especie, **cambios):
        especie.refresh_from_db()
        datos = dict(nombre=especie.nombre, codigo_lote=especie.codigo_lote, codigo_sernapesca=especie.codigo_sernapesca,
                     activo=especie.activo)
        datos.update(cambios)
        return guardar_especie(usuario=self.jefe, especie=especie, **datos)

    def editar_camara(self, camara, **cambios):
        datos = dict(nombre=camara.nombre, tipo=camara.tipo, bodega_sernapesca=camara.bodega_sernapesca, activo=camara.activo)
        datos.update(cambios)
        return guardar_camara(usuario=self.jefe, camara=camara, **datos)

    def test_pagina_y_permisos(self):
        respuesta = self.client.get(reverse("trazabilidad:configuracion"))
        for texto in ("Especies", "Cámaras y túneles", "Presentaciones de bolsa", "Bodegas Sernapesca", "Merluza revisión"):
            self.assertContains(respuesta, texto)
        for usuario in (self.encargada, self.operaria):
            self.client.force_login(usuario)
            self.assertEqual(self.client.get(reverse("trazabilidad:configuracion")).status_code, 403)
            with self.assertRaises(PermissionDenied):
                guardar_especie(usuario=usuario, nombre="X", codigo_lote="99", codigo_sernapesca="", activo=True)

    def test_especie_nueva_y_codigo_sernapesca(self):
        respuesta = self.client.post(reverse("trazabilidad:nuevo_catalogo", args=["especies"]),
                                     {"nombre": "Corvina", "codigo_lote": "07", "codigo_sernapesca": "123", "activo": "on"})
        self.assertRedirects(respuesta, reverse("trazabilidad:configuracion") + "#especies", fetch_redirect_response=False)
        corvina = Especie.objects.get(nombre="Corvina")
        self.assertEqual((corvina.codigo_lote, corvina.codigo_sernapesca), ("07", "123"))
        respuesta = self.client.post(reverse("trazabilidad:nuevo_catalogo", args=["especies"]),
                                     {"nombre": "Otra", "codigo_lote": "07", "activo": "on"})
        self.assertContains(respuesta, "Ya existe")
        self.assertEqual(self.editar_especie(self.especie, codigo_lote="").codigo_lote, None)

    def test_codigo_de_lote_no_cambia_si_la_especie_tiene_lotes(self):
        self.editar_especie(self.especie, codigo_lote="11")
        self.lote()
        with self.assertRaisesRegex(ValidationError, "ya tiene lotes"):
            self.editar_especie(self.especie, codigo_lote="12")
        # El código Sernapesca y el nombre sí se pueden completar.
        self.assertEqual(self.editar_especie(self.especie, codigo_sernapesca="27").codigo_sernapesca, "27")
        url = reverse("trazabilidad:editar_catalogo", args=["especies", self.especie.pk])
        self.assertContains(self.client.get(url), "ya quedó en registros")
        self.client.post(url, {"nombre": self.especie.nombre, "codigo_lote": "99", "codigo_sernapesca": "27", "activo": "on"})
        self.especie.refresh_from_db()
        self.assertEqual(self.especie.codigo_lote, "11")  # El campo bloqueado ignora lo que llegue.

    def test_camara_tipo_y_desactivar_segun_su_uso(self):
        self.editar_camara(self.mantencion, tipo="TUNEL_CONGELADO")  # Sin uso: se puede corregir.
        caja = self.caja(almacenada=True)
        with self.assertRaisesRegex(ValidationError, "su tipo no se cambia"):
            self.editar_camara(self.unidad, tipo="MANTENCION")
        with self.assertRaisesRegex(ValidationError, "Hay producto dentro"):
            self.editar_camara(self.unidad, activo=False)
        caja.estancias_inventario.update(fecha_hora_salida=caja.estancias_inventario.get().fecha_hora_ingreso)
        self.assertFalse(self.editar_camara(self.unidad, activo=False).activo)
        respuesta = self.client.get(reverse("trazabilidad:editar_catalogo", args=["camaras", self.unidad.pk]))
        self.assertContains(respuesta, "ya quedó en registros")

    def test_camara_no_usa_bodegas_desactivadas(self):
        vieja = BodegaSernapesca.objects.create(nombre="Vieja", activo=False)
        with self.assertRaisesRegex(ValidationError, "desactivada"):
            self.editar_camara(self.unidad, bodega_sernapesca=vieja)
        nueva = BodegaSernapesca.objects.create(nombre="Nueva")
        self.assertEqual(self.editar_camara(self.unidad, bodega_sernapesca=nueva).bodega_sernapesca, nueva)

    def test_presentacion_usada_conserva_nombre_y_peso(self):
        bolsa = guardar_presentacion(usuario=self.jefe, nombre="Bolsa 3 kg", peso_nominal_kg=Decimal("3"), activo=True)
        bolsa = guardar_presentacion(usuario=self.jefe, presentacion=bolsa, nombre="Bolsa 3,0 kg", peso_nominal_kg=Decimal("3"), activo=True)
        ComposicionCaja.objects.create(caja=self.caja(), presentacion=bolsa, cantidad=2, peso_unitario_kg=Decimal("3"))
        with self.assertRaisesRegex(ValidationError, "ya se usó en cajas"):
            guardar_presentacion(usuario=self.jefe, presentacion=bolsa, nombre="Bolsa 3,0 kg", peso_nominal_kg=Decimal("4"), activo=True)
        self.assertFalse(guardar_presentacion(usuario=self.jefe, presentacion=bolsa, nombre="Bolsa 3,0 kg",
                                              peso_nominal_kg=Decimal("3"), activo=False).activo)
        self.assertEqual(PresentacionBolsa.objects.get(pk=bolsa.pk).peso_nominal_kg, Decimal("3"))

    def test_una_sola_bodega_por_defecto_y_siempre_hay_una(self):
        actual = BodegaSernapesca.objects.get(por_defecto=True)
        nueva = guardar_bodega(usuario=self.jefe, nombre="Bodega norte", por_defecto=True, activo=True)
        actual.refresh_from_db()
        self.assertEqual((nueva.por_defecto, actual.por_defecto), (True, False))
        with self.assertRaisesRegex(ValidationError, "Siempre debe haber una bodega por defecto"):
            guardar_bodega(usuario=self.jefe, bodega=nueva, nombre=nueva.nombre, por_defecto=False, activo=True)
        respuesta = self.client.post(reverse("trazabilidad:editar_catalogo", args=["bodegas", actual.pk]),
                                     {"nombre": actual.nombre, "por_defecto": "on", "activo": "on"})
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(BodegaSernapesca.objects.get(por_defecto=True), actual)

    def test_bodega_con_camaras_activas_no_se_desactiva(self):
        bodega = guardar_bodega(usuario=self.jefe, nombre="Bodega sur", por_defecto=False, activo=True)
        self.editar_camara(self.unidad, bodega_sernapesca=bodega)
        with self.assertRaisesRegex(ValidationError, "Hay cámaras activas"):
            guardar_bodega(usuario=self.jefe, bodega=bodega, nombre=bodega.nombre, por_defecto=False, activo=False)
        self.editar_camara(self.unidad, bodega_sernapesca=None)
        self.assertFalse(guardar_bodega(usuario=self.jefe, bodega=bodega, nombre=bodega.nombre,
                                        por_defecto=False, activo=False).activo)

    def test_sin_bodega_por_defecto_la_primera_activa_queda_por_defecto(self):
        BodegaSernapesca.objects.all().delete()
        primera = guardar_bodega(usuario=self.jefe, nombre="Única", por_defecto=False, activo=True)
        self.assertTrue(primera.por_defecto)

    def test_desactivar_especie_la_saca_de_la_recepcion(self):
        from .forms import EspecieRecibidaForm
        self.editar_especie(self.otra_especie, activo=False)
        opciones = EspecieRecibidaForm().fields["especie"].queryset
        self.assertIn(self.especie, opciones)
        self.assertNotIn(self.otra_especie, opciones)

    def test_catalogo_desconocido_no_existe(self):
        self.assertEqual(self.client.get("/trazabilidad/configuracion/usuarios/nueva/").status_code, 404)
        self.assertEqual(self.client.get(reverse("trazabilidad:editar_catalogo", args=["camaras", 99999])).status_code, 404)
        self.assertEqual(UnidadFrio.objects.filter(pk=99999).count(), 0)
