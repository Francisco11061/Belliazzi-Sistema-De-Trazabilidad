"""Lecturas del dashboard. Inventario continúa siendo la fuente del stock."""
from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Avg, Case, Count, F, IntegerField, OuterRef, Prefetch, Q, Subquery, Sum, Value, When
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils import timezone

from apps.inventario.models import BajaCaja, Despacho, DetalleDespacho, EstanciaCaja
from apps.inventario.selectors import cajas_con_inventario, despachos_con_totales, resumen_inventario, totales_stock
from apps.trazabilidad.models import (Caja, ConsumoLote, DetalleRecepcion, EstanciaPartida,
                                     EventoProceso, LoteProduccion, MermaProceso, PartidaProceso, Pesaje, Recepcion, UnidadFrio)
from apps.trazabilidad.formato import formatear_duracion, formatear_kg
from apps.trazabilidad.bodegas import bodega_de_detalle, bodega_por_defecto, prefetch_bodega
from apps.trazabilidad.selectors import lotes_con_empaque

PERIODOS = (("semana", "Semana"), ("mes", "Mes"), ("ano", "Año"))


def cajas_disponibles():
    return cajas_con_inventario().filter(estado_inventario="ALMACENADA")


def resumen_stock():
    """Compatibilidad del selector anterior, ahora basado en peso real y estado oficial."""
    stock = cajas_disponibles().aggregate(**totales_stock())
    return {"total_cajas": stock["cajas"], "peso_total_kg": stock["peso_conocido"], "sin_peso": stock["sin_peso"]}


def _medianoche(dia):
    return timezone.make_aware(datetime.combine(dia, time.min), timezone.get_default_timezone())


def periodo_actual(valor, ahora):
    valor = valor if valor in dict(PERIODOS) else "semana"
    hoy = timezone.localtime(ahora, timezone.get_default_timezone()).date()
    if valor == "semana":
        inicio = hoy - timedelta(days=hoy.weekday())
        limites = [inicio + timedelta(days=n) for n in range(8)]
    elif valor == "mes":
        inicio = hoy.replace(day=1)
        fin = (inicio.replace(day=28) + timedelta(days=4)).replace(day=1)
        limites = [inicio + timedelta(days=n) for n in range((fin - inicio).days + 1)]
    else:
        limites = [date(hoy.year, mes, 1) for mes in range(1, 13)] + [date(hoy.year + 1, 1, 1)]
    etiquetas_mes = ("Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic")
    segmentos = [dict(inicio=_medianoche(a), fin=_medianoche(b),
                      etiqueta=etiquetas_mes[a.month - 1] if valor == "ano" else a.strftime("%d/%m"))
                 for a, b in zip(limites, limites[1:])]
    return dict(valor=valor, nombre=dict(PERIODOS)[valor], segmentos=segmentos,
                inicio=segmentos[0]["inicio"], fin=segmentos[-1]["fin"],
                desde=limites[0], hasta=limites[-1] - timedelta(days=1))


def _en_periodo(queryset, campo, periodo):
    return queryset.filter(**{campo + "__gte": periodo["inicio"], campo + "__lt": periodo["fin"]})


def _totales_cajas_relacionadas():
    return dict(cajas=Count("pk"), peso_conocido=Sum("caja__peso_neto_kg", default=Decimal("0.00")),
                sin_peso=Count("pk", filter=Q(caja__peso_neto_kg__isnull=True)))


def despachos_del_dia(ahora):
    hoy = timezone.localtime(ahora, timezone.get_default_timezone()).date()
    periodo = dict(inicio=_medianoche(hoy), fin=_medianoche(hoy + timedelta(days=1)))
    detalles = _en_periodo(DetalleDespacho.objects.all(), "despacho__fecha_hora_despacho", periodo)
    return dict(despachos=_en_periodo(Despacho.objects.all(), "fecha_hora_despacho", periodo).count(),
                **detalles.aggregate(**_totales_cajas_relacionadas()))


def _especie(queryset, relacion, especie):
    return queryset.filter(**{relacion: especie}) if especie else queryset


def periodo_libre(desde, hasta):
    # Máximo 31 segmentos; incluso un rango amplio evita un CASE por día.
    paso = max(1, ((hasta - desde).days + 31) // 31)
    limites = [desde + timedelta(days=n) for n in range(0, (hasta - desde).days + 1, paso)]
    limites.append(hasta + timedelta(days=1))
    segmentos = [dict(inicio=_medianoche(a), fin=_medianoche(b), etiqueta=a.strftime("%d/%m/%Y"))
                 for a, b in zip(limites, limites[1:])]
    return dict(valor="libre", nombre="Rango seleccionado", desde=desde, hasta=hasta,
                inicio=_medianoche(desde), fin=_medianoche(hasta + timedelta(days=1)), segmentos=segmentos)


def serie_despachos(periodo, especie=None):
    # Rangos aware: agrupa en SQL sin exigir tablas de zonas horarias a MySQL.
    # Los límites de cada día chileno se convierten por separado, respetando DST.
    campo = "despacho__fecha_hora_despacho"
    grupo = Case(*[When(**{campo + "__gte": s["inicio"], campo + "__lt": s["fin"]}, then=Value(i))
                   for i, s in enumerate(periodo["segmentos"])], output_field=IntegerField())
    filas = _en_periodo(_especie(DetalleDespacho.objects.all(), "caja__lote_produccion__especie", especie), campo, periodo).order_by().annotate(
        grupo=grupo).values("grupo", "caja__lote_produccion__especie__nombre").annotate(**_totales_cajas_relacionadas())
    serie = [dict(etiqueta=s["etiqueta"], cajas=0, peso_conocido=Decimal("0.00"), sin_peso=0, por_especie={})
             for s in periodo["segmentos"]]
    for fila in filas:
        tramo = serie[fila["grupo"]]
        tramo["por_especie"][fila["caja__lote_produccion__especie__nombre"]] = fila
        for campo in ("peso_conocido", "cajas", "sin_peso"):
            tramo[campo] += fila[campo]
    return serie


def _series_por_especie(grupos):
    nombres = sorted({nombre for grupo in grupos for nombre in grupo})
    resultado = []
    for nombre in nombres:
        filas = [grupo.get(nombre, {}) for grupo in grupos]
        resultado.append(dict(nombre=nombre, valores=[f.get("peso_conocido", 0) for f in filas],
                              cajas=[f.get("cajas", 0) for f in filas], sin_peso=[f.get("sin_peso", 0) for f in filas]))
    return resultado


def mermas_y_bajas(periodo, especie=None):
    filas = _en_periodo(_especie(MermaProceso.objects.all(), "partida__detalle_recepcion__especie", especie), "fecha_hora_evento", periodo).order_by().values(
        "tipo").annotate(kg=Sum("cantidad_kg"))
    por_tipo = {fila["tipo"]: fila["kg"] for fila in filas}
    mermas = [dict(tipo=tipo, nombre=nombre, kg=por_tipo.get(tipo, Decimal("0.00")))
              for tipo, nombre in MermaProceso.Tipo.choices]
    bajas = _en_periodo(_especie(BajaCaja.objects.all(), "caja__lote_produccion__especie", especie), "fecha_hora_evento", periodo).aggregate(**_totales_cajas_relacionadas())
    return mermas, bajas


def _duracion_texto(duracion):
    return formatear_duracion(duracion, menos_de_un_minuto="Menos de 1 min")


def alertas_frio(ahora, limite=10, especie=None):
    ahora = ahora.astimezone(dt_timezone.utc)
    unidades = list(UnidadFrio.objects.filter(umbral_alerta_horas__isnull=False))
    if not unidades:
        return dict(total=0, elementos=[], configuradas=0)
    condicion = Q(pk__in=[])
    for unidad in unidades:
        umbral = timedelta(seconds=int(unidad.umbral_alerta_horas * 3600))
        condicion |= Q(unidad_frio_id=unidad.pk, fecha_hora_ingreso__lt=ahora - umbral)
    # Solo las estancias que superan su umbral llegan desde SQL. Se limita cada
    # fuente antes de combinar, ordenando por ingreso más antiguo, no por especie.
    fuentes = (
        (EstanciaPartida, "partida__detalle_recepcion__especie", "seguimiento"),
        (EstanciaCaja, "caja__lote_produccion__especie", "caja"),
    )
    elementos, total = [], 0
    for modelo, relacion, tipo in fuentes:
        abiertas = _especie(modelo.objects.filter(condicion, fecha_hora_salida__isnull=True), relacion, especie)
        if tipo == "caja":
            abiertas = abiertas.filter(caja_id__in=cajas_disponibles().values("pk"))
        else:
            padres = PartidaProceso.objects.filter(partida_padre__isnull=False).values("partida_padre_id")
            abiertas = abiertas.filter(partida__estado="ACTIVA").exclude(partida_id__in=padres)
        total += abiertas.count()
        extra = ("partida__detalle_recepcion__recepcion", "partida__detalle_recepcion__origen_sernapesca") if tipo == "seguimiento" else ()
        for estancia in abiertas.select_related("unidad_frio", relacion, *extra).order_by("fecha_hora_ingreso", "pk")[:limite]:
            unidad = estancia.unidad_frio
            duracion = ahora - estancia.fecha_hora_ingreso.astimezone(dt_timezone.utc)
            exceso = duracion - timedelta(seconds=int(unidad.umbral_alerta_horas * 3600))
            if tipo == "seguimiento":
                nombre_especie = estancia.partida.detalle_recepcion.especie.nombre
                titulo = estancia.partida.procedencia
                url = reverse("trazabilidad:detalle_partida", args=[estancia.partida_id])
            else:
                nombre_especie = estancia.caja.lote_produccion.especie.nombre
                titulo = f"Caja #{estancia.caja_id}"
                url = reverse("producto_terminado:detalle_caja", args=[estancia.caja_id])
            elementos.append(dict(titulo=titulo, especie=nombre_especie, unidad=unidad, url=url,
                                  ingreso=estancia.fecha_hora_ingreso, duracion=duracion, exceso=exceso,
                                  tiempo=_duracion_texto(duracion), exceso_texto=_duracion_texto(exceso)))
    elementos.sort(key=lambda e: (e["ingreso"], e["titulo"]))
    return dict(total=total, elementos=elementos[:limite], configuradas=len(unidades))


def actividad_reciente(limite=8, especie=None):
    actividades = []
    for recepcion in _especie(Recepcion.objects.all(), "detalles__especie", especie).distinct().order_by("-creado_en", "-pk")[:limite]:
        actividades.append(dict(fecha=recepcion.creado_en, titulo=f"Recepción del {timezone.localtime(recepcion.fecha_hora_recepcion):%d/%m %H:%M} registrada",
                                url=reverse("trazabilidad:detalle_recepcion", args=[recepcion.pk])))
    for lote in _especie(LoteProduccion.objects.all(), "especie", especie).order_by("-creado_en", "-pk")[:limite]:
        actividades.append(dict(fecha=lote.creado_en, titulo=f"Lote {lote.codigo_visible} creado",
                                url=reverse("producto_terminado:detalle_lote", args=[lote.pk])))
    despachos = despachos_con_totales()
    if especie:
        despachos = despachos.filter(pk__in=DetalleDespacho.objects.filter(caja__lote_produccion__especie=especie).values("despacho_id"))
    for despacho in despachos.order_by("-creado_en", "-pk")[:limite]:
        actividades.append(dict(fecha=despacho.creado_en, titulo=f"Despacho #{despacho.pk} registrado",
                                cajas=despacho.cantidad_cajas if not especie else None, kg=despacho.peso_conocido, sin_peso=despacho.cajas_sin_peso,
                                url=reverse("inventario:detalle_despacho", args=[despacho.pk])))
    for baja in _especie(BajaCaja.objects.select_related("caja"), "caja__lote_produccion__especie", especie).order_by("-creado_en", "-pk")[:limite]:
        actividades.append(dict(fecha=baja.creado_en, titulo=f"Baja de Caja #{baja.caja_id} registrada",
                                url=reverse("producto_terminado:detalle_caja", args=[baja.caja_id])))
    return sorted(actividades, key=lambda a: (a["fecha"], a["titulo"]), reverse=True)[:limite]


def indicadores_periodo(periodo, especie=None):
    detalles = _en_periodo(_especie(DetalleRecepcion.objects.all(), "especie", especie),
                           "recepcion__fecha_hora_recepcion", periodo)
    recibido = detalles.aggregate(recepciones=Count("recepcion_id", distinct=True),
                                  kg=Sum("peso_recepcion_kg", default=Decimal("0.00")))
    primero = Pesaje.objects.filter(partida_id=OuterRef("pk"), tipo=Pesaje.POSTPROCESO).order_by("fecha_hora_evento", "pk")
    partidas = _especie(PartidaProceso.objects.all(), "detalle_recepcion__especie", especie).annotate(
        numero_pesos=Subquery(primero.order_by().values("partida_id").annotate(n=Count("pk")).values("n")),
        peso_final=Subquery(primero.values("peso_kg")[:1]), fecha_pesaje=Subquery(primero.values("fecha_hora_evento")[:1]))
    partidas = partidas.exclude(pk__in=PartidaProceso.objects.filter(partida_padre__isnull=False).values("partida_padre_id")).exclude(estado="DIVIDIDA")
    casos = _en_periodo(partidas, "fecha_pesaje", periodo)
    post = casos.filter(numero_pesos=1).aggregate(
        registros=Count("pk"), inicial=Sum("cantidad_inicial_kg", default=Decimal("0.00")),
        final=Sum("peso_final", default=Decimal("0.00")),
        superiores=Count("pk", filter=Q(peso_final__gt=F("cantidad_inicial_kg"))))
    post["incompletos"] = casos.filter(numero_pesos__gt=1).count()
    post["rendimiento"] = (post["final"] / post["inicial"] * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if post["inicial"] > 0 else None
    producidas = _en_periodo(_especie(Caja.objects.all(), "lote_produccion__especie", especie),
                             "fecha_armado", periodo).aggregate(**totales_stock())
    estancias = _en_periodo(_especie(EstanciaPartida.objects.filter(fecha_hora_salida__isnull=False),
                                    "partida__detalle_recepcion__especie", especie), "fecha_hora_salida", periodo)
    frios = {f["unidad_frio__tipo"]: f for f in estancias.order_by().values("unidad_frio__tipo").annotate(
        registros=Count("pk"), promedio=Avg(F("fecha_hora_salida") - F("fecha_hora_ingreso")))}
    eventos = _en_periodo(_especie(EventoProceso.objects.filter(fecha_hora_termino__isnull=False),
                                  "partida__detalle_recepcion__especie", especie), "fecha_hora_termino", periodo)
    # Excluir evento general evita sumar el proceso y sus etapas dos veces.
    procesos = list(eventos.exclude(tipo_proceso__codigo="PROCESAMIENTO").order_by().values("tipo_proceso__nombre").annotate(
        registros=Count("pk"), promedio=Avg(F("fecha_hora_termino") - F("fecha_hora_inicio"))))
    tiempos = [dict(nombre=nombre, **frios.get(tipo, dict(registros=0, promedio=None)))
               for tipo, nombre in (("MANTENCION", "Cámara de mantención"), ("TUNEL_CONGELADO", "Túnel de congelado"))]
    tiempos[1:1] = [dict(nombre=f["tipo_proceso__nombre"], registros=f["registros"], promedio=f["promedio"]) for f in procesos]
    for fila in tiempos:
        fila["tiempo"] = _duracion_texto(fila["promedio"]) if fila["promedio"] is not None else "Sin registros completos"
    return recibido, post, producidas, tiempos


def senal(cantidad, vacio, presente):
    return dict(estado="REVISION" if cantidad else "COMPLETADA", texto=presente if cantidad else vacio,
                borde="border-l-amber-400" if cantidad else "border-l-emerald-500")


def semaforo_operacion(pendientes, sin_peso, frio, mermas, bajas, post):
    asuntos = pendientes + sin_peso + (0 if frio["configuradas"] else 1)
    # La franja describe asuntos actuales; mermas/postproceso pertenecen al período.
    estado = (dict(estado="BAJA", texto=f'{frio["total"]} alertas críticas', borde="border-l-red-500")
              if frio["total"] else senal(asuntos, "Sin alertas activas", f"{asuntos} asuntos por revisar"))
    return dict(operacion=estado, pendientes=senal(pendientes, "Al día", "Por ingresar"),
                sin_peso=senal(sin_peso, "Al día", "Sin peso"),
                mermas=senal(sum(m["kg"] for m in mermas), "Sin merma", "Con registros"),
                bajas=senal(bajas["cajas"], "Sin bajas", "Con bajas"),
                post=senal(post["superiores"], "Sin advertencias", "Peso superior al inicial"))


def recorrido_producto(control, stock, cajas_despachadas, kg_despachados, recibido):
    """Cinco etapas del producto, calculadas con los mismos datos del resto del dashboard."""
    situacion = {fila["codigo"]: fila for fila in control["produccion"]}
    total = lambda *codigos: sum(situacion[c]["cantidad"] for c in codigos)
    enlace_proceso = situacion["EN_PROCESO"]["url"]
    return [
        dict(clave="recepcion", nombre="Recepción", cifra=recibido["recepciones"], unidad="recepciones", url=reverse("trazabilidad:lista_recepciones"),
             detalle=f'{formatear_kg(recibido["kg"])} en el período'),
        dict(clave="planta", nombre="En planta y proceso", cifra=total("DISPONIBLE", "EN_MANTENCION", "EN_PROCESO", "EN_CONGELACION", "PENDIENTE_PESAJE"),
             unidad="productos", url=enlace_proceso, detalle="Disponibles, en cámara, proceso o pesaje"),
        dict(clave="empaque", nombre="Listos para empaque", cifra=situacion["LISTA_PARA_EMPAQUE"]["cantidad"], unidad="productos",
             url=control["empaque_url"], detalle="Esperan armarse en cajas", atencion=bool(situacion["LISTA_PARA_EMPAQUE"]["cantidad"])),
        dict(clave="almacen", nombre="Almacenadas", cifra=stock["cajas"], unidad="cajas", url=control["stock_url"],
             detalle="Stock en cámaras" if stock["cajas"] else "Sin cajas almacenadas"),
        dict(clave="despacho", nombre="Despachadas", cifra=cajas_despachadas, unidad="cajas", url=control["despachos_url"],
             detalle="En el período"),
    ]


def dashboard_operacional(valor="semana", ahora=None, desde=None, hasta=None, especie=None):
    ahora = ahora or timezone.now()
    periodo = periodo_libre(desde, hasta) if desde and hasta else periodo_actual(valor, ahora)
    if desde and hasta:
        for codigo, _ in PERIODOS:
            candidato = periodo_actual(codigo, ahora)
            if (desde, hasta) == (candidato["desde"], candidato["hasta"]):
                periodo = candidato
                break
    cajas = _especie(cajas_con_inventario(), "lote_produccion__especie", especie)
    inventario = resumen_inventario(cajas)
    especies = list(inventario["por_especie"].order_by("-peso_conocido", "lote_produccion__especie__nombre"))
    serie = serie_despachos(periodo, especie)
    mermas, bajas = mermas_y_bajas(periodo, especie)
    recibido, post, producidas, tiempos = indicadores_periodo(periodo, especie)
    frio = alertas_frio(ahora, especie=especie)
    from .control_operativo import control_operativo, enlace
    control = control_operativo(cajas=cajas, inventario=inventario, periodo=periodo, ahora=ahora, especie=especie, frio=frio)
    for fila in especies:
        fila["porcentaje"] = fila["peso_conocido"] / inventario["stock"]["peso_conocido"] * 100 if inventario["stock"]["peso_conocido"] else None
        fila["url"] = enlace("inventario:lista", estado="ALMACENADA", especie=fila["lote_produccion__especie_id"])
    dona = especies[:6]
    otras = especies[6:]
    datos = dict(actualizado=ahora, periodo=periodo, periodos=PERIODOS,
                stock=inventario["stock"], pendientes=inventario["pendientes"], especies=especies,
                despachos_hoy=despachos_del_dia(ahora), serie=serie,
                cajas_periodo=sum(f["cajas"] for f in serie),
                sin_peso_periodo=sum(f["sin_peso"] for f in serie),
                kg_periodo=sum((f["peso_conocido"] for f in serie), Decimal("0.00")),
                recibido=recibido, postproceso=post, producidas=producidas, tiempos=tiempos,
                colores=semaforo_operacion(inventario["pendientes"], inventario["stock"]["sin_peso"], frio, mermas, bajas, post),
                mermas=mermas, bajas=bajas, frio=frio, actividad=actividad_reciente(especie=especie),
                graficos={
                    "despachos": {"labels": [f["etiqueta"] for f in serie], "valores": [f["peso_conocido"] for f in serie]},
                })
    datos.update(control)
    datos["recorrido"] = recorrido_producto(control, inventario["stock"], sum(f["cajas"] for f in serie), sum((f["peso_conocido"] for f in serie), Decimal("0.00")), recibido)
    datos["alerta_frio"] = frio["elementos"][0] if frio["total"] else None
    if otras:
        dona.append({
            "lote_produccion__especie__nombre": "Otras",
            **{campo: sum(f[campo] for f in otras) for campo in ("peso_conocido", "cajas", "sin_peso")},
        })
    datos["graficos"]["especies"] = {
        "labels": [f["lote_produccion__especie__nombre"] for f in dona],
        "valores": [f["peso_conocido"] for f in dona],
        "cajas": [f["cajas"] for f in dona],
        "sin_peso": [f["sin_peso"] for f in dona],
    }
    for clave, filas, nombre in (("ranking", control["ranking"], "caja__lote_produccion__especie__nombre"),
                                 ("camaras", control["camaras"], "nombre_unidad_abierta")):
        datos["graficos"][clave] = dict(labels=[f[nombre] for f in filas], valores=[f["peso_conocido"] for f in filas],
            cajas=[f["cajas"] for f in filas], sin_peso=[f["sin_peso"] for f in filas])
    datos["graficos"]["despachos"]["sin_peso"] = [f["sin_peso"] for f in serie]
    datos["graficos"]["despachos"]["cajas"] = [f["cajas"] for f in serie]
    datos["graficos"]["despachos"]["series"] = _series_por_especie([f["por_especie"] for f in serie])
    datos["graficos"]["camaras"]["series"] = _series_por_especie([f["por_especie"] for f in control["camaras"]])
    datos["paneles_graficos"] = []
    for clave, titulo, ambito, filas, campo, url in (
        ("especies", "Distribución del stock por especie", "Actual", especies, "lote_produccion__especie__nombre", control["stock_url"]),
        ("ranking", "Top 5 de especies despachadas", "Período", control["ranking"], "caja__lote_produccion__especie__nombre", control["despachos_url"]),
        ("camaras", "Stock por cámara", "Actual", control["camaras"], "nombre_unidad_abierta", control["stock_url"]),
        ("despachos", "Evolución de despachos", "Período", serie, "etiqueta", control["despachos_url"]),
    ):
        datos["paneles_graficos"].append(dict(clave=clave, titulo=titulo, ambito=ambito, url=url,
            tiene_peso=any(f["peso_conocido"] > 0 for f in filas),
            filas=[dict(f, etiqueta=f[campo]) for f in filas]))
    return datos


def _rango_reporte(queryset, campo, inicio, fin, fecha_sin_hora=False):
    if fecha_sin_hora:
        queryset = queryset.filter(**{campo + "__lte": fin})
        return queryset.filter(**{campo + "__gte": inicio}) if inicio else queryset
    queryset = queryset.filter(**{campo + "__lt": _medianoche(fin + timedelta(days=1))})
    return queryset.filter(**{campo + "__gte": _medianoche(inicio)}) if inicio else queryset


def _abastecimiento_reporte(inicio, fin):
    return _rango_reporte(DetalleRecepcion.objects.select_related(
        "recepcion__registrado_por", "origen_sernapesca", "especie"
    ).prefetch_related(*prefetch_bodega()), "recepcion__fecha_hora_recepcion", inicio, fin).order_by("recepcion__fecha_hora_recepcion", "recepcion_id", "pk")


def _produccion_reporte(inicio, fin):
    return _rango_reporte(lotes_con_empaque(), "fecha_elaboracion", inicio, fin, True).order_by("fecha_elaboracion", "pk")


def _destino_reporte(inicio, fin):
    return _rango_reporte(DetalleDespacho.objects.select_related(
        "despacho__registrado_por", "caja__lote_produccion__especie", "caja__lote_produccion__ruta_proceso"
    ), "despacho__fecha_hora_despacho", inicio, fin).order_by("despacho__fecha_hora_despacho", "despacho_id", "caja_id")


def resumen_reporte_sernapesca(inicio, fin, operacion=""):
    fuentes = dict(abastecimiento=_abastecimiento_reporte, produccion=_produccion_reporte, destino=_destino_reporte)
    return {clave: selector(inicio, fin).count() for clave, selector in fuentes.items() if not operacion or clave == operacion}


def datos_operacion_reporte(inicio, fin, operacion):
    fuentes = dict(abastecimiento=("Abastecimiento", obtener_abastecimiento_reporte),
                   produccion=("Producción", obtener_produccion_reporte), destino=("Destino", obtener_destino_reporte))
    nombre, selector = fuentes[operacion]
    return {nombre: selector(inicio, fin)}


def _usuario_reporte(usuario):
    nombre = usuario.get_full_name()
    return f"{usuario.username} ({nombre})" if nombre else usuario.username


def _aportes_reporte(referencias=False):
    aportes = ConsumoLote.objects.select_related("partida__detalle_recepcion__origen_sernapesca").order_by("partida_id")
    if referencias:
        aportes = aportes.prefetch_related(
            Prefetch("partida__pesajes", queryset=Pesaje.objects.filter(tipo=Pesaje.POSTPROCESO), to_attr="pesajes_reporte"),
            Prefetch("partida__mermas", queryset=MermaProceso.objects.all(), to_attr="mermas_reporte"),
        )
    return aportes


def _folios_reporte(aportes):
    origenes = {a.partida.detalle_recepcion.origen_sernapesca_id:
                a.partida.detalle_recepcion.origen_sernapesca.folio_origen for a in aportes}
    if not origenes:
        return ""
    if len(origenes) == 1:
        return next(iter(origenes.values()))
    return "Múltiples orígenes históricos: " + "; ".join(
        f"Origen #{pk}: {folio}" for pk, folio in sorted(origenes.items())
    )


TONELADA_KG = Decimal("1000")


def _toneladas(kg):
    """Kilos a toneladas con tres decimales, como se declaran en Sernapesca."""
    return (kg / TONELADA_KG).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def _porcentaje_diferencia(recibido, origen):
    if not origen:
        return None
    return ((recibido - origen) * 100 / origen).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def obtener_abastecimiento_reporte(inicio, fin):
    filas = []
    defecto = bodega_por_defecto()
    for detalle in _abastecimiento_reporte(inicio, fin):
        recepcion, origen = detalle.recepcion, detalle.origen_sernapesca
        filas.append(dict(recepcion=recepcion.pk, fecha=recepcion.fecha_hora_recepcion, folio=origen.folio_origen,
                          tipo_origen=origen.tipo_origen, agente=origen.codigo_agente, proveedor=origen.proveedor,
                          codigo_recurso=detalle.especie.codigo_sernapesca, especie=detalle.especie.nombre,
                          fecha_desembarque=origen.fecha_desembarque,
                          toneladas_origen=_toneladas(detalle.peso_origen_kg),
                          toneladas_aceptadas=_toneladas(detalle.peso_recepcion_kg),
                          porcentaje_diferencia=_porcentaje_diferencia(detalle.peso_recepcion_kg, detalle.peso_origen_kg),
                          bodega=bodega_de_detalle(detalle, defecto).nombre,
                          peso_origen=detalle.peso_origen_kg, peso_recibido=detalle.peso_recepcion_kg,
                          diferencia=detalle.peso_recepcion_kg - detalle.peso_origen_kg,
                          usuario=_usuario_reporte(recepcion.registrado_por), observaciones=recepcion.observaciones))
    return filas


def _producto_ruta(ruta):
    """Clasificación Sernapesca del producto, tomada de la ruta del lote."""
    if not ruta:
        return dict(linea="", tipo_producto="", presentacion="", tipo_presentacion="", codigo_producto="")
    return dict(linea=ruta.linea_elaboracion, tipo_producto=ruta.tipo_producto, presentacion=ruta.presentacion,
                tipo_presentacion=ruta.tipo_presentacion, codigo_producto=ruta.codigo_producto_sernapesca)


def _bodega_lote(lote, defecto):
    """Bodegas de las cámaras donde entró primero cada caja del lote; sin cajas guardadas, la por defecto."""
    nombres = set()
    for caja in lote.cajas.all():
        estancias = [e for e in caja.estancias_reporte if e.unidad_frio.bodega_sernapesca_id]
        if estancias:
            nombres.add(estancias[0].unidad_frio.bodega_sernapesca.nombre)
    if nombres:
        return "; ".join(sorted(nombres))
    return defecto.nombre if defecto else ""


def obtener_produccion_reporte(inicio, fin):
    from apps.inventario.models import EstanciaCaja
    sin_peso = Caja.objects.filter(lote_produccion_id=OuterRef("pk"), peso_neto_kg__isnull=True).order_by().values(
        "lote_produccion_id").annotate(n=Count("pk")).values("n")
    lotes = _produccion_reporte(inicio, fin).select_related("ruta_proceso").annotate(
        cajas_sin_peso=Coalesce(Subquery(sin_peso), Value(0))).prefetch_related(
        Prefetch("consumos", queryset=_aportes_reporte(referencias=True), to_attr="aportes_reporte"),
        Prefetch("cajas__estancias_inventario", to_attr="estancias_reporte", queryset=EstanciaCaja.objects.select_related(
            "unidad_frio__bodega_sernapesca").order_by("fecha_hora_ingreso", "pk")),
    )
    defecto = bodega_por_defecto()
    filas = []
    for lote in lotes:
        aportes = lote.aportes_reporte
        partidas = {a.partida_id: a.partida for a in aportes}
        pesos = [p.pesajes_reporte[0].peso_kg for p in partidas.values() if len(p.pesajes_reporte) == 1]
        sin_pesaje = [str(pk) for pk, p in partidas.items() if not p.pesajes_reporte]
        ambiguos = [str(pk) for pk, p in partidas.items() if len(p.pesajes_reporte) > 1]
        mermas = {tipo: Decimal("0.00") for tipo in MermaProceso.Tipo.values}
        for partida in partidas.values():
            for merma in partida.mermas_reporte:
                if merma.tipo in mermas:
                    mermas[merma.tipo] += merma.cantidad_kg
        notas = []
        if not partidas:
            notas.append("Sin seguimientos documentados.")
        if sin_pesaje:
            notas.append("Sin peso postproceso: seguimientos " + ", ".join(sin_pesaje) + ".")
        if ambiguos:
            notas.append("Pesajes postproceso ambiguos excluidos: seguimientos " + ", ".join(ambiguos) + ".")
        elaborado = lote.total_asignado - (lote.merma_cierre_kg or Decimal("0"))
        filas.append(dict(fecha=lote.fecha_elaboracion, lote=lote.codigo_lote, folio=_folios_reporte(aportes),
                          especie=lote.especie.nombre, **_producto_ruta(lote.ruta_proceso),
                          toneladas=_toneladas(elaborado), bodega=_bodega_lote(lote, defecto),
                          codigo_recurso=lote.especie.codigo_sernapesca,
                          toneladas_materia_prima=_toneladas(sum((p.cantidad_inicial_kg for p in partidas.values()),
                                                                 Decimal("0"))) if partidas else None,
                          ruta=lote.ruta_proceso.nombre if lote.ruta_proceso else "",
                          seguimientos=", ".join(str(pk) for pk in partidas),
                          postproceso=sum(pesos, Decimal("0.00")) if pesos else None,
                          asignado=lote.total_asignado, merma=mermas["MERMA"] if partidas else None,
                          descarte=mermas["DESCARTE"] if partidas else None, perdida=mermas["PERDIDA"] if partidas else None,
                          cajas=lote.numero_cajas, empacado=lote.peso_real_documentado, sin_peso=lote.cajas_sin_peso,
                          vencimiento=lote.fecha_vencimiento, usuario=_usuario_reporte(lote.registrado_por),
                          observaciones=lote.observaciones, notas=" ".join(notas)))
    return filas


def obtener_destino_reporte(inicio, fin):
    detalles = _destino_reporte(inicio, fin).prefetch_related(
        Prefetch("caja__lote_produccion__consumos", queryset=_aportes_reporte(), to_attr="aportes_reporte")
    )
    filas = []
    for detalle in detalles:
        despacho, caja = detalle.despacho, detalle.caja
        lote = caja.lote_produccion
        filas.append(dict(despacho=despacho.pk, fecha=despacho.fecha_hora_despacho,
                          tipo_destino=despacho.get_tipo_destino_display(), destinatario=despacho.destino,
                          rut=despacho.rut_destinatario, pais=despacho.pais_destino,
                          tipo_documento=despacho.tipo_documento, numero_documento=despacho.numero_documento,
                          fecha_documento=despacho.fecha_documento, caja=caja.pk, lote=lote.codigo_lote,
                          especie=lote.especie.nombre, **_producto_ruta(lote.ruta_proceso),
                          toneladas=_toneladas(caja.peso_neto_kg) if caja.peso_neto_kg is not None else None,
                          peso=caja.peso_neto_kg,
                          folio=_folios_reporte(lote.aportes_reporte), usuario=_usuario_reporte(despacho.registrado_por),
                          observaciones=despacho.observaciones))
    return filas
