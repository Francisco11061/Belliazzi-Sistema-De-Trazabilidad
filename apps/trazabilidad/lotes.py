"""Formato interno Belliazzi del código de lote; no es una fórmula oficial de Sernapesca.

Formato actual (2): últimos 3 dígitos del folio de origen + especie (2) + ruta (2) + correlativo (2)
+ fecha de elaboración (ddmmaaaa). Ejemplo: 343 01 01 01 28092026.

Formato antiguo (1): folio (5) + especie (2) + correlativo (2) + fecha. Los lotes que lo usan lo
conservan, porque sus etiquetas ya están impresas.
"""
import re
import unicodedata

from django.core.exceptions import ValidationError

FORMATO_ANTIGUO, FORMATO_ACTUAL = 1, 2


def segmento_folio(folio):
    digitos = "".join(str(unicodedata.decimal(c)) for c in folio if c.isdecimal())
    if not digitos:
        raise ValidationError("No fue posible generar el código del lote porque el folio de origen no contiene números.")
    return digitos[-3:].zfill(3)


def presentar_codigo_lote(codigo, formato=FORMATO_ACTUAL):
    if re.fullmatch(r"[0-9]{17}", codigo):
        if formato == FORMATO_ANTIGUO:
            return f"{codigo[:5]} {codigo[5:9]} {codigo[9:]}"
        return f"{codigo[:3]} {codigo[3:5]} {codigo[5:7]} {codigo[7:9]} {codigo[9:]}"
    return codigo
