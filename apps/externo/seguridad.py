"""
La puerta de la API externa: autenticación por llave y límite de peticiones.

Estas rutas NO usan la sesión de las pantallas, y las rutas internas no
aceptan llaves. Son dos puertas separadas.
"""
from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import BasePermission
from rest_framework.throttling import SimpleRateThrottle

from apps.identidad.models import Rol, Usuario

from . import llaves
from .models import Ambiente

ESQUEMA = "Api-Key"


class AutenticacionPorLlave(BaseAuthentication):
    """Lee `Authorization: Api-Key <llave>`."""

    def authenticate(self, request):
        partes = get_authorization_header(request).decode("latin-1").split()
        if len(partes) != 2 or partes[0].lower() != ESQUEMA.lower():
            raise AuthenticationFailed(f"Falta el encabezado Authorization: {ESQUEMA} <llave>")
        credencial = llaves.reconocer(partes[1])
        if credencial is None or credencial.ambiente != settings.TAE["API_AMBIENTE"]:
            raise AuthenticationFailed("Llave no válida")
        # Una llave de producción nunca se acepta sin cifrar. Las de pruebas
        # sí, para poder probar contra un servidor que todavía no tiene HTTPS.
        cifrada = request.is_secure() or request.META.get("HTTP_X_FORWARDED_PROTO") == "https"
        if credencial.ambiente == Ambiente.PRODUCCION and not cifrada:
            raise AuthenticationFailed("Las llaves de producción solo se aceptan por HTTPS")

        ahora = timezone.now()
        if credencial.ultimo_uso is None or ahora - credencial.ultimo_uso > timedelta(minutes=1):
            type(credencial).objects.filter(pk=credencial.pk).update(ultimo_uso=ahora)

        # Usuario en memoria, nunca se guarda: así las reglas de
        # identidad/permisos.py aplican igual que a un cajero, sin crear una
        # cuenta con la que alguien pueda entrar a las pantallas.
        pdv = credencial.punto_venta
        usuario = Usuario(
            rol=Rol.PUNTO_VENTA, punto_venta=pdv, inquilino=pdv.inquilino,
            nombre=f"API {credencial.nombre}"[:160],
        )
        return usuario, credencial

    def authenticate_header(self, request):
        return ESQUEMA


class CajaOperativa(BasePermission):
    """Una caja suspendida o pendiente no consulta ni vende."""

    message = "Esta caja no puede operar en este momento"

    def has_permission(self, request, view):
        pdv = request.user.punto_venta
        return pdv.puede_vender


class LimitePorLlave(SimpleRateThrottle):
    scope = "externo"

    def get_rate(self):
        return settings.TAE["API_LIMITE_PETICIONES"]

    def get_cache_key(self, request, view):
        return f"limite:{self.scope}:{request.auth.pk}"


class LimiteDeVentas(LimitePorLlave):
    """Más estricto: cada venta puede ocupar un hilo del servidor más de un minuto."""

    scope = "externo_venta"

    def get_rate(self):
        return settings.TAE["API_LIMITE_VENTAS"]

    def get_cache_key(self, request, view):
        if request.method != "POST":
            return None
        return super().get_cache_key(request, view)
