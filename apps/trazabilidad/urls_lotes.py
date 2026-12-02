from django.urls import path

from . import views, views_cajas

app_name = "producto_terminado"

urlpatterns = [
    path("cajas/registrar/", views.seleccionar_lote_caja, name="seleccionar_lote_caja"),
    path("cajas/", views.lista_cajas, name="lista_cajas"),
    path("cajas/qr/<uuid:identificador>/", views.consulta_caja_qr, name="consulta_caja_qr"),
    path("cajas/<int:pk>/qr.png", views.caja_qr_png, name="caja_qr_png"),
    path("cajas/<int:pk>/imprimir/", views.imprimir_caja_qr, name="imprimir_caja_qr"),
    path("cajas/imprimir/", views_cajas.imprimir_cajas_qr, name="imprimir_cajas_qr"),
    path("cajas/<int:pk>/", views.detalle_caja, name="detalle_caja"),
    path("lotes/<int:pk>/crear-caja/", views.crear_caja, name="crear_caja"),
    path("lotes/<int:pk>/crear-cajas/", views_cajas.crear_varias_cajas, name="crear_varias_cajas"),
    path("lotes/<int:pk>/cajas-creadas/", views_cajas.cajas_creadas, name="cajas_creadas"),
    path("lotes/", views.lista_lotes, name="lista_lotes"),
    path("lotes/desde-seguimiento/<int:pk>/", views.crear_lote, name="crear_lote"),
    path("lotes/<int:pk>/", views.detalle_lote, name="detalle_lote"),
    path("lotes/<int:pk>/agregar/", views.agregar_producto_lote, name="agregar_producto_lote"),
    path("lotes/<int:pk>/terminar/", views.terminar_lote, name="terminar_lote"),
]
