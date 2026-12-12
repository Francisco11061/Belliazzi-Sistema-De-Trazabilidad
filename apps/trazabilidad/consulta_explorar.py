"""Listado navegable de la consulta de trazabilidad: encontrar un registro sin saberse su número.

Solo lee datos. Cada fila lleva a la misma ficha integral que la búsqueda por identificador.
"""
from collections import defaultdict
from decimal import Decimal

from django.db.models import Count, DecimalField, F, Max, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.inventario.models import Despacho, DetalleDespacho
from apps.inventario.selectors import cajas_con_inventario
from .consulta_integral import MODELOS, buscar_integral, enlace, exigir_consulta
from .formato import formatear_kg
from .models import DetalleRecepcion, OrigenSernapesca, Recepcion
from .selectors import lotes_con_empaque, partidas_con_situacion, presentar_partida

AYUDA_TEXTO = dict(
    origen="Folio, proveedor o embarcación",
    recepcion="Número de recepción, proveedor o folio",
    seguimiento="Identificador, especie o proveedor",
    lote="Código de lote",
    caja="Número de caja, código, QR o código de lote",
    despacho="Número, destino, país o documento",
)

COLUMNAS = dict(
    origen=("Folio Sernapesca", "Proveedor", "Especies", "Recibido", "Kilos recibidos"),
    recepcion=("Recepción", "Proveedor", "Especies", "Llegó", "Kilos recibidos"),
    seguimiento=("Seguimiento", "Especie", "Proveedor", "Situación", "Kilos iniciales"),
    lote=("Código de lote", "Especie", "Elaboración", "Vencimiento", "Cajas"),
    caja=("Caja", "Lote", "Estado", "Armado", "Peso neto"),
    despacho=("Despacho", "Destino", "Documento", "Fecha", "Cajas"),
)
DECIMAL = DecimalField(max_digits=30, decimal_places=2)


def _dia(valor):
    return timezone.localtime(valor).strftime("%d/%m/%Y") if valor else "—"


def _hora(valor):
    return timezone.localtime(valor).strftime("%H:%M") if valor else ""


def _sin_espacios(texto):
    return texto.replace(" ", "")


def _filtrar_detalles(especie, desde, hasta):
    detalles = DetalleRecepcion.objects.all()
    if especie:
        detalles = detalles.filter(especie=especie)
    if desde:
        detalles = detalles.filter(recepcion__fecha_hora_recepcion__date__gte=desde)
    if hasta:
        detalles = detalles.filter(recepcion__fecha_hora_recepcion__date__lte=hasta)
    return detalles


def explorar_integral(usuario, tipo, termino="", especie=None, desde=None, hasta=None):
    """Registros del tipo elegido, los más recientes primero, con los filtros opcionales."""
    exigir_consulta(usuario)
    q = (termino or "").strip()
    texto = Q()
    if tipo == "origen":
        consulta = OrigenSernapesca.objects.annotate(
            ultima=Max("detalles_recepcion__recepcion__fecha_hora_recepcion"))
        if especie or desde or hasta:
            consulta = consulta.filter(pk__in=_filtrar_detalles(especie, desde, hasta).values("origen_sernapesca_id"))
        texto = Q(proveedor__icontains=q) | Q(nombre_embarcacion__icontains=q)
        orden = (F("ultima").desc(nulls_last=True), "-pk")
    elif tipo == "recepcion":
        consulta = Recepcion.objects.all()
        if especie or desde or hasta:
            consulta = consulta.filter(pk__in=_filtrar_detalles(especie, desde, hasta).values("recepcion_id"))
        texto = Q(pk__in=DetalleRecepcion.objects.filter(
            Q(origen_sernapesca__proveedor__icontains=q) | Q(origen_sernapesca__folio_origen__icontains=q)
            | Q(origen_sernapesca__nombre_embarcacion__icontains=q)).values("recepcion_id"))
        orden = ("-fecha_hora_recepcion", "-pk")
    elif tipo == "seguimiento":
        consulta = partidas_con_situacion()
        if especie:
            consulta = consulta.filter(detalle_recepcion__especie=especie)
        if desde:
            consulta = consulta.filter(creado_en__date__gte=desde)
        if hasta:
            consulta = consulta.filter(creado_en__date__lte=hasta)
        texto = (Q(detalle_recepcion__especie__nombre__icontains=q)
                 | Q(detalle_recepcion__origen_sernapesca__proveedor__icontains=q))
        orden = ("-creado_en", "-pk")
    elif tipo == "lote":
        consulta = lotes_con_empaque().select_related("especie")
        if especie:
            consulta = consulta.filter(especie=especie)
        if desde:
            consulta = consulta.filter(fecha_elaboracion__gte=desde)
        if hasta:
            consulta = consulta.filter(fecha_elaboracion__lte=hasta)
        texto = Q(codigo_lote__icontains=_sin_espacios(q))
        orden = ("-fecha_elaboracion", "-pk")
    elif tipo == "caja":
        consulta = cajas_con_inventario()
        if especie:
            consulta = consulta.filter(lote_produccion__especie=especie)
        if desde:
            consulta = consulta.filter(fecha_armado__date__gte=desde)
        if hasta:
            consulta = consulta.filter(fecha_armado__date__lte=hasta)
        texto = Q(lote_produccion__codigo_lote__icontains=_sin_espacios(q))
        orden = ("-fecha_armado", "-pk")
    else:
        detalles = DetalleDespacho.objects.filter(despacho_id=OuterRef("pk")).order_by().values("despacho_id")
        consulta = Despacho.objects.annotate(
            numero_cajas=Coalesce(Subquery(detalles.annotate(n=Count("pk")).values("n")), Value(0)),
            kilos=Subquery(detalles.annotate(t=Sum("caja__peso_neto_kg", output_field=DECIMAL)).values("t"), output_field=DECIMAL),
        )
        if especie:
            consulta = consulta.filter(pk__in=DetalleDespacho.objects.filter(
                caja__lote_produccion__especie=especie).values("despacho_id"))
        if desde:
            consulta = consulta.filter(fecha_hora_despacho__date__gte=desde)
        if hasta:
            consulta = consulta.filter(fecha_hora_despacho__date__lte=hasta)
        texto = (Q(destino__icontains=q) | Q(pais_destino__icontains=q)
                 | Q(numero_documento__icontains=q) | Q(rut_destinatario__icontains=q))
        orden = ("-fecha_hora_despacho", "-pk")
    if q:
        # Lo que encuentra la búsqueda por identificador también aparece aquí.
        consulta = consulta.filter(Q(pk__in=buscar_integral(usuario, tipo, q).values("pk")) | texto)
    return consulta.order_by(*orden)


def _especies_y_kilos(detalles):
    especies, kilos = defaultdict(list), defaultdict(Decimal)
    for detalle in detalles:
        if detalle.especie.nombre not in especies[detalle.clave]:
            especies[detalle.clave].append(detalle.especie.nombre)
        kilos[detalle.clave] += detalle.peso_recepcion_kg
    return especies, kilos


def filas_explorar(tipo, registros):
    """Celdas para la página visible: (texto principal, texto secundario). La primera es el enlace."""
    registros = list(registros)
    filas = []
    if tipo in ("origen", "recepcion"):
        campo = "origen_sernapesca_id" if tipo == "origen" else "recepcion_id"
        detalles = list(DetalleRecepcion.objects.filter(**{f"{campo}__in": [r.pk for r in registros]})
                        .select_related("especie", "recepcion", "origen_sernapesca").order_by("pk"))
        for detalle in detalles:
            detalle.clave = getattr(detalle, campo)
        especies, kilos = _especies_y_kilos(detalles)
        origenes = defaultdict(list)
        for detalle in detalles:
            origenes[detalle.recepcion_id].append(detalle.origen_sernapesca)
        for r in registros:
            if tipo == "origen":
                proveedor = r.proveedor or "Proveedor sin registrar"
                barco = " · ".join(x for x in (r.nombre_embarcacion, r.caleta_desembarque) if x)
                celdas = [(r.folio_origen, ""), (proveedor, barco), (", ".join(especies[r.pk]) or "—", ""),
                          (_dia(r.ultima), _hora(r.ultima)), (formatear_kg(kilos[r.pk]), "")]
            else:
                proveedores = list(dict.fromkeys(o.proveedor for o in origenes[r.pk] if o.proveedor))
                folios = list(dict.fromkeys(o.folio_origen for o in origenes[r.pk]))
                celdas = [(f"Recepción #{r.pk}", "Folio " + ", ".join(folios) if folios else ""),
                          (", ".join(proveedores) or "Proveedor sin registrar", ""),
                          (", ".join(especies[r.pk]) or "—", ""),
                          (_dia(r.fecha_hora_recepcion), _hora(r.fecha_hora_recepcion)),
                          (formatear_kg(kilos[r.pk]), "")]
            filas.append(dict(url=enlace(tipo, r.pk), celdas=celdas))
    elif tipo == "seguimiento":
        for p in registros:
            presentar_partida(p)
            celdas = [(f"Seguimiento #{p.pk}", f"Recepción #{p.detalle_recepcion.recepcion_id}"),
                      (p.detalle_recepcion.especie.nombre, p.ruta_proceso.nombre if p.ruta_proceso_id else ""),
                      (p.proveedor, ""), (p.situacion_visible, p.ubicacion or ""),
                      (formatear_kg(p.cantidad_inicial_kg), _dia(p.creado_en))]
            filas.append(dict(url=enlace(tipo, p.pk), celdas=celdas))
    elif tipo == "lote":
        for lote in registros:
            empacado = formatear_kg(lote.peso_real_documentado) if lote.numero_cajas else ""
            celdas = [(lote.codigo_visible, ""), (lote.especie.nombre, ""),
                      (lote.fecha_elaboracion.strftime("%d/%m/%Y"), "Terminado" if lote.terminado_en else "Abierto"),
                      (lote.fecha_vencimiento.strftime("%d/%m/%Y") if lote.fecha_vencimiento else "Sin fecha", ""),
                      (str(lote.numero_cajas), empacado)]
            filas.append(dict(url=enlace(tipo, lote.pk), celdas=celdas))
    elif tipo == "caja":
        for caja in registros:
            lote = caja.lote_produccion
            ubicacion = caja.ubicacion_actual if caja.ubicacion_actual != "—" else ""
            if caja.estado_inventario == "DESPACHADA":
                ubicacion = f"Despacho #{caja.detalle_despacho.despacho_id}"
            celdas = [(f"Caja #{caja.pk}", caja.codigo_caja or ""), (lote.codigo_visible, lote.especie.nombre),
                      (caja.estado_visible, ubicacion), (_dia(caja.fecha_armado), _hora(caja.fecha_armado)),
                      (formatear_kg(caja.peso_neto_kg) if caja.peso_neto_kg is not None else "Sin peso", "")]
            filas.append(dict(url=enlace(tipo, caja.pk), celdas=celdas))
    else:
        for d in registros:
            destino = d.destino or d.pais_destino or "Destino no documentado"
            detalle_destino = " · ".join(x for x in (d.get_tipo_destino_display(), d.pais_destino if d.destino else "") if x)
            documento = " ".join(x for x in (d.tipo_documento, d.numero_documento) if x) or "Sin documento"
            kilos = formatear_kg(d.kilos) if d.kilos is not None else ""
            celdas = [(f"Despacho #{d.pk}", ""), (destino, detalle_destino), (documento, ""),
                      (_dia(d.fecha_hora_despacho), _hora(d.fecha_hora_despacho)), (str(d.numero_cajas), kilos)]
            filas.append(dict(url=enlace(tipo, d.pk), celdas=celdas))
    return filas
