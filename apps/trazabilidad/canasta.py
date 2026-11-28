"""Clasificación de productos según la «Canasta de Productos» de Sernapesca.

Los valores se guardan tal como los escribe Sernapesca, para que el Excel de apoyo
calce con el formulario de producción. Solo se incluyen los que aplican a pescado.
"""

LINEAS = [
    ("CONGELADO", "Congelado"),
    ("ENFRIADO REFRIGERADO", "Enfriado refrigerado"),
    ("CONSERVAS", "Conservas"),
    ("DESHIDRATADO", "Deshidratado"),
]

TIPOS_PRODUCTO = [
    ("CRUDO IQF", "Crudo IQF"),
    ("CRUDO BLOQUE", "Crudo bloque"),
    ("CRUDO", "Crudo"),
    ("AHUMADO IQF", "Ahumado IQF"),
    ("COCIDO IQF", "Cocido IQF"),
    ("APANADO IQF", "Apanado IQF"),
]

PRESENTACIONES = [
    ("FILETE", "Filete"),
    ("FILETE MARIPOSA", "Filete mariposa"),
    ("FILETE REBANADO / RODAJAS / STEAK", "Filete rebanado / rodajas / steak"),
    ("LOMOS / LOINS", "Lomos"),
    ("PORCIONES O TROZOS", "Porciones o trozos"),
    ("EVISCERADO SIN CABEZA / HG", "Eviscerado sin cabeza (HG)"),
    ("ENTERO SIN VISCERAS/HON", "Entero sin vísceras (HON)"),
    ("ENTERO CON VISCERAS", "Entero con vísceras"),
    ("DESCABEZADO", "Descabezado"),
    ("TRONCO / H.G.T.", "Tronco (HGT)"),
    ("BELLY", "Belly"),
    ("DESMENUZADO / MINCED", "Desmenuzado"),
]

TIPOS_PRESENTACION = [
    ("CON PIEL / CON ESPINAS / CON ESCAMAS", "Con piel, con espinas, con escamas"),
    ("CON PIEL / CON ESPINAS / SIN ESCAMAS", "Con piel, con espinas, sin escamas"),
    ("CON PIEL / SIN ESPINAS / CON ESCAMAS", "Con piel, sin espinas, con escamas"),
    ("CON PIEL / SIN ESPINAS / SIN ESCAMAS", "Con piel, sin espinas, sin escamas"),
    ("SIN PIEL / CON ESPINAS", "Sin piel, con espinas"),
    ("SIN PIEL / SIN ESPINAS", "Sin piel, sin espinas"),
    ("CON AGALLAS", "Con agallas"),
    ("SIN AGALLAS", "Sin agallas"),
    ("NINGUNO", "No aplica"),
]


def presentacion_sugerida(codigos):
    """Presentación que resulta de las operaciones de la ruta (códigos de TipoProceso)."""
    codigos = set(codigos)
    if "FILETEO" in codigos:
        return "FILETE"
    if {"DESCABEZADO", "EVISCERADO"} <= codigos:
        return "EVISCERADO SIN CABEZA / HG"
    if "EVISCERADO" in codigos:
        return "ENTERO SIN VISCERAS/HON"
    if "DESCABEZADO" in codigos:
        return "DESCABEZADO"
    return ""


# Operaciones que cambian cómo viene el corte. Se crean en la migración 0023 con estos códigos.
DESPIELADO, DESESPINADO, DESESCAMADO = "DESPIELADO", "DESESPINADO", "DESESCAMADO"
CORTES_CON_PIEL = {"FILETE", "FILETE MARIPOSA", "FILETE REBANADO / RODAJAS / STEAK", "LOMOS / LOINS",
                   "PORCIONES O TROZOS", "EVISCERADO SIN CABEZA / HG", "DESCABEZADO", "TRONCO / H.G.T.", "BELLY"}


def tipo_presentacion_sugerida(codigos, presentacion):
    """Piel, espinas y escamas según los pasos de la ruta: lo que no se saca, queda.

    En los enteros (agallas) no hay paso que lo indique, así que queda sin definir.
    """
    if presentacion not in CORTES_CON_PIEL:
        return ""
    codigos = set(codigos)
    espinas = "SIN ESPINAS" if DESESPINADO in codigos else "CON ESPINAS"
    if DESPIELADO in codigos:
        return f"SIN PIEL / {espinas}"
    escamas = "SIN ESCAMAS" if DESESCAMADO in codigos else "CON ESCAMAS"
    return f"CON PIEL / {espinas} / {escamas}"
