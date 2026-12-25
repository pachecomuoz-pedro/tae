"""
Administra las llaves de los puntos de venta externos.

    python manage.py llave_api cajas
    python manage.py llave_api crear --caja <uuid> --nombre "POS compañero" --dias 90
    python manage.py llave_api listar
    python manage.py llave_api revocar <prefijo>
"""
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from apps.core.models import PuntoVenta
from apps.externo import llaves
from apps.externo.models import Ambiente, CredencialApi


class Command(BaseCommand):
    help = "Crea, lista y revoca llaves de API para puntos de venta externos"

    def add_arguments(self, parser):
        parser.add_argument("accion", choices=["cajas", "crear", "listar", "revocar"])
        parser.add_argument("prefijo", nargs="?")
        parser.add_argument("--caja", help="uuid del punto de venta")
        parser.add_argument("--nombre", help="para reconocer la llave")
        parser.add_argument("--ambiente", choices=Ambiente.values, default=Ambiente.PRUEBAS)
        parser.add_argument("--dias", type=int, default=90, help="0 = no caduca")

    def handle(self, *args, **op):
        if op["accion"] == "cajas":
            for p in PuntoVenta.objects.select_related("cliente"):
                self.stdout.write(f"{p.uuid}  {p.estado:10} {p.cliente.nombre} / {p.nombre}")
        elif op["accion"] == "listar":
            for c in CredencialApi.objects.select_related("punto_venta"):
                estado = "vigente" if c.vigente else "apagada"
                self.stdout.write(
                    f"{c.prefijo}  {c.ambiente}  {estado:8} {c.punto_venta.nombre} · "
                    f"{c.nombre} · último uso: {c.ultimo_uso or 'nunca'}"
                )
        elif op["accion"] == "revocar":
            if not op["prefijo"] or not llaves.revocar(op["prefijo"]):
                raise CommandError("No hay una llave activa con ese prefijo")
            self.stdout.write(self.style.SUCCESS("Llave revocada"))
        else:
            if not op["caja"] or not op["nombre"]:
                raise CommandError("Faltan --caja y --nombre")
            try:
                pdv = PuntoVenta.objects.get(uuid=op["caja"])
            except (PuntoVenta.DoesNotExist, ValidationError):
                raise CommandError("No existe esa caja (usa: llave_api cajas)")
            _, llave = llaves.crear(
                pdv, op["nombre"], ambiente=op["ambiente"], dias=op["dias"] or None
            )
            self.stdout.write("Guárdala ahora: no se puede volver a ver.\n")
            self.stdout.write(llave)
