from django.test import TestCase
from django.urls import reverse

from apps.usuarios.models import Rol, Usuario

from .canasta import presentacion_sugerida
from .models import RutaProceso, TipoProceso
from .test_gestion_rutas import DatosGestionRutas


class PresentacionSugeridaTests(TestCase):
    def test_presentacion_segun_operaciones(self):
        for codigos, esperado in (
            (["DESCABEZADO", "FILETEO", "EMPARRILLADO"], "FILETE"),
            (["DESCABEZADO", "EVISCERADO", "GLASEADO", "EMPARRILLADO"], "EVISCERADO SIN CABEZA / HG"),
            (["EVISCERADO", "EMPARRILLADO"], "ENTERO SIN VISCERAS/HON"),
            (["DESCABEZADO"], "DESCABEZADO"),
            (["GLASEADO", "EMPARRILLADO"], ""),
        ):
            self.assertEqual(presentacion_sugerida(codigos), esperado, codigos)

    def test_piel_espinas_y_escamas_no_son_pasos(self):
        # Se eligen en la ruta; agregarlos como operaciones sumaría dos clics por paso a la operaria.
        self.assertFalse(TipoProceso.objects.filter(codigo__in=["DESPIELADO", "DESESPINADO", "DESESCAMADO"]).exists())


class ClasificacionRutaTests(DatosGestionRutas, TestCase):
    def setUp(self):
        self.preparar()
        self.client.force_login(self.jefe)

    def clasificacion(self, **kwargs):
        datos = {"linea_elaboracion": "CONGELADO", "tipo_producto": "CRUDO IQF", "presentacion": "FILETE",
                 "tipo_presentacion": "SIN PIEL / SIN ESPINAS", "codigo_producto_sernapesca": "37774"}
        datos.update(kwargs)
        return datos

    def test_ruta_nueva_sin_datos_toma_la_presentacion_de_sus_operaciones(self):
        ruta = self.nueva()
        self.assertEqual((ruta.linea_elaboracion, ruta.tipo_producto, ruta.presentacion, ruta.tipo_presentacion),
                         ("CONGELADO", "CRUDO IQF", "FILETE", ""))

    def test_variantes_activas_comparten_pasos_sin_duplicar_producto(self):
        from django.core.exceptions import ValidationError
        from .services_rutas import clasificar_ruta, estado_ruta

        primera = self.nueva(nombre="Sin piel", clasificacion=self.clasificacion())
        con_piel = self.clasificacion(tipo_presentacion="CON PIEL / SIN ESPINAS / SIN ESCAMAS",
                                      codigo_producto_sernapesca="98765")
        segunda = self.nueva(nombre="Con piel", clasificacion=con_piel)
        from .forms import RutaPartidaForm
        habitual = RutaPartidaForm(partida=self.partida)
        url = reverse("trazabilidad:seleccionar_operaciones", args=[self.partida.pk])
        respuesta = self.client.post(url, self.secuencia_post(cantidad_kg="100", accion="buscar"))
        for formulario in (habitual, respuesta.context["form"]):
            etiquetas = {opcion.value: texto for opcion, texto in formulario.fields["ruta"].choices if opcion}
            for ruta in (primera, segunda):
                self.assertIn(ruta.codigo_producto_sernapesca, etiquetas[ruta.pk])
                self.assertIn(ruta.get_tipo_presentacion_display(), etiquetas[ruta.pk])
        estado_ruta(usuario=self.jefe, ruta=segunda, activo=False)
        estado_ruta(usuario=self.jefe, ruta=segunda, activo=True)
        with self.assertRaises(ValidationError):
            clasificar_ruta(usuario=self.jefe, ruta=segunda, **self.clasificacion())
        with self.assertRaises(ValidationError):
            self.nueva(nombre="Duplicada", clasificacion=self.clasificacion())
        self.assertNotEqual(primera.codigo_lote, segunda.codigo_lote)

    def test_tipo_de_presentacion_se_elige_en_la_ruta(self):
        ruta = self.nueva(nombre="Filete sin piel", clasificacion={"tipo_presentacion": "SIN PIEL / SIN ESPINAS"})
        self.assertEqual((ruta.presentacion, ruta.tipo_presentacion), ("FILETE", "SIN PIEL / SIN ESPINAS"))
        self.assertEqual(list(ruta.etapas.values_list("tipo_proceso__codigo", flat=True)), ["FILETEO"])  # Sin pasos extra.

    def test_crear_ruta_y_empezar_tambien_la_clasifica(self):
        encargada = Usuario.objects.create_user(username="encargada_canasta", rol=Rol.objects.get(codigo="ENCARGADA"))
        self.client.force_login(encargada)
        url = reverse("trazabilidad:seleccionar_operaciones", args=[self.partida.pk])
        self.client.post(url, self.secuencia_post(cantidad_kg="100", accion="crear"))
        ruta = RutaProceso.objects.get(creado_por=encargada)
        self.assertEqual((ruta.linea_elaboracion, ruta.presentacion), ("CONGELADO", "FILETE"))

    def test_formulario_de_ruta_guarda_la_clasificacion(self):
        datos = self.secuencia_post(nombre="Con datos", especie=self.especie.pk, activo="on", **self.clasificacion())
        self.assertEqual(self.client.post(reverse("trazabilidad:nueva_ruta"), datos).status_code, 302)
        ruta = RutaProceso.objects.get(nombre="Con datos")
        self.assertEqual((ruta.tipo_presentacion, ruta.codigo_producto_sernapesca), ("SIN PIEL / SIN ESPINAS", "37774"))
        # La copia trae todo: para un filete con piel se cambia solo el tipo de presentación.
        copia = self.client.get(reverse("trazabilidad:duplicar_ruta", args=[ruta.pk]))
        self.assertContains(copia, '<option value="SIN PIEL / SIN ESPINAS" selected>')
        self.assertContains(copia, 'value="37774"')
        self.assertContains(copia, "No es un paso del proceso.")
        datos.update(nombre="Codigo malo", codigo_producto_sernapesca="37-774", **{"etapas-0-tipo_proceso": self.tipos["DESCABEZADO"].pk})
        self.assertContains(self.client.post(reverse("trazabilidad:nueva_ruta"), datos), "Solo números")
        self.assertFalse(RutaProceso.objects.filter(nombre="Codigo malo").exists())

    def test_ruta_con_historial_se_clasifica_sin_cambiar_el_proceso(self):
        self.iniciar(ruta=self.ruta, cantidad="100")
        url = reverse("trazabilidad:editar_ruta", args=[self.ruta.pk])
        etapas = list(self.ruta.etapas.values_list("tipo_proceso_id", "orden"))
        pagina = self.client.get(url)
        self.assertContains(pagina, "Esta ruta ya se usó: sus operaciones no se cambian.")
        self.assertContains(pagina, "Producto para Sernapesca")
        datos = {**self.secuencia_post(nombre="Otro nombre", especie=self.otra_especie.pk), **self.clasificacion()}
        self.assertRedirects(self.client.post(url, datos), reverse("trazabilidad:rutas"), fetch_redirect_response=False)
        self.ruta.refresh_from_db()
        self.assertEqual((self.ruta.nombre, self.ruta.especie), ("Filete IQF", self.especie))
        self.assertEqual(list(self.ruta.etapas.values_list("tipo_proceso_id", "orden")), etapas)
        self.assertEqual((self.ruta.presentacion, self.ruta.codigo_producto_sernapesca), ("FILETE", "37774"))
        self.client.force_login(self.usuario)
        self.assertEqual(self.client.post(url, self.clasificacion(codigo_producto_sernapesca="1")).status_code, 403)

    def test_lista_avisa_lo_que_falta_para_sernapesca(self):
        url = reverse("trazabilidad:rutas")
        self.assertContains(self.client.get(url), "Completar datos para Sernapesca")
        RutaProceso.objects.update(presentacion="FILETE", tipo_presentacion="SIN PIEL / SIN ESPINAS",
                                   codigo_producto_sernapesca="37774")
        respuesta = self.client.get(url)
        self.assertNotContains(respuesta, "Completar datos para Sernapesca")
        self.assertContains(respuesta, "Congelado · Crudo IQF · Filete · sin piel, sin espinas · código 37774")

    def test_codigo_de_ruta_se_asigna_por_especie(self):
        self.assertEqual(self.ruta.codigo_lote, "01")
        segunda = self.nueva(nombre="Segunda")
        otra = self.nueva(nombre="Otra especie", especie=self.otra_especie)
        self.assertEqual((segunda.codigo_lote, otra.codigo_lote), ("02", "01"))
        # Si una ruta sin uso cambia de especie, toma el siguiente libre de la nueva.
        cambiada = self.nueva(ruta=segunda, nombre="Segunda", especie=self.otra_especie,
                              operaciones=[self.tipos["DESCABEZADO"].pk])
        self.assertEqual(cambiada.codigo_lote, "02")
        self.assertEqual(self.nueva(nombre="Tercera").codigo_lote, "02")
        self.assertContains(self.client.get(reverse("trazabilidad:rutas")), "Ruta 01")
