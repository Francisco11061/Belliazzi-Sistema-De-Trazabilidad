"""Configuración del jefe: los catálogos que antes solo se cargaban desde el admin técnico."""
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods

from apps.usuarios.permisos import jefe_requerido
from .bodegas import bodega_por_defecto
from .forms_configuracion import BodegaForm, CamaraForm, EspecieForm, PresentacionForm
from .models import (BodegaSernapesca, ComposicionCaja, Especie, EstanciaPartida, LoteProduccion,
                     PresentacionBolsa, UnidadFrio)
from .services_configuracion import guardar_bodega, guardar_camara, guardar_especie, guardar_presentacion
from .views_rutas import error_form

CATALOGOS = {
    "especies": dict(modelo=Especie, form=EspecieForm, guardar=guardar_especie, clave="especie",
                     nuevo="Nueva especie", editar="Editar especie"),
    "camaras": dict(modelo=UnidadFrio, form=CamaraForm, guardar=guardar_camara, clave="camara",
                    nuevo="Nueva cámara o túnel", editar="Editar cámara o túnel"),
    "presentaciones": dict(modelo=PresentacionBolsa, form=PresentacionForm, guardar=guardar_presentacion,
                           clave="presentacion", nuevo="Nueva presentación de bolsa", editar="Editar presentación de bolsa"),
    "bodegas": dict(modelo=BodegaSernapesca, form=BodegaForm, guardar=guardar_bodega, clave="bodega",
                    nuevo="Nueva bodega Sernapesca", editar="Editar bodega Sernapesca"),
}


@jefe_requerido
@require_GET
def configuracion(request):
    return render(request, "trazabilidad/configuracion/inicio.html", {
        "especies": Especie.objects.order_by("-activo", "codigo_lote", "nombre"),
        "camaras": UnidadFrio.objects.select_related("bodega_sernapesca").order_by("-activo", "tipo", "nombre"),
        "presentaciones": PresentacionBolsa.objects.order_by("-activo", "peso_nominal_kg", "nombre"),
        "bodegas": BodegaSernapesca.objects.annotate(camaras=Count("unidades_frio", filter=Q(unidades_frio__activo=True))),
        "bodega_defecto": bodega_por_defecto(),
    })


def _bloquear(catalogo, objeto, form):
    """Lo que ya quedó escrito en registros no se edita: se muestra deshabilitado."""
    from apps.inventario.models import EstanciaCaja
    if not objeto:
        return
    if catalogo == "especies" and LoteProduccion.objects.filter(especie=objeto).exists():
        form.fields["codigo_lote"].disabled = True
    elif catalogo == "camaras" and (EstanciaPartida.objects.filter(unidad_frio=objeto).exists()
                                    or EstanciaCaja.objects.filter(unidad_frio=objeto).exists()):
        form.fields["tipo"].disabled = True
    elif catalogo == "presentaciones" and ComposicionCaja.objects.filter(presentacion=objeto).exists():
        form.fields["nombre"].disabled = form.fields["peso_nominal_kg"].disabled = True


@jefe_requerido
@require_http_methods(["GET", "POST"])
def editar_catalogo(request, catalogo, pk=None):
    if catalogo not in CATALOGOS:
        raise Http404
    datos = CATALOGOS[catalogo]
    objeto = get_object_or_404(datos["modelo"], pk=pk) if pk else None
    form = datos["form"](request.POST if request.method == "POST" else None, instance=objeto)
    _bloquear(catalogo, objeto, form)
    if request.method == "POST" and form.is_valid():
        try:
            datos["guardar"](usuario=request.user, **{datos["clave"]: objeto}, **form.cleaned_data)
        except ValidationError as error:
            error_form(form, error)
        else:
            messages.success(request, "Guardado.")
            return redirect(reverse("trazabilidad:configuracion") + f"#{catalogo}")
    return render(request, "trazabilidad/configuracion/form.html", {
        "form": form, "catalogo": catalogo, "titulo": datos["editar"] if objeto else datos["nuevo"]})
