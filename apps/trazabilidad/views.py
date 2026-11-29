from django.utils.http import url_has_allowed_host_and_scheme
from collections import Counter
from decimal import Decimal
from datetime import datetime, time

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Max, Q
from django.http import HttpResponse
from django.views.decorators.cache import never_cache
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from apps.usuarios.permisos import jefe_o_encargada_requerido, jefe_requerido, personal_operativo_requerido
from config.errores import respuesta_error

from .forms import EspecieRecibidaFormSet, OrigenRecepcionForm, RecepcionFiltroForm, RecepcionForm
from .models import Correccion, EtapaRutaProceso, OrigenSernapesca, PartidaProceso, Recepcion
from .services import registrar_recepcion, corregir_recepcion as corregir_recepcion_service
from .bodegas import bodega_de_detalle, bodega_por_defecto, prefetch_bodega
from .constantes import ETIQUETAS_CAMPOS_RECEPCION
from .permisos_correccion import puede_corregir
from .formato import formatear_kg, formatear_valor_correccion
from .forms import EspecieCorreccionFormSet, MotivoCorreccionForm, RecepcionCorreccionForm
from .forms import CantidadPartidaForm, EnviarMantencionForm, PartidaFiltroForm
from .selectors import partidas_con_situacion, presentar_partida, recepcion_con_actividad
from .services import enviar_a_mantencion, iniciar_procesamiento, retirar_de_mantencion
from .forms import IniciarProcesamientoForm, RutaPartidaForm, TunelPartidaForm
from .selectors import resumen_procesamiento
from .services import (
    asignar_ruta_proceso, enviar_a_tunel, finalizar_etapa_proceso, finalizar_y_seguir,
    iniciar_etapa_proceso, retirar_de_tunel,
)
from .forms import PesoPostprocesoForm, MermaProcesoForm
from .forms import CrearLoteForm, AgregarConsumoLoteForm, LoteFiltroForm
from .selectors import partidas_con_disponibilidad, puede_asignar_lote, lotes_con_totales
from .seguimiento_operativo import CATEGORIAS, seguimientos_operativos
from .services import crear_lote_produccion, agregar_consumo_lote, dar_por_terminada_partida, dar_por_terminado_lote
from .forms import ComposicionCajaFormSet, CajaFiltroForm, CajaForm, SeleccionarLoteCajaForm
from .constantes import CAMPOS_EMBARCACION, ORIGEN_COMERCIALIZADORA, ORIGEN_EMBARCACION, PESO_MAXIMO_CAJA_KG
from .models import LoteProduccion, PresentacionBolsa
from .selectors import lotes_con_empaque, cajas_con_peso, puede_crear_caja, puede_terminar_lote, puede_terminar_partida
from .selectors import cajas_con_trazabilidad
from .selectors import origen_unico_lote
from .models import Caja
from .qr import generar_png_qr_caja
from apps.inventario.selectors import almacenamiento_caja, cajas_con_inventario
from apps.usuarios.permisos import tiene_rol, ROL_JEFE, ROL_ENCARGADA
from .services import crear_caja as crear_caja_service
from .selectors import resumen_pesajes_mermas, ADVERTENCIA_PESO_SUPERIOR
from .services import (
    registrar_peso_postproceso as registrar_peso_postproceso_service,
    registrar_merma_proceso as registrar_merma_proceso_service,
)


@jefe_o_encargada_requerido
def lista_recepciones(request):
    recepciones = Recepcion.objects.select_related("registrado_por").prefetch_related(
        "detalles__especie",
        "detalles__origen_sernapesca",
    )
    filtro = RecepcionFiltroForm(request.GET)
    filtros_activos = any(request.GET.get(campo, "").strip() for campo in filtro.fields)
    if filtro.is_valid():
        datos = filtro.cleaned_data
        q = datos["q"]
        if q:
            busqueda = Q(detalles__origen_sernapesca__folio_origen__icontains=q) | Q(
                detalles__origen_sernapesca__proveedor__icontains=q
            )
            if q.isdecimal():
                try:
                    pk = int(q)
                except ValueError:
                    pass  # Una cadena numérica excesiva sigue siendo texto de búsqueda.
                else:
                    busqueda |= Q(pk=pk)
            recepciones = recepciones.filter(busqueda)
        if datos["especie"]:
            recepciones = recepciones.filter(detalles__especie=datos["especie"])
        if datos["fecha_desde"]:
            inicio = timezone.make_aware(datetime.combine(datos["fecha_desde"], time.min))
            recepciones = recepciones.filter(fecha_hora_recepcion__gte=inicio)
        if datos["fecha_hasta"]:
            fin = timezone.make_aware(datetime.combine(datos["fecha_hasta"], time.max))
            recepciones = recepciones.filter(fecha_hora_recepcion__lte=fin)
        if datos["registrado_por"]:
            recepciones = recepciones.filter(registrado_por=datos["registrado_por"])
    else:
        recepciones = recepciones.none()

    recepciones = recepciones.distinct().order_by("-fecha_hora_recepcion", "-pk")
    page_obj = Paginator(recepciones, 10).get_page(request.GET.get("page"))
    for recepcion in page_obj.object_list:
        detalles = list(recepcion.detalles.all())
        recepcion.proveedores = ", ".join(dict.fromkeys(
            d.origen_sernapesca.proveedor for d in detalles if d.origen_sernapesca.proveedor)) or "Sin proveedor registrado"
        recepcion.especies = ", ".join(dict.fromkeys(d.especie.nombre for d in detalles))
        recepcion.kg_recibidos = sum((d.peso_recepcion_kg for d in detalles), Decimal("0"))
    parametros = request.GET.copy()
    parametros.pop("page", None)

    def enlace_pagina(numero):
        consulta = parametros.copy()
        consulta["page"] = numero
        return "?" + consulta.urlencode()

    return render(
        request,
        "trazabilidad/recepciones/lista.html",
        {
            "filtro": filtro,
            "filtros_activos": filtros_activos,
            "page_obj": page_obj,
            "recepciones": page_obj.object_list,
            "pagina_anterior": enlace_pagina(page_obj.previous_page_number()) if page_obj.has_previous() else None,
            "pagina_siguiente": enlace_pagina(page_obj.next_page_number()) if page_obj.has_next() else None,
        },
    )


def _contexto_origen_recepcion():
    """Barcos y proveedores ya usados, con los datos de su última recepción, para completar el formulario."""
    filas = OrigenSernapesca.objects.filter(
        tipo_origen__in=[ORIGEN_EMBARCACION, ORIGEN_COMERCIALIZADORA], detalles_recepcion__isnull=False,
    ).annotate(ultima=Max("detalles_recepcion__recepcion__fecha_hora_recepcion")).order_by("-ultima", "-pk").values(
        "tipo_origen", "nombre_embarcacion", "matricula_embarcacion", "rpa_embarcacion",
        "caleta_desembarque", "codigo_agente", "proveedor", "ultima",
    )
    barcos, proveedores = {}, {}
    for fila in filas:  # De la más reciente a la más antigua: la primera de cada barco o proveedor manda.
        fecha = timezone.localtime(fila["ultima"]).date().isoformat()
        if fila["tipo_origen"] == ORIGEN_EMBARCACION and fila["nombre_embarcacion"].strip():
            clave = (fila["nombre_embarcacion"].strip().lower(), fila["matricula_embarcacion"], fila["rpa_embarcacion"])
            barcos.setdefault(clave, {
                "nombre_embarcacion": fila["nombre_embarcacion"], "matricula_embarcacion": fila["matricula_embarcacion"],
                "rpa_embarcacion": fila["rpa_embarcacion"], "caleta_desembarque": fila["caleta_desembarque"],
                "codigo_agente": fila["codigo_agente"], "fecha": fecha,
            })
        elif fila["tipo_origen"] == ORIGEN_COMERCIALIZADORA and fila["proveedor"].strip():
            proveedores.setdefault(fila["proveedor"].strip().lower(), {
                "proveedor": fila["proveedor"], "codigo_agente": fila["codigo_agente"], "fecha": fecha,
            })
    return {
        "tipo_embarcacion": ORIGEN_EMBARCACION,
        "embarcaciones_guardadas": sorted(barcos.values(), key=lambda b: b["nombre_embarcacion"].lower()),
        "proveedores_guardados": sorted(proveedores.values(), key=lambda p: p["proveedor"].lower()),
    }


@jefe_o_encargada_requerido
def nueva_recepcion(request):
    if request.method == "POST":
        form = RecepcionForm(request.POST)
        origen = OrigenRecepcionForm(request.POST)
        especies = EspecieRecibidaFormSet(request.POST, prefix="especies")
        form_valido = form.is_valid()
        origen_valido = origen.is_valid()
        especies_validas = especies.is_valid()
        if form_valido and origen_valido and especies_validas:
            datos_detalles = [
                {
                    "especie": detalle.cleaned_data["especie"],
                    "peso_origen_kg": detalle.cleaned_data["peso_origen_kg"],
                    "peso_recepcion_kg": detalle.cleaned_data["peso_recepcion_kg"],
                }
                for detalle in especies
                if detalle.cleaned_data and not detalle.cleaned_data.get("DELETE", False)
            ]
            try:
                recepcion = registrar_recepcion(
                    fecha_hora_recepcion=form.cleaned_data["fecha_hora_recepcion"],
                    registrado_por=request.user,
                    origen=origen.cleaned_data,
                    detalles=datos_detalles,
                    observaciones=form.cleaned_data["observaciones"],
                )
            except ValidationError as error:
                form.add_error(None, error.messages)
            else:
                messages.success(request, "Recepción registrada.")
                return redirect("trazabilidad:detalle_recepcion", pk=recepcion.pk)
    else:
        form = RecepcionForm(initial={"fecha_hora_recepcion": timezone.localtime()})
        origen = OrigenRecepcionForm(initial={"fecha_desembarque": timezone.localdate()})
        especies = EspecieRecibidaFormSet(prefix="especies")

    return render(
        request,
        "trazabilidad/recepciones/nueva.html",
        {"form": form, "origen": origen, "especies": especies, **_contexto_origen_recepcion()},
    )


@jefe_o_encargada_requerido
def detalle_recepcion(request, pk):
    recepcion = get_object_or_404(
        Recepcion.objects.select_related("registrado_por").prefetch_related(
            "detalles__especie",
            "detalles__origen_sernapesca",
            *prefetch_bodega("detalles__"),
        ),
        pk=pk,
    )
    # Use the prefetched details; preserve all origins on historical receptions.
    detalles = list(recepcion.detalles.all())
    defecto = bodega_por_defecto()
    for detalle in detalles:
        detalle.bodega_calculada = bodega_de_detalle(detalle, defecto)
    origenes = list({
        detalle.origen_sernapesca_id: detalle.origen_sernapesca
        for detalle in detalles
    }.values())
    historial = Correccion.objects.filter(
        Q(entidad_afectada="Recepcion", identificador_registro=str(recepcion.pk))
        | Q(entidad_afectada="OrigenSernapesca", identificador_registro__in=[str(o.pk) for o in origenes])
        | Q(entidad_afectada="DetalleRecepcion", identificador_registro__in=[str(d.pk) for d in detalles])
    ).select_related("usuario").order_by("-fecha_hora", "-pk")
    for entrada in historial:
        entrada.campo_visible = ETIQUETAS_CAMPOS_RECEPCION.get(entrada.campo, "Campo corregido")
        entrada.anterior_visible = formatear_valor_correccion(entrada.campo, entrada.valor_anterior)
        entrada.nuevo_visible = formatear_valor_correccion(entrada.campo, entrada.valor_nuevo)
    return render(
        request,
        "trazabilidad/recepciones/detalle.html",
        {"recepcion": recepcion, "detalles": detalles, "origenes": origenes, "historial": historial},
    )


@jefe_o_encargada_requerido
def corregir_recepcion(request, pk):
    recepcion = get_object_or_404(
        Recepcion.objects.prefetch_related("detalles__especie", "detalles__origen_sernapesca"), pk=pk,
    )
    if not puede_corregir(request.user, recepcion.registrado_por_id, recepcion.creado_en):
        raise PermissionDenied
    detalles = sorted(recepcion.detalles.all(), key=lambda detalle: detalle.pk)
    origenes = {detalle.origen_sernapesca_id for detalle in detalles}
    if len(origenes) != 1:
        return render(request, "trazabilidad/recepciones/corregir.html", {
            "recepcion": recepcion,
            "error_estructura": (
                "Esta recepción utiliza una estructura histórica que no puede corregirse "
                "desde este formulario simplificado."
            ),
        })
    origen_actual = detalles[0].origen_sernapesca
    procesada = recepcion_con_actividad(recepcion)
    datos = request.POST if request.method == "POST" else None
    form = RecepcionCorreccionForm(datos, initial={
        "fecha_hora_recepcion": timezone.localtime(recepcion.fecha_hora_recepcion),
        "observaciones": recepcion.observaciones,
    })
    origen = OrigenRecepcionForm(datos, initial={
        campo: getattr(origen_actual, campo)
        for campo in ("folio_origen", "tipo_origen", "codigo_agente", "proveedor", *CAMPOS_EMBARCACION)
    })
    especies = EspecieCorreccionFormSet(
        datos, prefix="especies", detalle_ids=[d.pk for d in detalles],
        initial=[{
            "detalle_id": d.pk, "especie": d.especie_id,
            "peso_origen_kg": d.peso_origen_kg, "peso_recepcion_kg": d.peso_recepcion_kg,
        } for d in detalles],
        form_kwargs={"bloqueada": procesada},
    )
    motivo = MotivoCorreccionForm(datos)
    if request.method == "POST":
        validos = [form.is_valid(), origen.is_valid(), especies.is_valid(), motivo.is_valid()]
        if all(validos):
            try:
                corregir_recepcion_service(
                    recepcion=recepcion, usuario=request.user,
                    fecha_hora_recepcion=form.cleaned_data["fecha_hora_recepcion"],
                    observaciones=form.cleaned_data["observaciones"],
                    origen=origen.cleaned_data,
                    detalles=[especie.cleaned_data for especie in especies],
                    motivo=motivo.cleaned_data["motivo"],
                )
            except ValidationError as error:
                form.add_error(None, error.messages)
            else:
                messages.success(request, "Recepción corregida.")
                return redirect("trazabilidad:detalle_recepcion", pk=recepcion.pk)
    return render(request, "trazabilidad/recepciones/corregir.html", {
        "recepcion": recepcion, "form": form, "origen": origen, "especies": especies,
        "motivo": motivo, "procesada": procesada,
        **_contexto_origen_recepcion(),
    })


@personal_operativo_requerido
def lista_partidas(request):
    vista_inicial = "tarjetas" if not request.user.is_superuser and request.user.rol.codigo == "OPERARIA" else "tabla"
    vista = request.GET.get("vista", vista_inicial)
    if vista not in ("tarjetas", "tabla"):
        vista = vista_inicial
    categoria = request.GET.get("categoria", "atender")
    if categoria not in dict(CATEGORIAS) and categoria != "todos":
        categoria = "atender"
    partidas = seguimientos_operativos()
    filtro = PartidaFiltroForm(request.GET)
    if filtro.is_valid():
        texto = filtro.cleaned_data["q"].strip()
        if texto:
            busqueda = (Q(detalle_recepcion__especie__nombre__icontains=texto)
                        | Q(detalle_recepcion__origen_sernapesca__proveedor__icontains=texto)
                        | Q(detalle_recepcion__origen_sernapesca__folio_origen__icontains=texto))
            if texto.isdecimal() and len(texto) < 19:
                # Quien conoce el número interno puede seguir usándolo.
                busqueda |= Q(pk=int(texto)) | Q(detalle_recepcion__recepcion_id=int(texto))
            partidas = partidas.filter(busqueda)
        for campo, lookup in (
            ("partida", "pk"), ("recepcion", "detalle_recepcion__recepcion_id"),
            ("especie", "detalle_recepcion__especie"), ("situacion", "situacion"),
        ):
            if filtro.cleaned_data[campo]:
                partidas = partidas.filter(**{lookup: filtro.cleaned_data[campo]})
    else:
        partidas = partidas.none()
    # Contar en Python sobre las activas: agrupar o filtrar por estas anotaciones en SQL es muy lento.
    # Una partida dividida, consumida o cerrada siempre está en el historial.
    cantidades = Counter(partidas.filter(estado=PartidaProceso.Estado.ACTIVA).order_by()
                         .values_list("categoria_operativa", flat=True))
    cantidades["historial"] += partidas.exclude(estado=PartidaProceso.Estado.ACTIVA).count()
    categorias = []
    for codigo, nombre in CATEGORIAS:
        parametros = request.GET.copy()
        parametros["categoria"] = codigo
        parametros.pop("page", None)
        categorias.append({"codigo": codigo, "nombre": nombre, "cantidad": cantidades.get(codigo, 0),
                           "url": "?" + parametros.urlencode(), "activa": codigo == categoria})
    seleccion = partidas.filter(estado="ACTIVA", tiene_hijas=False) if categoria == "todos" else partidas.filter(categoria_operativa=categoria)
    if categoria == "todos":
        categorias.append({"codigo": "todos", "nombre": "Situación actual", "cantidad": seleccion.count(), "url": "?" + request.GET.urlencode(), "activa": True})
    paginador = Paginator(seleccion, 10)
    if categoria != "todos":
        paginador.count = cantidades.get(categoria, 0)  # Ya contado arriba; evita otro COUNT lento.
    pagina = paginador.get_page(request.GET.get("page"))
    pagina.object_list = [presentar_partida(p) for p in pagina.object_list]
    for partida in pagina.object_list:
        partida.puede_asignar_lote = puede_asignar_lote(partida)
        if partida.revision_operativa:
            partida.situacion_visible = "Requiere revisión"
            partida.puede_registrar_merma = False
        elif partida.situacion == "LISTA_PARA_EMPAQUE" and partida.categoria_operativa == "historial":
            partida.situacion_visible = "Asignado por completo"

    def enlace_vista(seleccion):
        parametros = request.GET.copy()
        parametros["vista"] = seleccion
        return "?" + parametros.urlencode()

    def enlace(numero):
        parametros = request.GET.copy()
        parametros["vista"] = vista
        parametros["page"] = numero
        return "?" + parametros.urlencode()

    return render(request, "trazabilidad/partidas/lista.html", {
        "filtro": filtro, "page_obj": pagina, "categoria": categoria, "categorias": categorias,
        "vista": vista, "vista_tarjetas": enlace_vista("tarjetas"), "vista_tabla": enlace_vista("tabla"),
        "mostrar_ubicacion": any(p.ubicacion for p in pagina.object_list),
        "pagina_anterior": enlace(pagina.previous_page_number()) if pagina.has_previous() else None,
        "pagina_siguiente": enlace(pagina.next_page_number()) if pagina.has_next() else None,
    })


@personal_operativo_requerido
def detalle_partida(request, pk):
    partida = presentar_partida(get_object_or_404(partidas_con_disponibilidad(), pk=pk))
    if partida.situacion == "LISTA_PARA_EMPAQUE" and partida.tiene_consumos and partida.disponible_lote_kg == 0:
        partida.situacion_visible = "Asignado por completo"
    estancias = list(partida.estancias_frio.select_related("unidad_frio", "ingresado_por", "retirado_por").order_by("fecha_hora_ingreso", "pk"))
    eventos = list(partida.eventos.select_related("tipo_proceso", "iniciado_por", "finalizado_por").order_by("fecha_hora_inicio", "pk"))
    # Una sola línea de tiempo: proceso, etapas y frío en el orden en que ocurrieron.
    actividad = sorted([("evento", e.fecha_hora_inicio, e) for e in eventos]
                       + [("frio", e.fecha_hora_ingreso, e) for e in estancias], key=lambda item: item[1])
    padre = None
    if partida.partida_padre_id:
        padre = PartidaProceso.objects.select_related(
            "detalle_recepcion__especie", "detalle_recepcion__recepcion", "detalle_recepcion__origen_sernapesca",
        ).get(pk=partida.partida_padre_id)
    return render(request, "trazabilidad/partidas/detalle.html", {
        "partida": partida,
        **resumen_pesajes_mermas(partida),
        "puede_asignar_lote": puede_asignar_lote(partida),
        "puede_terminar": puede_terminar_partida(partida),
        "consumos_lotes": partida.consumos_lote.select_related("lote_produccion").order_by("pk"),
        "padre": padre,
        "hijas": partida.subpartidas.order_by("pk"),
        "estancias": estancias,
        "eventos": eventos,
        "actividad": [dict(tipo=tipo, registro=registro) for tipo, _, registro in actividad],
    })


@personal_operativo_requerido
@require_http_methods(["GET", "POST"])
def operar_partida(request, pk, operacion):
    partida = presentar_partida(get_object_or_404(partidas_con_situacion(), pk=pk))
    opciones = {
        "mantencion": ("Guardar en cámara", "DISPONIBLE", EnviarMantencionForm, enviar_a_mantencion,
                       "Producto guardado en cámara."),
        "retirar": ("Sacar de la cámara", "EN_MANTENCION", CantidadPartidaForm, retirar_de_mantencion,
                    "Producto fuera de la cámara."),
        "procesar": ("Enviar a proceso", "DISPONIBLE", IniciarProcesamientoForm, iniciar_procesamiento,
                     "Proceso iniciado."),
    }
    titulo, situacion, clase, servicio, mensaje = opciones[operacion]
    form = clase(request.POST if request.method == "POST" else None, partida=partida)
    compatible = partida.situacion == situacion
    if request.method == "POST" and form.is_valid():
        try:
            seleccionada, restante = servicio(partida=partida, usuario=request.user, **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error.messages)
        else:
            if restante:
                cantidad = seleccionada.cantidad_inicial_kg
                resto = restante.cantidad_inicial_kg
                mensaje = {
                    "mantencion": f"Se enviaron {formatear_kg(cantidad)} a cámara de mantención y quedaron {formatear_kg(resto)} disponibles.",
                    "retirar": f"Se retiraron {formatear_kg(cantidad)} de la cámara de mantención y quedaron {formatear_kg(resto)} en cámara.",
                    "procesar": f"Se enviaron {formatear_kg(cantidad)} a procesamiento y quedaron {formatear_kg(resto)} disponibles.",
                }[operacion]
            messages.success(request, mensaje)
            return redirect("trazabilidad:detalle_partida", pk=seleccionada.pk)
    return render(request, "trazabilidad/partidas/operar.html", {
        "partida": partida, "form": form, "titulo": titulo, "compatible": compatible,
    })


@personal_operativo_requerido
@require_http_methods(["GET", "POST"])
def gestionar_procesamiento(request, pk):
    partida = presentar_partida(get_object_or_404(partidas_con_situacion(), pk=pk))
    resumen = resumen_procesamiento(partida)
    form = RutaPartidaForm(request.POST if request.method == "POST" else None, partida=partida)
    if request.method == "POST" and form.is_valid():
        try:
            asignar_ruta_proceso(partida=partida, ruta=form.cleaned_data["ruta"], usuario=request.user)
        except ValidationError as error:
            form.add_error(None, error.messages)
        else:
            messages.success(request, "Ruta asignada.")
            return redirect("trazabilidad:gestionar_procesamiento", pk=pk)
    return render(request, "trazabilidad/partidas/procesamiento.html", {
        "partida": partida, "form": form, **resumen,
    })


@personal_operativo_requerido
@require_http_methods(["POST"])
def operar_etapa(request, pk, etapa_pk, accion):
    partida = get_object_or_404(PartidaProceso, pk=pk)
    etapa = get_object_or_404(EtapaRutaProceso, pk=etapa_pk)
    servicio = {"iniciar": iniciar_etapa_proceso, "finalizar": finalizar_etapa_proceso,
                "seguir": finalizar_y_seguir}[accion]
    try:
        resultado = servicio(partida=partida, etapa=etapa, usuario=request.user)
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        actual = presentar_partida(partidas_con_situacion().get(pk=pk))
        if accion != "iniciar" and resumen_procesamiento(actual)["ruta_completa"]:
            messages.success(request, "Proceso terminado. Listo para el túnel.")
        elif accion == "seguir" and resultado[1]:
            messages.success(request, f"{etapa.tipo_proceso.nombre} terminado. Empezó {resultado[1].tipo_proceso.nombre.lower()}.")
        else:
            messages.success(request, "Etapa iniciada." if accion == "iniciar" else "Etapa finalizada.")
    return redirect("trazabilidad:gestionar_procesamiento", pk=pk)


@personal_operativo_requerido
@require_http_methods(["GET", "POST"])
def enviar_partida_tunel(request, pk):
    partida = presentar_partida(get_object_or_404(partidas_con_situacion(), pk=pk))
    form = TunelPartidaForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            enviar_a_tunel(partida=partida, unidad=form.cleaned_data["unidad"], usuario=request.user)
        except ValidationError as error:
            form.add_error(None, error.messages)
        else:
            messages.success(request, "Producto en el túnel.")
            return redirect("trazabilidad:detalle_partida", pk=pk)
    return render(request, "trazabilidad/partidas/tunel.html", {
        "partida": partida, "form": form,
        "compatible": resumen_procesamiento(partida)["puede_enviar_tunel"],
    })


@personal_operativo_requerido
@require_http_methods(["POST"])
def retirar_partida_tunel(request, pk):
    partida = get_object_or_404(PartidaProceso, pk=pk)
    try:
        retirar_de_tunel(partida=partida, usuario=request.user)
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, "Producto fuera del túnel. Falta registrar el peso final.")
    return redirect("trazabilidad:detalle_partida", pk=pk)


def _volver(request):
    """Vuelve a la página desde donde se cerró (p. ej. la lista de restos), solo si es de este sitio."""
    destino = request.POST.get("volver", "")
    if destino and url_has_allowed_host_and_scheme(destino, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(destino)
    return None


@jefe_o_encargada_requerido
def restos(request):
    from .pendientes import restos_por_cerrar
    productos, lotes = restos_por_cerrar()
    return render(request, "trazabilidad/restos.html", {"productos": productos, "lotes": lotes})


@jefe_o_encargada_requerido
@require_http_methods(["POST"])
def terminar_partida(request, pk):
    partida = get_object_or_404(PartidaProceso, pk=pk)
    try:
        resto = dar_por_terminada_partida(partida=partida, usuario=request.user)
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, f"Producto terminado. {formatear_kg(resto)} registrados como merma.")
    return _volver(request) or redirect("trazabilidad:detalle_partida", pk=pk)


@jefe_o_encargada_requerido
@require_http_methods(["POST"])
def terminar_lote(request, pk):
    lote = get_object_or_404(LoteProduccion, pk=pk)
    try:
        resto = dar_por_terminado_lote(lote=lote, usuario=request.user)
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, f"Lote terminado. {formatear_kg(resto)} registrados como merma.")
    return _volver(request) or redirect("producto_terminado:detalle_lote", pk=pk)


def _registrar_medicion(request, pk, *, es_pesaje):
    partida = presentar_partida(get_object_or_404(partidas_con_situacion(), pk=pk))
    clase = PesoPostprocesoForm if es_pesaje else MermaProcesoForm
    servicio = registrar_peso_postproceso_service if es_pesaje else registrar_merma_proceso_service
    form = clase(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            registro = servicio(partida=partida, usuario=request.user, **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error.messages)
        else:
            messages.success(request, "Peso final registrado." if es_pesaje else "Merma registrada.")
            if es_pesaje and registro.peso_kg > registro.partida.cantidad_inicial_kg:
                messages.warning(request, ADVERTENCIA_PESO_SUPERIOR)
            return redirect("trazabilidad:detalle_partida", pk=pk)
    return render(request, "trazabilidad/partidas/registrar_medicion.html", {
        "partida": partida, "form": form, "es_pesaje": es_pesaje,
        "titulo": "Registrar peso final" if es_pesaje else "Registrar merma, pérdida o descarte",
        "compatible": partida.situacion == "PENDIENTE_PESAJE" if es_pesaje else partida.puede_registrar_merma,
        **resumen_pesajes_mermas(partida),
    })


@personal_operativo_requerido
@require_http_methods(["GET", "POST"])
def registrar_peso_postproceso(request, pk):
    return _registrar_medicion(request, pk, es_pesaje=True)


@personal_operativo_requerido
@require_http_methods(["GET", "POST"])
def registrar_merma_proceso(request, pk):
    return _registrar_medicion(request, pk, es_pesaje=False)


@jefe_o_encargada_requerido
def lista_lotes(request):
    filtro = LoteFiltroForm(request.GET)
    lotes = lotes_con_empaque()
    if filtro.is_valid():
        q = filtro.cleaned_data["q"]
        if q:
            lotes = lotes.filter(Q(codigo_lote__icontains=q) | Q(especie__nombre__icontains=q))
    else:
        lotes = lotes.none()
    pagina = Paginator(lotes.order_by("-fecha_elaboracion", "-pk"), 10).get_page(request.GET.get("page"))

    def enlace(numero):
        parametros = request.GET.copy()
        parametros["page"] = numero
        return "?" + parametros.urlencode()

    return render(request, "trazabilidad/lotes/lista.html", {
        "filtro": filtro, "page_obj": pagina,
        "pagina_anterior": enlace(pagina.previous_page_number()) if pagina.has_previous() else None,
        "pagina_siguiente": enlace(pagina.next_page_number()) if pagina.has_next() else None,
    })


@jefe_o_encargada_requerido
def detalle_lote(request, pk):
    lote = get_object_or_404(lotes_con_empaque(), pk=pk)
    return render(request, "trazabilidad/lotes/detalle.html", {
        "lote": lote,
        "puede_crear_caja": puede_crear_caja(lote),
        "puede_agregar_producto": bool(lote.ruta_proceso_id and not lote.terminado_en and origen_unico_lote(lote) is not None),
        "puede_terminar": puede_terminar_lote(lote),
        "cajas": cajas_con_peso().filter(lote_produccion=lote).order_by("pk"),
        "consumos": lote.consumos.select_related(
            "partida__detalle_recepcion__especie", "partida__detalle_recepcion__recepcion",
            "partida__detalle_recepcion__origen_sernapesca").order_by("pk"),
    })


@jefe_o_encargada_requerido
@require_http_methods(["GET", "POST"])
def crear_lote(request, pk):
    partida = presentar_partida(get_object_or_404(partidas_con_disponibilidad(), pk=pk))
    form = CrearLoteForm(request.POST if request.method == "POST" else None,
                         initial={"fecha_elaboracion": timezone.localdate(), "cantidad_kg": partida.disponible_lote_kg})
    if request.method == "POST" and form.is_valid():
        try:
            lote = crear_lote_produccion(partida=partida, usuario=request.user, **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error.messages)
        else:
            messages.success(request, "Lote creado.")
            return redirect("producto_terminado:detalle_lote", pk=lote.pk)
    return render(request, "trazabilidad/lotes/crear.html", {
        "partida": partida, "form": form, "compatible": puede_asignar_lote(partida),
    })


@jefe_o_encargada_requerido
@require_http_methods(["GET", "POST"])
def agregar_producto_lote(request, pk):
    lote = get_object_or_404(lotes_con_totales(), pk=pk)
    form = AgregarConsumoLoteForm(request.POST if request.method == "POST" else None, lote=lote)
    if request.method == "POST" and form.is_valid():
        try:
            agregar_consumo_lote(lote=lote, usuario=request.user, **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error.messages)
        else:
            messages.success(request, "Producto agregado al lote.")
            return redirect("producto_terminado:detalle_lote", pk=lote.pk)
    return render(request, "trazabilidad/lotes/agregar.html", {
        "lote": lote, "form": form, "hay_seguimientos": form.fields["partida"].queryset.exists(),
    })


@personal_operativo_requerido
@require_http_methods(["GET", "POST"])
def crear_caja(request, pk):
    lote = get_object_or_404(lotes_con_empaque(), pk=pk)
    composiciones = ComposicionCajaFormSet(request.POST if request.method == "POST" else None, prefix="composiciones")
    form = CajaForm(request.POST if request.method == "POST" else None)
    errores = []
    if request.method == "POST" and all([composiciones.is_valid(), form.is_valid()]):
        datos = [form.cleaned_data for form in composiciones
                 if form.cleaned_data and not form.cleaned_data.get("DELETE", False)]
        try:
            caja = crear_caja_service(lote=lote, composiciones=datos, peso_neto_kg=form.cleaned_data["peso_neto_kg"], usuario=request.user)
        except ValidationError as error:
            errores = error.messages
            lote = lotes_con_empaque().get(pk=lote.pk)
        else:
            messages.success(request, "Caja registrada.")
            return redirect("producto_terminado:detalle_caja", pk=caja.pk)
    return render(request, "trazabilidad/cajas/crear.html", {
        "lote": lote, "composiciones": composiciones, "errores": errores,
        "form": form, "peso_maximo_caja_kg": PESO_MAXIMO_CAJA_KG,
        "compatible": puede_crear_caja(lote),
        "pesos_presentaciones": {str(p.pk): format(p.peso_nominal_kg, ".2f")
                                  for p in PresentacionBolsa.objects.filter(activo=True)},
    })


@personal_operativo_requerido
def lista_cajas(request):
    cajas = cajas_con_peso()
    filtro = CajaFiltroForm(request.GET)
    if filtro.is_valid():
        q = filtro.cleaned_data["q"]
        if q:
            busqueda = Q(lote_produccion__codigo_lote__icontains=q) | Q(lote_produccion__especie__nombre__icontains=q)
            if q.isdecimal() and len(q) <= 19 and int(q) <= 9223372036854775807:
                busqueda |= Q(pk=int(q))
            cajas = cajas.filter(busqueda)
    else:
        cajas = cajas.none()
    pagina = Paginator(cajas.order_by("-fecha_armado", "-pk"), 10).get_page(request.GET.get("page"))

    def enlace(numero):
        parametros = request.GET.copy()
        parametros["page"] = numero
        return "?" + parametros.urlencode()

    return render(request, "trazabilidad/cajas/lista.html", {
        "filtro": filtro, "page_obj": pagina,
        "pagina_anterior": enlace(pagina.previous_page_number()) if pagina.has_previous() else None,
        "pagina_siguiente": enlace(pagina.next_page_number()) if pagina.has_next() else None,
    })


@personal_operativo_requerido
def detalle_caja(request, pk):
    caja = get_object_or_404(cajas_con_inventario(cajas_con_peso()), pk=pk)
    return render(request, "trazabilidad/cajas/detalle.html", {
        "caja": caja,
        "composiciones": caja.composiciones.select_related("presentacion").order_by("pk"),
        **almacenamiento_caja(caja),
    })


@never_cache
@personal_operativo_requerido
@require_http_methods(["GET"])
def consulta_caja_qr(request, identificador):
    puede_ver_recepcion = tiene_rol(request.user, ROL_JEFE, ROL_ENCARGADA)
    cajas = Caja.objects.only("pk") if puede_ver_recepcion else cajas_con_inventario(cajas_con_trazabilidad())
    try:
        caja = cajas.get(identificador_qr=identificador)
    except Caja.DoesNotExist:
        return respuesta_error(404, detalle=(
            "Código QR de caja no registrado",
            "No hay una caja asociada a este código QR. Verifica la etiqueta y vuelve a escanearla.",
        ))
    if puede_ver_recepcion:
        from .views_consulta import mostrar_historial
        return mostrar_historial(request, "caja", caja.pk)
    return render(request, "trazabilidad/cajas/consulta_qr.html", {
        "caja": caja, "composiciones": caja.composiciones_qr,
        "aportes": caja.lote_produccion.aportes_qr,
        **almacenamiento_caja(caja),
        "puede_ver_recepcion": puede_ver_recepcion,
    })


@never_cache
@personal_operativo_requerido
@require_http_methods(["GET"])
def imprimir_caja_qr(request, pk):
    caja = get_object_or_404(cajas_con_inventario(cajas_con_peso()), pk=pk)
    return render(request, "trazabilidad/cajas/imprimir_qr.html", {"caja": caja})


@never_cache
@personal_operativo_requerido
@require_http_methods(["GET"])
def caja_qr_png(request, pk):
    caja = get_object_or_404(Caja, pk=pk)
    return HttpResponse(generar_png_qr_caja(request, caja), content_type="image/png")


@personal_operativo_requerido
@require_http_methods(["GET"])
def seleccionar_lote_caja(request):
    lotes = [lote for lote in lotes_con_empaque().order_by("-fecha_elaboracion", "-pk") if puede_crear_caja(lote)]
    form = SeleccionarLoteCajaForm(request.GET if "lote" in request.GET else None, lotes=lotes)
    if form.is_bound and form.is_valid():
        return redirect("producto_terminado:crear_caja", pk=form.cleaned_data["lote"])
    return render(request, "trazabilidad/cajas/seleccionar_lote.html", {"form": form, "hay_lotes": bool(lotes)})
