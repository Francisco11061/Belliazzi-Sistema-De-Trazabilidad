from django import forms
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from apps.usuarios.permisos import jefe_o_encargada_requerido
from .consulta_explorar import AYUDA_TEXTO, COLUMNAS, explorar_integral, filas_explorar
from .consulta_integral import TIPOS, MODELOS, ficha_integral
from .models import Especie


class BusquedaIntegralForm(forms.Form):
    tipo = forms.ChoiceField(choices=TIPOS, label="Tipo de identificador")
    q = forms.CharField(max_length=200, required=False, label="Identificador")
    especie = forms.ModelChoiceField(queryset=Especie.objects.order_by("nombre"), required=False,
                                     empty_label="Todas las especies", label="Especie")
    desde = forms.DateField(required=False, label="Desde",
                            widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    hasta = forms.DateField(required=False, label="Hasta",
                            widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        tipo = self["tipo"].value() if self["tipo"].value() in AYUDA_TEXTO else TIPOS[0][0]
        self.fields["q"].widget.attrs["placeholder"] = AYUDA_TEXTO[tipo]
        # Al cambiar el tipo, el listado se actualiza solo y el texto anterior deja de aplicar.
        self.fields["tipo"].widget.attrs["data-consulta-tipo"] = ""

    def clean(self):
        datos = super().clean()
        if datos.get("desde") and datos.get("hasta") and datos["desde"] > datos["hasta"]:
            self.add_error("hasta", "Hasta debe ser igual o posterior a Desde.")
        return datos


@never_cache
@jefe_o_encargada_requerido
@require_GET
def buscar(request):
    datos = request.GET.copy()
    datos.setdefault("tipo", TIPOS[0][0])
    form = BusquedaIntegralForm(datos)
    contexto = {"form": form, "page_obj": None, "filas": [], "columnas": ()}
    if form.is_valid():
        tipo = form.cleaned_data["tipo"]
        consulta = explorar_integral(request.user, tipo, form.cleaned_data["q"], form.cleaned_data["especie"],
                                     form.cleaned_data["desde"], form.cleaned_data["hasta"])
        pagina = Paginator(consulta, 20).get_page(request.GET.get("page"))
        filtrado = any(form.cleaned_data[c] for c in ("q", "especie", "desde", "hasta"))
        contexto.update(page_obj=pagina, filas=filas_explorar(tipo, pagina.object_list), columnas=COLUMNAS[tipo],
                        tipo=tipo, filtrado=filtrado, nombre_tipo=dict(TIPOS)[tipo])
    return render(request, "trazabilidad/consulta/buscar.html", contexto)


@never_cache
@jefe_o_encargada_requerido
@require_GET
def ficha(request, tipo, pk):
    if tipo not in MODELOS:
        raise Http404
    return mostrar_historial(request, tipo, pk)


def mostrar_historial(request, tipo, pk):
    """Misma ficha para la búsqueda y la URL histórica del QR; el selector exige permisos."""
    contexto = ficha_integral(request.user, tipo, pk)
    contexto["pagina_cajas"] = Paginator(contexto["cajas"], 20).get_page(request.GET.get("cajas_page"))
    contexto["pagina_partidas"] = Paginator(contexto["partidas"], 10).get_page(request.GET.get("partidas_page"))
    contexto["pagina_eventos"] = Paginator(contexto["timeline"], 50).get_page(request.GET.get("eventos_page"))
    return render(request, "trazabilidad/consulta/ficha.html", contexto)
