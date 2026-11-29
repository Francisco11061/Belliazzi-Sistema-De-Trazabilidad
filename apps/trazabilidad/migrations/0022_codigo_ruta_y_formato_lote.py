import django.core.validators
from django.conf import settings
from django.db import migrations, models


def asignar_codigos_ruta(apps, schema_editor):
    """Cada ruta recibe 01, 02… dentro de su especie, según el orden en que se creó."""
    RutaProceso = apps.get_model("trazabilidad", "RutaProceso")
    siguiente = {}
    for ruta in RutaProceso.objects.order_by("especie_id", "creado_en", "pk"):
        siguiente[ruta.especie_id] = siguiente.get(ruta.especie_id, 0) + 1
        RutaProceso.objects.filter(pk=ruta.pk).update(codigo_lote=f"{siguiente[ruta.especie_id]:02d}")


class Migration(migrations.Migration):

    dependencies = [
        ("trazabilidad", "0021_ruta_clasificacion_sernapesca"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # Los lotes existentes ya tienen etiquetas impresas: conservan su código y quedan con el formato 1.
        migrations.AddField(
            model_name="loteproduccion",
            name="formato_codigo",
            field=models.PositiveSmallIntegerField(default=1, editable=False),
        ),
        migrations.AlterField(
            model_name="loteproduccion",
            name="formato_codigo",
            field=models.PositiveSmallIntegerField(default=2, editable=False),
        ),
        migrations.AddField(
            model_name="rutaproceso",
            name="codigo_lote",
            field=models.CharField(
                blank=True,
                editable=False,
                max_length=2,
                validators=[django.core.validators.RegexValidator("\\A[0-9]{2}\\Z")],
                verbose_name="Código de ruta",
            ),
        ),
        migrations.RunPython(asignar_codigos_ruta, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="rutaproceso",
            constraint=models.UniqueConstraint(
                condition=models.Q(("codigo_lote", ""), _negated=True),
                fields=("especie", "codigo_lote"),
                name="ruta_codigo_lote_unico_por_especie",
            ),
        ),
    ]
