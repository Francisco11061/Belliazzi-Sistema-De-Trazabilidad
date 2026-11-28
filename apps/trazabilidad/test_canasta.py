from django.test import TestCase
from django.urls import reverse

from apps.usuarios.models import Rol, Usuario

from .canasta import presentacion_sugerida, tipo_presentacion_sugerida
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

    def test_tipo_de_presentacion_segun_pasos(self):
        for codigos, presentacion, esperado in (
            (["FILETEO"], "FILETE", "CON PIEL / CON ESPINAS / CON ESCAMAS"),
            (["FILETEO", "DESESCAMADO"], "FILETE", "CON PIEL / CON ESPINAS / SIN ESCAMAS"),
            (["FILETEO", "DESESPINADO", "DESESCAMADO"], "FILETE", "CON PIEL / SIN ESPINAS / SIN ESCAMAS"),
            (["FILETEO", "DESPIELADO"], "FILETE", "SIN PIEL / CON ESPINAS"),
            (["FILETEO", "DESPIELADO", "DESESPINADO", "DESESCAMADO"], "FILETE", "SIN PIEL / SIN ESPINAS"),
            (["DESCABEZADO", "EVISCERADO"], "EVISCERADO SIN CABEZA / HG", "CON PIEL / CON ESPINAS / CON ESCAMAS"),
            (["EVISCERADO"], "ENTERO SIN VISCERAS/HON", ""),  # Agallas: sin paso que lo diga.
        ):
            self.assertEqual(tipo_presentacion_sugerida(codigos, presentacion), esperado, codigos)

    def test_las_operaciones_existen_en_el_catalogo(self):
        self.assertEqual(set(TipoProceso.objects.filter(codigo__in=["DESPIELADO", "DESESPINADO", "DESESCAMADO"])
                             .values_list("nombre", flat=True)), {"Despielado", "Desespinado", "Desescamado"})


class ClasificacionRutaTests(DatosGestionRutas, TestCase):
    def setUp(self):
        self.preparar()
        self.client.force_login(self.jefe)

    def clasificacion(self, **kwargs):
        datos = {"linea_elaboracion": "CONGELADO", "tipo_producto": "CRUDO IQF", "presentacion": "FILETE",
                 "tipo_presentacion": "SIN PIEL / SIN ESPINAS", "codigo_producto_sernapesca": "37774"}
        datos.update(kwargs)
        return datos

    def test_ruta_nueva_sin_datos_toma_todo_de_sus_operaciones(self):
        ruta = self.nueva()
        self.assertEqual((ruta.linea_elaboracion, ruta.tipo_producto, ruta.presentacion, ruta.tipo_presentacion),
                         ("CONGELADO", "CRUDO IQF", "FILETE", "CON PIEL / CON ESPINAS / CON ESCAMAS"))

    def test_ruta_nueva_toma_piel_espinas_y_escamas_de_sus_pasos(self):
        pasos = {c: TipoProceso.objects.get(codigo=c).pk for c in ("DESPIELADO", "DESESPINADO")}
        ruta = self.nueva(nombre="Filete limpio", operaciones=[self.tipos["FILETEO"].pk, pasos["DESPIELADO"], pasos["DESESPINADO"]])
        self.assertEqual((ruta.presentacion, ruta.tipo_presentacion), ("FILETE", "SIN PIEL / SIN ESPINAS"))
        # Al editar no se recalcula: lo que eligió el jefe o la encargada se respeta.
        editada = self.nueva(ruta=ruta, nombre="Filete limpio", operaciones=[self.tipos["FILETEO"].pk],
                             clasificacion={"tipo_presentacion": "SIN PIEL / SIN ESPINAS"})
        self.assertEqual(editada.tipo_presentacion, "SIN PIEL / SIN ESPINAS")
        # Las rutas que ya existían no se completan solas.
        self.assertEqual(RutaProceso.objects.get(pk=self.ruta.pk).tipo_presentacion, "")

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
        # La copia conserva la línea y la presentación; tipo y código se vuelven a definir.
        copia = self.client.get(reverse("trazabilidad:duplicar_ruta", args=[ruta.pk]))
        self.assertContains(copia, '<option value="FILETE" selected>')
        self.assertNotContains(copia, 'value="37774"')
        self.assertContains(copia, '<option value="" selected>Según las operaciones</option>', count=1, html=False)
        edicion = self.client.get(reverse("trazabilidad:editar_ruta", args=[ruta.pk])).content.decode()
        tipo = edicion[edicion.index('name="tipo_presentacion"'):]
        self.assertNotIn("Según las operaciones", tipo[:tipo.index("</select>")])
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
