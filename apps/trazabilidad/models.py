from decimal import Decimal
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models, transaction
from django.utils import timezone

from . import canasta
from .formato import formatear_kg


class Especie(models.Model):
    codigo_lote = models.CharField(
        max_length=2, unique=True, null=True, blank=True,
        validators=[RegexValidator(r"\A[0-9]{2}\Z", "El código de especie debe tener exactamente dos dígitos.")],
        help_text="Código estable de dos dígitos para generar lotes. Obligatorio antes de crear un lote.",
    )
    nombre = models.CharField(max_length=80, unique=True)
    codigo_sernapesca = models.CharField(
        "código del recurso en Sernapesca", max_length=30, blank=True,
        help_text="Código con que Sernapesca identifica el recurso. Se usa en el reporte de apoyo.",
    )
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ["nombre"]
        constraints = [models.CheckConstraint(
            condition=models.Q(codigo_lote__isnull=True) | models.Q(codigo_lote__regex=r"^[0-9]{2}$"),
            name="especie_codigo_lote_dos_digitos",
        )]

    def __str__(self):
        return self.nombre


class OrigenSernapesca(models.Model):
    folio_origen = models.CharField(max_length=50, db_index=True)
    tipo_origen = models.CharField(max_length=80, blank=True)
    codigo_agente = models.CharField(max_length=50, blank=True)
    proveedor = models.CharField(max_length=150, blank=True)
    nombre_embarcacion = models.CharField(max_length=150, blank=True)
    matricula_embarcacion = models.CharField(max_length=50, blank=True)
    rpa_embarcacion = models.CharField(max_length=50, blank=True)
    caleta_desembarque = models.CharField(max_length=150, blank=True)
    fecha_desembarque = models.DateField(null=True, blank=True)

    def __str__(self):
        return self.folio_origen


class BodegaSernapesca(models.Model):
    """Bodega asignada a la planta en el sistema de trazabilidad de Sernapesca."""

    nombre = models.CharField(max_length=80, unique=True)
    por_defecto = models.BooleanField(
        default=False,
        help_text="Se usa para la materia prima que no pasó por una cámara con bodega asignada.",
    )
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ["-por_defecto", "nombre"]
        verbose_name = "bodega Sernapesca"
        verbose_name_plural = "bodegas Sernapesca"
        constraints = [
            models.UniqueConstraint(
                fields=["por_defecto"], condition=models.Q(por_defecto=True),
                name="bodega_sernapesca_unica_por_defecto",
                violation_error_message="Ya existe una bodega por defecto. Desmárcala antes de elegir otra.",
            ),
            models.CheckConstraint(
                condition=models.Q(por_defecto=False) | models.Q(activo=True),
                name="bodega_sernapesca_defecto_activa",
                violation_error_message="La bodega por defecto debe estar activa.",
            ),
        ]

    def __str__(self):
        return self.nombre


class Recepcion(models.Model):
    fecha_hora_recepcion = models.DateTimeField()
    registrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="recepciones_registradas",
    )
    observaciones = models.TextField(blank=True)
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-fecha_hora_recepcion"]

    def __str__(self):
        return f"Recepción {self.pk}"


def nombre_bodega_actual():
    return BodegaSernapesca.objects.filter(activo=True, por_defecto=True).values_list("nombre", flat=True).first() or ""


class DetalleRecepcion(models.Model):
    bodega_al_recibir = models.CharField(max_length=80, blank=True, default="", editable=False)
    codigo_recurso_recibido = models.CharField(max_length=30, blank=True, default="", editable=False)

    def save(self, *args, **kwargs):
        if self._state.adding:
            self.bodega_al_recibir = nombre_bodega_actual()
            self.codigo_recurso_recibido = self.especie.codigo_sernapesca
        return super().save(*args, **kwargs)

    recepcion = models.ForeignKey(
        Recepcion,
        on_delete=models.PROTECT,
        related_name="detalles",
    )
    origen_sernapesca = models.ForeignKey(
        OrigenSernapesca,
        on_delete=models.PROTECT,
        related_name="detalles_recepcion",
    )
    especie = models.ForeignKey(
        Especie,
        on_delete=models.PROTECT,
        related_name="detalles_recepcion",
    )
    peso_origen_kg = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    peso_recepcion_kg = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )

    def __str__(self):
        return f"Recepción {self.recepcion_id} - {self.especie.nombre}"


class PartidaProceso(models.Model):
    class Estado(models.TextChoices):
        ACTIVA = "ACTIVA", "Activa"
        DIVIDIDA = "DIVIDIDA", "Dividida"
        CONSUMIDA = "CONSUMIDA", "Consumida"
        CERRADA = "CERRADA", "Terminado"

    detalle_recepcion = models.ForeignKey(
        DetalleRecepcion,
        on_delete=models.PROTECT,
        related_name="partidas",
    )
    ruta_proceso = models.ForeignKey(
        "RutaProceso", null=True, blank=True, on_delete=models.PROTECT,
        related_name="partidas",
    )
    partida_padre = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="subpartidas",
    )
    cantidad_inicial_kg = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    estado = models.CharField(
        max_length=20,
        choices=Estado.choices,
        default=Estado.ACTIVA,
    )
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="partidas_creadas",
    )
    creado_en = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Partida {self.pk} - {self.detalle_recepcion.especie.nombre}"

    # Cómo se nombra en planta: por especie, kilos y procedencia, no por número interno.
    @property
    def especie_nombre(self):
        return self.detalle_recepcion.especie.nombre

    @property
    def nombre_corto(self):
        return f"{self.especie_nombre} · {formatear_kg(self.cantidad_inicial_kg)}"

    @property
    def proveedor(self):
        return self.detalle_recepcion.origen_sernapesca.proveedor or "Proveedor sin registrar"

    @property
    def llegada(self):
        return timezone.localtime(self.detalle_recepcion.recepcion.fecha_hora_recepcion)

    @property
    def procedencia(self):
        return f"{self.proveedor} · llegó el {self.llegada:%d/%m}"


class TipoProceso(models.Model):
    codigo = models.CharField(max_length=30, unique=True)
    nombre = models.CharField(max_length=80, unique=True)
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre

    def tiene_referencias(self):
        return self.eventos.exists() or self.etapas_ruta.exists()

    @transaction.atomic
    def save(self, *args, **kwargs):
        if self.pk:
            original = TipoProceso.objects.select_for_update().get(pk=self.pk)
            if original.tiene_referencias() and (original.codigo != self.codigo or original.nombre != self.nombre):
                raise ValidationError("Una operación referenciada conserva su código y nombre.")
        return super().save(*args, **kwargs)


class EventoProceso(models.Model):
    etapa_ruta = models.ForeignKey(
        "EtapaRutaProceso", null=True, blank=True, on_delete=models.PROTECT,
        related_name="eventos",
    )
    partida = models.ForeignKey(
        PartidaProceso,
        on_delete=models.PROTECT,
        related_name="eventos",
    )
    tipo_proceso = models.ForeignKey(
        TipoProceso,
        on_delete=models.PROTECT,
        related_name="eventos",
    )
    fecha_hora_inicio = models.DateTimeField()
    fecha_hora_termino = models.DateTimeField(null=True, blank=True)
    iniciado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="procesos_iniciados",
    )
    finalizado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="procesos_finalizados",
    )
    observaciones = models.TextField(blank=True)
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(fecha_hora_termino__isnull=True)
                    | models.Q(fecha_hora_termino__gte=models.F("fecha_hora_inicio"))
                ),
                name="evento_fin_mayor_igual_inicio",
            ),
        ]

    def __str__(self):
        return f"{self.tipo_proceso} - Partida {self.partida_id}"


class RutaProceso(models.Model):
    especie = models.ForeignKey(Especie, on_delete=models.PROTECT, related_name="rutas_proceso")
    nombre = models.CharField(max_length=120)
    descripcion = models.TextField(blank=True)
    predeterminada = models.BooleanField(default=False)
    activo = models.BooleanField(default=True)
    creado_en = models.DateTimeField(auto_now_add=True)
    creado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                   related_name="rutas_creadas")
    # Producto que resulta, según la canasta de Sernapesca. No cambia el proceso: se puede completar
    # aunque la ruta ya tenga historial.
    linea_elaboracion = models.CharField("Línea de elaboración", max_length=30, choices=canasta.LINEAS, default="CONGELADO")
    tipo_producto = models.CharField("Tipo de producto", max_length=30, choices=canasta.TIPOS_PRODUCTO, default="CRUDO IQF")
    presentacion = models.CharField("Presentación", max_length=60, choices=canasta.PRESENTACIONES, blank=True)
    tipo_presentacion = models.CharField("Tipo de presentación", max_length=60, choices=canasta.TIPOS_PRESENTACION, blank=True)
    codigo_producto_sernapesca = models.CharField(
        "Código del producto en Sernapesca", max_length=12, blank=True,
        validators=[RegexValidator(r"\A\d{1,12}\Z", "Solo números, como aparece en la canasta de Sernapesca.")])
    # Dos dígitos que identifican la ruta dentro de su especie; van en el código de lote. Se asignan solos.
    codigo_lote = models.CharField("Código de ruta", max_length=2, blank=True, editable=False,
                                   validators=[RegexValidator(r"\A[0-9]{2}\Z")])

    class Meta:
        ordering = ["especie__nombre", "nombre"]
        constraints = [
            models.UniqueConstraint(fields=["especie", "nombre"], name="ruta_nombre_unico_por_especie"),
            models.UniqueConstraint(fields=["especie", "codigo_lote"], condition=~models.Q(codigo_lote=""),
                                    name="ruta_codigo_lote_unico_por_especie"),
        ]

    def __str__(self):
        return f"{self.especie} / {self.nombre}"

    def tiene_historial(self):
        return (self.partidas.exists() or self.lotes_produccion.exists()
                or EventoProceso.objects.filter(etapa_ruta__ruta=self).exists())

    @transaction.atomic
    def save(self, *args, **kwargs):
        if self.pk:
            original = RutaProceso.objects.select_for_update().get(pk=self.pk)
            if original.tiene_historial() and any(
                getattr(original, campo) != getattr(self, campo)
                for campo in ("especie_id", "nombre", "descripcion")
            ):
                raise ValidationError("Una ruta utilizada conserva su especie, nombre y descripción. Cree otra ruta.")
            if original.especie_id != self.especie_id:
                self.codigo_lote = ""  # Toma el siguiente código libre de la nueva especie.
        if not self.codigo_lote and self.especie_id:
            usados = set(RutaProceso.objects.filter(especie_id=self.especie_id).exclude(pk=self.pk)
                         .values_list("codigo_lote", flat=True))
            libre = next((f"{n:02d}" for n in range(1, 100) if f"{n:02d}" not in usados), None)
            if libre is None:
                raise ValidationError("La especie ya tiene 99 rutas: no quedan códigos de ruta libres.")
            self.codigo_lote = libre
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = {*kwargs["update_fields"], "codigo_lote"}
        super().save(*args, **kwargs)


class EtapaRutaProceso(models.Model):
    ruta = models.ForeignKey(RutaProceso, on_delete=models.CASCADE, related_name="etapas")
    tipo_proceso = models.ForeignKey(TipoProceso, on_delete=models.PROTECT, related_name="etapas_ruta")
    orden = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])

    class Meta:
        ordering = ["ruta_id", "orden"]
        constraints = [
            models.UniqueConstraint(fields=["ruta", "orden"], name="etapa_orden_unico_por_ruta"),
            models.CheckConstraint(condition=models.Q(orden__gt=0), name="etapa_orden_positivo"),
        ]

    def __str__(self):
        return f"{self.orden}. {self.tipo_proceso}"

    def clean(self):
        super().clean()
        if self.tipo_proceso_id:
            tipo = self.tipo_proceso
            if tipo.codigo == "PROCESAMIENTO":
                raise ValidationError({"tipo_proceso": "Procesamiento es el evento general, no una etapa."})
            if not tipo.activo and not (self.pk and self.ruta.partidas.exists()):
                raise ValidationError({"tipo_proceso": "Seleccione un tipo de proceso activo."})

    def _bloquear_rutas_editables(self):
        ids = {self.ruta_id}
        if self.pk:
            ids.update(EtapaRutaProceso.objects.filter(pk=self.pk).values_list("ruta_id", flat=True))
        for ruta in RutaProceso.objects.select_for_update().filter(pk__in=ids).order_by("pk"):
            if ruta.tiene_historial():
                raise ValidationError("No se pueden agregar, modificar ni borrar etapas de una ruta utilizada.")

    @transaction.atomic
    def save(self, *args, **kwargs):
        self._bloquear_rutas_editables()
        self.full_clean()
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        self._bloquear_rutas_editables()
        return super().delete(*args, **kwargs)


class UnidadFrio(models.Model):
    class TipoUnidad(models.TextChoices):
        MANTENCION = "MANTENCION", "Mantención"
        TUNEL_CONGELADO = "TUNEL_CONGELADO", "Túnel de congelado"
        ALMACENAMIENTO = "ALMACENAMIENTO", "Almacenamiento"

    nombre = models.CharField(max_length=80, unique=True)
    tipo = models.CharField(max_length=30, choices=TipoUnidad.choices)
    bodega_sernapesca = models.ForeignKey(
        BodegaSernapesca, on_delete=models.PROTECT, null=True, blank=True,
        related_name="unidades_frio", verbose_name="bodega Sernapesca",
        help_text="Bodega con que Sernapesca registra lo que se guarda en esta cámara.",
    )
    activo = models.BooleanField(default=True)
    umbral_alerta_horas = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0.01"))],
        help_text="Horas de permanencia antes de alertar. Vacío significa sin alerta configurada.",
    )

    class Meta:
        ordering = ["nombre"]
        constraints = [models.CheckConstraint(
            condition=models.Q(umbral_alerta_horas__isnull=True) | models.Q(umbral_alerta_horas__gt=0),
            name="unidad_frio_umbral_positivo",
        )]

    def __str__(self):
        return self.nombre


class EstanciaConBodega(models.Model):
    bodega_al_ingresar = models.CharField(max_length=80, blank=True, default="", editable=False)

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if self._state.adding:
            self.bodega_al_ingresar = UnidadFrio.objects.values_list(
                "bodega_sernapesca__nombre", flat=True,
            ).get(pk=self.unidad_frio_id) or ""
        return super().save(*args, **kwargs)


class EstanciaPartida(EstanciaConBodega):
    partida = models.ForeignKey(
        PartidaProceso,
        on_delete=models.PROTECT,
        related_name="estancias_frio",
    )
    unidad_frio = models.ForeignKey(
        UnidadFrio,
        on_delete=models.PROTECT,
        related_name="estancias_partidas",
    )
    fecha_hora_ingreso = models.DateTimeField()
    fecha_hora_salida = models.DateTimeField(null=True, blank=True)
    ingresado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="estancias_partida_ingresadas",
    )
    retirado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="estancias_partida_retiradas",
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(fecha_hora_salida__isnull=True)
                    | models.Q(fecha_hora_salida__gte=models.F("fecha_hora_ingreso"))
                ),
                name="estancia_partida_salida_mayor_igual_ingreso",
            ),
        ]

    def __str__(self):
        return f"Partida {self.partida_id} - {self.unidad_frio}"


class Pesaje(models.Model):
    POSTPROCESO = "POSTPROCESO"

    @property
    def tipo_visible(self):
        return "Peso final" if self.tipo == self.POSTPROCESO else self.tipo

    partida = models.ForeignKey(
        PartidaProceso,
        on_delete=models.PROTECT,
        related_name="pesajes",
    )
    evento_proceso = models.ForeignKey(
        EventoProceso,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pesajes",
    )
    tipo = models.CharField(max_length=50)
    peso_kg = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    fecha_hora_evento = models.DateTimeField()
    registrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="pesajes_registrados",
    )
    creado_en = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Pesaje {self.pk} - Partida {self.partida_id}"


class MermaProceso(models.Model):
    class Tipo(models.TextChoices):
        MERMA = "MERMA", "Merma"
        DESCARTE = "DESCARTE", "Descarte"
        PERDIDA = "PERDIDA", "Pérdida"

    tipo = models.CharField(max_length=10, choices=Tipo.choices, default=Tipo.MERMA)

    partida = models.ForeignKey(
        PartidaProceso,
        on_delete=models.PROTECT,
        related_name="mermas",
    )
    evento_proceso = models.ForeignKey(
        EventoProceso,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="mermas",
    )
    cantidad_kg = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    motivo = models.CharField(max_length=200)
    fecha_hora_evento = models.DateTimeField()
    registrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="mermas_registradas",
    )
    creado_en = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Merma {self.pk} - Partida {self.partida_id}"


class LoteProduccion(models.Model):
    bodega_al_crear = models.CharField(max_length=80, blank=True, default="", editable=False)
    codigo_recurso_lote = models.CharField(max_length=30, blank=True, default="", editable=False)
    producto_declarado = models.JSONField(null=True, blank=True, editable=False)

    def save(self, *args, **kwargs):
        if self._state.adding:
            self.bodega_al_crear = nombre_bodega_actual()
            self.codigo_recurso_lote = self.especie.codigo_sernapesca
        campos = kwargs.get("update_fields")
        if self.producto_declarado is None and self.ruta_proceso_id and (campos is None or "ruta_proceso" in campos):
            ruta = self.ruta_proceso
            self.producto_declarado = {
                "linea": ruta.linea_elaboracion, "tipo_producto": ruta.tipo_producto,
                "presentacion": ruta.presentacion, "tipo_presentacion": ruta.tipo_presentacion,
                "codigo_producto": ruta.codigo_producto_sernapesca,
            }
            if campos is not None:
                kwargs["update_fields"] = {*campos, "producto_declarado"}
        return super().save(*args, **kwargs)

    FORMATO_ANTIGUO, FORMATO_ACTUAL = 1, 2
    codigo_lote = models.CharField(max_length=80, unique=True)
    # 1: folio (5) + especie (2) + correlativo (2) + fecha. 2: folio (3) + especie (2) + ruta (2) + correlativo (2) + fecha.
    # Los lotes no cambian de código: sus etiquetas ya están impresas.
    formato_codigo = models.PositiveSmallIntegerField(default=FORMATO_ACTUAL, editable=False)
    # Los lotes anteriores a este flujo pueden no tener una ruta documentada.
    ruta_proceso = models.ForeignKey(
        RutaProceso, null=True, blank=True, on_delete=models.PROTECT,
        related_name="lotes_produccion",
    )
    especie = models.ForeignKey(
        Especie,
        on_delete=models.PROTECT,
        related_name="lotes_produccion",
    )
    fecha_elaboracion = models.DateField()
    fecha_vencimiento = models.DateField(null=True, blank=True)
    registrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="lotes_produccion_registrados",
    )
    observaciones = models.TextField(blank=True)
    creado_en = models.DateTimeField(auto_now_add=True)
    # «Dar por terminado»: lo que quedó sin encajar se registra como merma de empaque.
    terminado_en = models.DateTimeField(null=True, blank=True)
    terminado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
        related_name="lotes_terminados",
    )
    merma_cierre_kg = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0.01"))],
    )

    class Meta:
        ordering = ["-fecha_elaboracion", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=(models.Q(terminado_en__isnull=True, merma_cierre_kg__isnull=True)
                           | models.Q(terminado_en__isnull=False, merma_cierre_kg__isnull=False)),
                name="lote_terminado_con_merma",
                violation_error_message="Un lote terminado debe registrar su merma de cierre.",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(fecha_vencimiento__isnull=True)
                    | models.Q(fecha_vencimiento__gte=models.F("fecha_elaboracion"))
                ),
                name="lote_vencimiento_mayor_igual_elaboracion",
            ),
        ]

    def __str__(self):
        return self.codigo_lote

    @property
    def codigo_visible(self):
        from .lotes import presentar_codigo_lote
        return presentar_codigo_lote(self.codigo_lote, self.formato_codigo)


class ConsumoLote(models.Model):
    partida = models.ForeignKey(
        PartidaProceso,
        on_delete=models.PROTECT,
        related_name="consumos_lote",
    )
    lote_produccion = models.ForeignKey(
        LoteProduccion,
        on_delete=models.PROTECT,
        related_name="consumos",
    )
    cantidad_kg_utilizada = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=["partida", "lote_produccion"], name="consumo_unico_partida_lote",
        )]

    def __str__(self):
        return f"Partida {self.partida_id} -> {self.lote_produccion}"


class PresentacionBolsa(models.Model):
    nombre = models.CharField(max_length=80, unique=True)
    peso_nominal_kg = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ["peso_nominal_kg", "nombre"]
        constraints = [models.CheckConstraint(
            condition=models.Q(peso_nominal_kg__gt=0), name="presentacion_peso_positivo",
        )]

    def __str__(self):
        return self.nombre


class Caja(models.Model):
    identificador_qr = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    lote_produccion = models.ForeignKey(
        LoteProduccion,
        on_delete=models.PROTECT,
        related_name="cajas",
    )
    # Campos históricos: no permiten acreditar que el peso fuera neto medido.
    codigo_caja = models.CharField(max_length=100, unique=True, null=True, blank=True)
    peso_total_kg = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    # NULL significa peso físico no documentado; obligatorio en el flujo nuevo.
    peso_neto_kg = models.DecimalField(
        "peso neto real (kg)", max_digits=10, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    fecha_armado = models.DateTimeField()
    registrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="cajas_registradas",
    )
    creado_en = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Caja #{self.pk}"

    @transaction.atomic
    def save(self, *args, **kwargs):
        if self.pk:
            original = type(self).objects.select_for_update().filter(pk=self.pk).first()
            if original is not None and original.identificador_qr != self.identificador_qr:
                raise ValidationError("El identificador QR de una caja es permanente y no puede modificarse.")
        super().save(*args, **kwargs)


class ComposicionCaja(models.Model):
    caja = models.ForeignKey(
        Caja,
        on_delete=models.PROTECT,
        related_name="composiciones",
    )
    presentacion = models.ForeignKey(
        PresentacionBolsa,
        on_delete=models.PROTECT,
        related_name="composiciones_caja",
    )
    cantidad = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    peso_unitario_kg = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(cantidad__gt=0), name="composicion_cantidad_positiva"),
            models.CheckConstraint(condition=models.Q(peso_unitario_kg__gt=0), name="composicion_peso_positivo"),
            models.UniqueConstraint(
                fields=["caja", "presentacion"],
                name="composicion_caja_presentacion_unica",
            ),
        ]

    @property
    def subtotal_kg(self):
        # Es el peso unitario registrado al armar la caja, no el catálogo mutable.
        return self.cantidad * self.peso_unitario_kg

    def __str__(self):
        return f"{self.caja} - {self.cantidad} x {self.presentacion}"


class Correccion(models.Model):
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="correcciones_realizadas",
    )
    entidad_afectada = models.CharField(max_length=100)
    identificador_registro = models.CharField(max_length=100)
    campo = models.CharField(max_length=100)
    valor_anterior = models.TextField(blank=True)
    valor_nuevo = models.TextField(blank=True)
    motivo = models.TextField()
    fecha_hora = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-fecha_hora"]

    def __str__(self):
        return f"{self.entidad_afectada} {self.identificador_registro} - {self.campo}"
