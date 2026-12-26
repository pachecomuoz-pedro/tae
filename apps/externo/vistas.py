"""
Los cinco endpoints para puntos de venta externos (/api/externo/v1/).

Misma regla que en apps/api: la venta pasa por `identidad/acciones.py`; aquí
no se mueve dinero directamente.
"""
import logging
from decimal import Decimal

from django.db import IntegrityError, transaction
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.api.proveedor import cerrar_con_proveedor
from apps.api.vistas import error, manejar
from apps.catalogo import servicios as catalogo
from apps.catalogo.models import ProductoLogico, TipoProducto
from apps.identidad import acciones
from apps.proveedor.modelos import Desenlace, RegistroEnvio
from apps.saldo import services

from .models import VentaExterna
from .seguridad import (
    AutenticacionPorLlave,
    CajaOperativa,
    LimiteDeVentas,
    LimitePorLlave,
)

log = logging.getLogger("tae.externo")

EN_PROCESO = "en_proceso"


def _pesos(valor):
    """Hacia fuera los importes van siempre con 2 decimales (la base guarda 4)."""
    return None if valor is None else f"{Decimal(valor):.2f}"


class PeticionVenta(serializers.Serializer):
    referencia = serializers.RegexField(r"^[A-Za-z0-9._-]{1,40}\Z")
    sku = serializers.CharField(max_length=60)
    telefono = serializers.RegexField(r"^[0-9]{10}\Z")
    # Se aceptan ceros de más ("10.0000"), pero no fracciones de centavo.
    monto = serializers.DecimalField(
        max_digits=14, decimal_places=4, min_value=Decimal("1"), required=False
    )

    def validate_monto(self, valor):
        centavos = valor.quantize(Decimal("0.01"))
        if centavos != valor:
            raise serializers.ValidationError("Usa máximo 2 decimales")
        return centavos


class VistaExterna(APIView):
    authentication_classes = [AutenticacionPorLlave]
    permission_classes = [CajaOperativa]
    throttle_classes = [LimitePorLlave]

    def finalize_response(self, request, response, *args, **kwargs):
        respuesta = super().finalize_response(request, response, *args, **kwargs)
        # Bitácora de accesos: nunca la llave ni el teléfono.
        credencial = getattr(request, "_auth", None)
        log.info(
            "%s %s llave=%s ip=%s ip_declarada=%s http=%s",
            request.method, request.path,
            getattr(credencial, "prefijo", "-"),
            request.META.get("REMOTE_ADDR"), request.META.get("HTTP_X_REAL_IP", "-"),
            respuesta.status_code,
        )
        return respuesta

    def handle_exception(self, exc):
        """Los errores de acceso con la misma forma que el resto de la API."""
        respuesta = super().handle_exception(exc)
        detalle = respuesta.data.get("detail") if isinstance(respuesta.data, dict) else None
        if detalle is not None:
            clave = {401: "llave", 403: "permiso", 429: "limite_peticiones"}.get(
                respuesta.status_code, "peticion"
            )
            respuesta.data = {"error": str(detalle), "clave": clave}
        return respuesta


class Estado(VistaExterna):
    def get(self, request):
        return Response({
            "ok": True,
            "punto_venta": request.user.punto_venta.nombre,
            "ambiente": request.auth.ambiente,
        })


class Catalogo(VistaExterna):
    def get(self, request):
        productos = catalogo.vendibles(request.user.inquilino, TipoProducto.TIEMPO_AIRE)
        return Response([
            {
                "sku": p.sku, "nombre": p.nombre, "carrier": p.carrier.nombre,
                "tipo_monto": p.tipo_monto, "monto_fijo": _pesos(p.monto_fijo),
                "monto_min": _pesos(p.monto_min), "monto_max": _pesos(p.monto_max),
                "multiplo": _pesos(p.multiplo),
            }
            for p in productos
        ])


class Saldo(VistaExterna):
    def get(self, request):
        estado = services.estado_de_venta(request.user.punto_venta)
        return Response({
            "disponible": _pesos(estado["disponible"]),
            "puede_vender": estado["puede"],
            "motivo": estado["motivo"],
        })


def _cuerpo(venta, *, repetida=False):
    """Cómo va una venta, leído de lo que quedó guardado."""
    envio = RegistroEnvio.objects.filter(operacion=venta.operacion).first()
    desenlace = EN_PROCESO
    if envio is not None and envio.desenlace != Desenlace.PENDIENTE:
        desenlace = envio.desenlace
    return {
        "referencia": venta.referencia,
        "folio": venta.operacion.folio,
        "desenlace": desenlace,
        "sku": venta.sku,
        "telefono": venta.telefono,
        "monto": _pesos(venta.operacion.reserva.monto),
        # La que pide la compañía si el usuario final reclama.
        "autorizacion": (envio.carrier_control_no or envio.control_no) if envio else "",
        "mensaje": envio.response_message if envio else "",
        "repetida": repetida,
    }


def _codigo(desenlace, nueva):
    if desenlace in (Desenlace.SIN_RESOLVER, EN_PROCESO):
        return status.HTTP_202_ACCEPTED
    if desenlace == Desenlace.APROBADA and nueva:
        return status.HTTP_201_CREATED
    return status.HTTP_200_OK


def _previa(pdv, referencia):
    return (
        VentaExterna.objects.select_related("operacion__reserva")
        .filter(punto_venta=pdv, referencia=referencia)
        .first()
    )


def _repetida(venta, datos):
    """La referencia ya se usó: la misma venta, o un error si cambiaron los datos."""
    pedido = (datos["sku"].upper(), datos["telefono"], datos.get("monto"))
    if pedido != (venta.sku, venta.telefono, venta.monto_pedido):
        return error(
            "Esa referencia ya se usó con otros datos",
            status.HTTP_409_CONFLICT, clave="referencia",
        )
    cuerpo = _cuerpo(venta, repetida=True)
    return Response(cuerpo, status=_codigo(cuerpo["desenlace"], nueva=False))


@manejar
def _vender(request):
    peticion = PeticionVenta(data=request.data)
    if not peticion.is_valid():
        campo, mensajes = next(iter(peticion.errors.items()))
        return error(f"{campo}: {mensajes[0]}", status.HTTP_400_BAD_REQUEST, clave="datos")
    datos = peticion.validated_data
    pdv = request.user.punto_venta

    venta = _previa(pdv, datos["referencia"])
    if venta is not None:
        return _repetida(venta, datos)

    producto = ProductoLogico.objects.filter(
        sku=datos["sku"].upper(), inquilino=request.user.inquilino,
        tipo=TipoProducto.TIEMPO_AIRE,
    ).first()
    if producto is None:
        return error("Producto desconocido", status.HTTP_404_NOT_FOUND, clave="producto")

    try:
        # La referencia y la reserva se guardan juntas o no se guarda ninguna.
        with transaction.atomic():
            venta = VentaExterna.objects.create(
                punto_venta=pdv, credencial=request.auth,
                referencia=datos["referencia"], sku=producto.sku,
                telefono=datos["telefono"], monto_pedido=datos.get("monto"),
            )
            reserva = acciones.vender(request.user, pdv, producto, datos.get("monto"))
            venta.operacion = reserva.operacion
            venta.save(update_fields=["operacion"])
    except IntegrityError:
        # Otra petición con la misma referencia ganó la carrera.
        previa = _previa(pdv, datos["referencia"])
        if previa is None:
            raise
        return _repetida(previa, datos)

    # Fuera de la transacción: habla con el proveedor y puede tardar.
    cierre = cerrar_con_proveedor(reserva, account_id=datos["telefono"], producto=producto)

    cuerpo = _cuerpo(venta)
    error_emida = cierre.error
    if error_emida is not None:
        cuerpo["mensaje"] = error_emida.cajero
    return Response(cuerpo, status=_codigo(cuerpo["desenlace"], nueva=True))


class Ventas(VistaExterna):
    throttle_classes = [LimitePorLlave, LimiteDeVentas]

    def post(self, request):
        return _vender(request)


class Venta(VistaExterna):
    # Consultar una venta se permite aunque la caja se haya suspendido
    # después: hay que poder saber cómo terminó.
    permission_classes = []

    def get(self, request, referencia):
        venta = _previa(request.user.punto_venta, referencia)
        if venta is None:
            return error("No hay venta con esa referencia",
                         status.HTTP_404_NOT_FOUND, clave="referencia")
        cuerpo = _cuerpo(venta)
        return Response(cuerpo, status=_codigo(cuerpo["desenlace"], nueva=False))