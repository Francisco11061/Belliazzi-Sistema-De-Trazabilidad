from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class ArchivoSolicitudesTests(TransactionTestCase):
    def test_archiva_la_solicitud_y_sus_etapas_y_permite_revertir(self):
        anterior = [("trazabilidad", "0019_ruta_creado_por")]
        destino = [("trazabilidad", "0020_quitar_solicitudes_ruta")]
        ultimas = MigrationExecutor(connection).loader.graph.leaf_nodes()
        try:
            executor = MigrationExecutor(connection)
            executor.migrate(anterior)
            apps = executor.loader.project_state(anterior).apps
            rol, _ = apps.get_model("usuarios", "Rol").objects.get_or_create(codigo="JEFE", defaults={"nombre": "Jefe"})
            autor = apps.get_model("usuarios", "Usuario").objects.create(username="jefe_archivo", rol_id=rol.pk)
            especie = apps.get_model("trazabilidad", "Especie").objects.create(nombre="Especie archivo")
            proceso = apps.get_model("trazabilidad", "TipoProceso").objects.create(codigo="ARCHIVO", nombre="Prueba archivo")
            solicitudes = apps.get_model("trazabilidad", "SolicitudRuta").objects
            etapas = apps.get_model("trazabilidad", "EtapaSolicitudRuta").objects
            solicitud = solicitudes.create(solicitante_id=autor.pk, especie_id=especie.pk, observacion="Solicitud histórica")
            etapa = etapas.create(solicitud_id=solicitud.pk, tipo_proceso_id=proceso.pk, orden=1)
            original = solicitudes.values().get(pk=solicitud.pk)
            paso = etapas.values().get(pk=etapa.pk)
            MigrationExecutor(connection).migrate(destino)
            with connection.cursor() as cursor:
                cursor.execute("SELECT observacion FROM trazabilidad_solicitudruta_archivo WHERE id=%s", [solicitud.pk])
                self.assertEqual(cursor.fetchone(), ("Solicitud histórica",))
                cursor.execute("SELECT orden FROM trazabilidad_etapasolicitudruta_archivo WHERE solicitud_id=%s", [solicitud.pk])
                self.assertEqual(cursor.fetchone(), (1,))
            MigrationExecutor(connection).migrate(anterior)
            self.assertEqual(solicitudes.values().get(pk=solicitud.pk), original)
            self.assertEqual(etapas.values().get(pk=etapa.pk), paso)
            # Eliminar solo los datos de esta prueba antes de volver a archivar.
            etapas.filter(pk=etapa.pk).delete()
            solicitudes.filter(pk=solicitud.pk).delete()
        finally:
            MigrationExecutor(connection).migrate(ultimas)
