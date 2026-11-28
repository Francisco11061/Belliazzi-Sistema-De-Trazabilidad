from django.db import migrations

OPERACIONES = (("DESPIELADO", "Despielado"), ("DESESPINADO", "Desespinado"), ("DESESCAMADO", "Desescamado"))


def crear_operaciones(apps, schema_editor):
    """Pasos que definen el tipo de presentación (piel, espinas, escamas) de una ruta."""
    TipoProceso = apps.get_model("trazabilidad", "TipoProceso")
    for codigo, nombre in OPERACIONES:
        # Si ya hay una operación con ese nombre y otro código, se respeta la existente.
        if not TipoProceso.objects.filter(codigo=codigo).exists() and not TipoProceso.objects.filter(nombre__iexact=nombre).exists():
            TipoProceso.objects.create(codigo=codigo, nombre=nombre, activo=True)


def quitar_operaciones(apps, schema_editor):
    TipoProceso = apps.get_model("trazabilidad", "TipoProceso")
    TipoProceso.objects.filter(codigo__in=[c for c, _ in OPERACIONES], eventos__isnull=True, etapas_ruta__isnull=True).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("trazabilidad", "0022_codigo_ruta_y_formato_lote"),
    ]

    operations = [
        migrations.RunPython(crear_operaciones, quitar_operaciones),
    ]
