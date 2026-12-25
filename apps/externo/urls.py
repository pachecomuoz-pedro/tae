"""Rutas para puntos de venta externos. Ver docs/API_EXTERNA.md."""
from django.urls import path

from . import vistas

urlpatterns = [
    path("estado", vistas.Estado.as_view()),
    path("catalogo", vistas.Catalogo.as_view()),
    path("saldo", vistas.Saldo.as_view()),
    path("ventas", vistas.Ventas.as_view()),
    path("ventas/<str:referencia>", vistas.Venta.as_view()),
]
