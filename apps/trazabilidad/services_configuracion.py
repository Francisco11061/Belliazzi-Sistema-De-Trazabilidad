"""Mantenedores del jefe: especies, cámaras y túneles, presentaciones de bolsa y bodegas Sernapesca.

Nada se borra: se desactiva, y deja de aparecer en las listas sin tocar el historial. Lo que ya
quedó escrito en registros (códigos de lote, tipos de cámara, pesos de bolsa) no se cambia.
"""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from apps.usuarios.permisos import tiene_rol
from .models import (BodegaSernapesca, ComposicionCaja, Especie, EstanciaPartida, LoteProduccion,
                     PresentacionBolsa, UnidadFrio)


def exigir_jefe(usuario):
    if not tiene_rol(usuario, "JEFE"):
        raise PermissionDenied


def _guardar(objeto, **datos):
    for campo, valor in datos.items():
        setattr(objeto, campo, valor.strip() if isinstance(valor, str) else valor)
    objeto.full_clean()
    objeto.save()
    return objeto


@transaction.atomic
def guardar_especie(*, usuario, especie=None, nombre, codigo_lote, codigo_sernapesca, activo):
    exigir_jefe(usuario)
    codigo_lote = (codigo_lote or "").strip() or None  # Sin código: la especie no puede generar lotes todavía.
    if especie:
        especie = Especie.objects.select_for_update().get(pk=especie.pk)
        if especie.codigo_lote != codigo_lote and LoteProduccion.objects.filter(especie=especie).exists():
            raise ValidationError("Esta especie ya tiene lotes: su código de lote no se cambia, porque va dentro del código de cada lote.")
    return _guardar(especie or Especie(), nombre=nombre, codigo_lote=codigo_lote,
                    codigo_sernapesca=codigo_sernapesca, activo=activo)


def _camara_con_producto(camara):
    from apps.inventario.models import EstanciaCaja
    return (EstanciaPartida.objects.filter(unidad_frio=camara, fecha_hora_salida__isnull=True).exists()
            or EstanciaCaja.objects.filter(unidad_frio=camara, fecha_hora_salida__isnull=True).exists())


def _camara_usada(camara):
    from apps.inventario.models import EstanciaCaja
    return (EstanciaPartida.objects.filter(unidad_frio=camara).exists()
            or EstanciaCaja.objects.filter(unidad_frio=camara).exists())


@transaction.atomic
def guardar_camara(*, usuario, camara=None, nombre, tipo, bodega_sernapesca, activo):
    exigir_jefe(usuario)
    if camara:
        camara = UnidadFrio.objects.select_for_update().get(pk=camara.pk)
        if camara.tipo != tipo and _camara_usada(camara):
            raise ValidationError("Esta cámara ya tuvo producto: su tipo no se cambia, porque el inventario depende de él.")
        if camara.activo and not activo and _camara_con_producto(camara):
            raise ValidationError("Hay producto dentro de esta cámara. Sácalo antes de desactivarla.")
    if bodega_sernapesca and not bodega_sernapesca.activo:
        raise ValidationError("Esa bodega Sernapesca está desactivada.")
    return _guardar(camara or UnidadFrio(), nombre=nombre, tipo=tipo, bodega_sernapesca=bodega_sernapesca, activo=activo)


@transaction.atomic
def guardar_presentacion(*, usuario, presentacion=None, nombre, peso_nominal_kg, activo):
    exigir_jefe(usuario)
    if presentacion:
        presentacion = PresentacionBolsa.objects.select_for_update().get(pk=presentacion.pk)
        cambia = presentacion.nombre != nombre.strip() or presentacion.peso_nominal_kg != peso_nominal_kg
        if cambia and ComposicionCaja.objects.filter(presentacion=presentacion).exists():
            raise ValidationError("Esta presentación ya se usó en cajas: su nombre y peso no se cambian. Crea otra y desactiva esta.")
    return _guardar(presentacion or PresentacionBolsa(), nombre=nombre, peso_nominal_kg=peso_nominal_kg, activo=activo)


@transaction.atomic
def guardar_bodega(*, usuario, bodega=None, nombre, por_defecto, activo):
    exigir_jefe(usuario)
    list(BodegaSernapesca.objects.select_for_update().order_by("pk"))  # Una sola bodega por defecto a la vez.
    if bodega:
        bodega = BodegaSernapesca.objects.get(pk=bodega.pk)
        if bodega.por_defecto and not por_defecto:
            raise ValidationError("Siempre debe haber una bodega por defecto: marca otra como por defecto y esta se desmarca sola.")
        if bodega.activo and not activo and UnidadFrio.objects.filter(bodega_sernapesca=bodega, activo=True).exists():
            raise ValidationError("Hay cámaras activas con esta bodega. Asígnales otra antes de desactivarla.")
    if por_defecto and not activo:
        raise ValidationError("La bodega por defecto debe estar activa.")
    if not BodegaSernapesca.objects.filter(por_defecto=True).exclude(pk=bodega.pk if bodega else None).exists():
        por_defecto = por_defecto or activo  # La primera bodega activa queda por defecto.
    if por_defecto:
        BodegaSernapesca.objects.filter(por_defecto=True).exclude(pk=bodega.pk if bodega else None).update(por_defecto=False)
    return _guardar(bodega or BodegaSernapesca(), nombre=nombre, por_defecto=por_defecto, activo=activo)
