from django.db import migrations

ANTES, AHORA = "Encargada de registro", "Encargado de registro"


def _renombrar(apps, schema_editor, desde, hacia):
    Rol = apps.get_model("usuarios", "Rol")
    Rol.objects.using(schema_editor.connection.alias).filter(codigo="ENCARGADA", nombre=desde).update(nombre=hacia)


def a_encargado(apps, schema_editor):
    _renombrar(apps, schema_editor, ANTES, AHORA)


def a_encargada(apps, schema_editor):
    _renombrar(apps, schema_editor, AHORA, ANTES)


class Migration(migrations.Migration):
    """El perfil se nombra en masculino genérico. El código interno ENCARGADA no cambia."""

    dependencies = [("usuarios", "0003_eventousuario")]

    operations = [migrations.RunPython(a_encargado, a_encargada)]
