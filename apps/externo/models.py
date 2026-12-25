"""
Llaves de API para puntos de venta que viven fuera de la plataforma.

Una llave pertenece a UNA caja y no crea un rol nuevo: el sistema externo
opera exactamente con lo que esa caja puede hacer. El saldo, los límites y la
suspensión son los de siempre.
"""
import uuid

from django.db import models
from django.utils import timezone


class Ambiente(models.TextChoices):
    PRUEBAS = "test", "Pruebas"
    PRODUCCION = "live", "Producción"


class CredencialApi(models.Model):
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    punto_venta = models.ForeignKey(
        "core.PuntoVenta", on_delete=models.PROTECT, related_name="credenciales_api"
    )
    nombre = models.CharField(max_length=80)
    ambiente = models.CharField(max_length=4, choices=Ambiente.choices)
    # La parte pública de la llave: sirve para buscarla y nombrarla.
    prefijo = models.CharField(max_length=12, unique=True)
    # SHA-256 del secreto. El secreto completo no se guarda en ningún lado.
    huella = models.CharField(max_length=64)
    creada = models.DateTimeField(default=timezone.now)
    expira = models.DateTimeField(null=True, blank=True)
    revocada = models.DateTimeField(null=True, blank=True)
    ultimo_uso = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "externo_credencial_api"

    def __str__(self):
        return f"{self.nombre} (tae_{self.ambiente}_{self.prefijo})"

    @property
    def vigente(self):
        return self.revocada is None and (self.expira is None or timezone.now() < self.expira)


class VentaExterna(models.Model):
    """
    La `referencia` que mandó el sistema externo y la venta que produjo.

    La restricción única es lo que impide el doble cobro: repetir una
    referencia nunca vuelve a apartar saldo. Va por caja y no por llave, para
    que cambiar de llave no permita repetir una venta.
    """

    punto_venta = models.ForeignKey(
        "core.PuntoVenta", on_delete=models.PROTECT, related_name="+"
    )
    credencial = models.ForeignKey(CredencialApi, on_delete=models.PROTECT, related_name="ventas")
    referencia = models.CharField(max_length=40)
    sku = models.CharField(max_length=60)
    telefono = models.CharField(max_length=10)
    monto_pedido = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    operacion = models.OneToOneField(
        "saldo.Operacion", null=True, on_delete=models.PROTECT, related_name="+"
    )
    creada = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "externo_venta"
        constraints = [
            models.UniqueConstraint(
                fields=["punto_venta", "referencia"], name="venta_externa_referencia_unica"
            )
        ]
