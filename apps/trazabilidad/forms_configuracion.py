from django import forms

from .models import BodegaSernapesca, Especie, PresentacionBolsa, UnidadFrio


class EspecieForm(forms.ModelForm):
    class Meta:
        model = Especie
        fields = ["nombre", "codigo_lote", "codigo_sernapesca", "activo"]
        labels = {"codigo_lote": "Código de lote (2 dígitos)", "codigo_sernapesca": "Código del recurso en Sernapesca",
                  "activo": "Activa"}
        help_texts = {"codigo_lote": "Va dentro del código de cada lote. No se cambia una vez que la especie tiene lotes.",
                      "codigo_sernapesca": "El que aparece en el sistema de trazabilidad de Sernapesca al declarar abastecimiento."}

    def clean_codigo_lote(self):
        return self.cleaned_data["codigo_lote"] or None


class CamaraForm(forms.ModelForm):
    class Meta:
        model = UnidadFrio
        fields = ["nombre", "tipo", "bodega_sernapesca", "activo"]
        labels = {"bodega_sernapesca": "Bodega Sernapesca", "activo": "Activa"}
        help_texts = {"tipo": "No se cambia una vez que la cámara tuvo producto.",
                      "bodega_sernapesca": "Bodega con que Sernapesca registra lo que se guarda aquí."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        actual = self.instance.bodega_sernapesca_id
        self.fields["bodega_sernapesca"].queryset = BodegaSernapesca.objects.filter(activo=True) | BodegaSernapesca.objects.filter(pk=actual)
        self.fields["bodega_sernapesca"].empty_label = "Sin bodega (usa la bodega por defecto)"


class PresentacionForm(forms.ModelForm):
    class Meta:
        model = PresentacionBolsa
        fields = ["nombre", "peso_nominal_kg", "activo"]
        labels = {"peso_nominal_kg": "Peso nominal (kg)", "activo": "Activa"}
        help_texts = {"peso_nominal_kg": "No se cambia una vez que se usó en cajas."}


class BodegaForm(forms.ModelForm):
    class Meta:
        model = BodegaSernapesca
        fields = ["nombre", "por_defecto", "activo"]
        labels = {"por_defecto": "Bodega por defecto", "activo": "Activa"}
        help_texts = {"nombre": "Tal como aparece en el sistema de trazabilidad de Sernapesca.",
                      "por_defecto": "Se usa para lo que no pasó por una cámara con bodega asignada."}

    def _get_validation_exclusions(self):
        # «Una sola por defecto» la resuelve el servicio desmarcando la anterior, y ahí se valida completa.
        return {*super()._get_validation_exclusions(), "por_defecto"}
