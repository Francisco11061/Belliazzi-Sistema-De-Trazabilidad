"""Armar varias cajas iguales de un lote y sus etiquetas QR."""
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from apps.inventario.selectors import cajas_con_inventario
from apps.usuarios.permisos import personal_operativo_requerido
from .constantes import PESO_MAXIMO_CAJA_KG
from .forms import MAXIMO_CAJAS_POR_TANDA, ComposicionCajaFormSet, PesoCajaFormSet
from .models import PresentacionBolsa
from .selectors import cajas_con_peso, lotes_con_empaque, puede_crear_caja
from .services import crear_varias_cajas as crear_varias_cajas_service


def _ids_cajas(request):
    """IDs de cajas desde ?cajas=1,2,3 (solo números, sin repetir, con límite)."""
    ids = []
    for parte in request.GET.get("cajas", "").split(","):
        parte = parte.strip()
        if parte.isdecimal() and len(parte) <= 18 and int(parte) not in ids:
            ids.append(int(parte))
    return ids[:MAXIMO_CAJAS_POR_TANDA + 10]


@personal_operativo_requerido
@require_http_methods(["GET", "POST"])
def crear_varias_cajas(request, pk):
    lote = get_object_or_404(lotes_con_empaque(), pk=pk)
    datos = request.POST if request.method == "POST" else None
    composiciones = ComposicionCajaFormSet(datos, prefix="composiciones")
    pesos = PesoCajaFormSet(datos, prefix="cajas")
    errores = []
    if datos is not None and all([composiciones.is_valid(), pesos.is_valid()]):
        filas = [form.cleaned_data for form in composiciones
                 if form.cleaned_data and not form.cleaned_data.get("DELETE", False)]
        lista = [form.cleaned_data["peso_neto_kg"] for form in pesos if form.cleaned_data]
        try:
            cajas = crear_varias_cajas_service(lote=lote, composiciones=filas, pesos=lista, usuario=request.user)
        except ValidationError as error:
            errores = error.messages
            lote = lotes_con_empaque().get(pk=lote.pk)
        else:
            messages.success(request, f"{len(cajas)} caja{'s' if len(cajas) != 1 else ''} registrada{'s' if len(cajas) != 1 else ''}.")
            ids = ",".join(str(caja.pk) for caja in cajas)
            return redirect(f"{reverse('producto_terminado:cajas_creadas', args=[lote.pk])}?cajas={ids}")
    return render(request, "trazabilidad/cajas/crear_varias.html", {
        "lote": lote, "composiciones": composiciones, "pesos": pesos, "errores": errores,
        "peso_maximo_caja_kg": PESO_MAXIMO_CAJA_KG, "maximo_cajas": MAXIMO_CAJAS_POR_TANDA,
        "compatible": puede_crear_caja(lote),
        "pesos_presentaciones": {str(p.pk): format(p.peso_nominal_kg, ".2f")
                                  for p in PresentacionBolsa.objects.filter(activo=True)},
    })


@never_cache
@personal_operativo_requerido
@require_http_methods(["GET"])
def cajas_creadas(request, pk):
    lote = get_object_or_404(lotes_con_empaque(), pk=pk)
    cajas = list(cajas_con_peso().filter(lote_produccion=lote, pk__in=_ids_cajas(request)).order_by("pk"))
    return render(request, "trazabilidad/cajas/creadas.html", {
        "lote": lote, "cajas": cajas, "ids": ",".join(str(caja.pk) for caja in cajas),
        "puede_crear_caja": puede_crear_caja(lote),
    })


@never_cache
@personal_operativo_requerido
@require_http_methods(["GET"])
def imprimir_cajas_qr(request):
    cajas = list(cajas_con_inventario(cajas_con_peso()).filter(pk__in=_ids_cajas(request)).order_by("pk"))
    return render(request, "trazabilidad/cajas/imprimir_varias_qr.html", {"cajas": cajas})
