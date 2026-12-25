"""
Crear y reconocer llaves de API.

Formato: tae_<ambiente>_<prefijo>_<secreto>. El secreto son 32 bytes al azar,
por eso basta un SHA-256: no es una contraseña que alguien pueda adivinar.
"""
import hashlib
import hmac
import secrets
from datetime import timedelta

from django.utils import timezone

from .models import Ambiente, CredencialApi


def _huella(secreto):
    return hashlib.sha256(secreto.encode()).hexdigest()


def crear(punto_venta, nombre, *, ambiente=Ambiente.PRUEBAS, dias=None):
    """Devuelve (credencial, llave completa). La llave no se puede volver a ver."""
    if ambiente not in Ambiente.values:
        raise ValueError("El ambiente es 'test' o 'live'")
    prefijo = secrets.token_hex(6)
    secreto = secrets.token_hex(32)
    credencial = CredencialApi.objects.create(
        punto_venta=punto_venta, nombre=nombre, ambiente=ambiente,
        prefijo=prefijo, huella=_huella(secreto),
        expira=timezone.now() + timedelta(days=dias) if dias else None,
    )
    return credencial, f"tae_{ambiente}_{prefijo}_{secreto}"


def reconocer(llave):
    """La credencial vigente de esa llave, o None. No dice por qué no."""
    partes = llave.split("_")
    if len(partes) != 4 or partes[0] != "tae" or not llave.isascii():
        return None
    _, ambiente, prefijo, secreto = partes
    credencial = (
        CredencialApi.objects
        .select_related("punto_venta__cliente__administrador", "punto_venta__inquilino")
        .filter(prefijo=prefijo, ambiente=ambiente)
        .first()
    )
    if credencial is None or not hmac.compare_digest(credencial.huella, _huella(secreto)):
        return None
    return credencial if credencial.vigente else None


def revocar(prefijo):
    """Apaga una llave para siempre. Devuelve False si no había una activa."""
    return bool(
        CredencialApi.objects.filter(prefijo=prefijo, revocada__isnull=True)
        .update(revocada=timezone.now())
    )
