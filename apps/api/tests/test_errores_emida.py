"""Lo que recibe el cajero cuando Emida rechaza una venta con un error del catálogo."""
from decimal import Decimal as D

from apps.api import proveedor as puente
from apps.proveedor.emulador import Emulador
from apps.proveedor.tests.test_errores import ConCodigo, ConHttp500
from apps.saldo import services

from .test_api import BaseAPI, cliente_con


class ErroresDeEmidaPorHTTP(BaseAPI):
    def vender(self, emulador):
        self.emulador = emulador
        puente.usar_fabrica(lambda: cliente_con(emulador))
        antes = services.bolsa_de(self.m.cliente).saldo
        r = self.como("luis@laermita.mx").post(
            "/api/venta", {"sku": "TEL-TAE-100", "cuenta": "9991234567"},
            content_type="application/json",
        )
        self.assertEqual(services.bolsa_de(self.m.cliente).saldo, antes)  # nada se cobró
        return r

    def test_el_cajero_recibe_un_texto_que_dice_algo_y_soporte_el_original(self):
        r = self.vender(ConCodigo("9", "FAILED - PROCESSING ERROR"))
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual(d["desenlace"], "rechazada")
        self.assertIn("no está autorizado", d["mensaje"])
        self.assertIn("No se te cobró", d["mensaje"])
        self.assertNotIn("PROCESSING ERROR", d["mensaje"])
        self.assertEqual(d["mensaje_proveedor"], "FAILED - PROCESSING ERROR")
        self.assertEqual(d["codigo"], "9")
        self.assertEqual(d["causa"], "producto_no_autorizado")
        self.assertEqual(d["atiende"], "administrador")
        self.assertFalse(d["reintentable"])

    def test_los_dos_500_llegan_distintos_y_apuntan_a_soporte(self):
        site = self.vender(ConHttp500("INVALID TERMINAL SITE ID")).json()
        clerk = self.vender(ConHttp500("RegCode Not found")).json()
        self.assertEqual(site["causa"], "terminal_site_invalida")
        self.assertEqual(clerk["causa"], "clerk_invalido")
        self.assertEqual(site["atiende"], "soporte")
        self.assertEqual(site["codigo"], "HTTP 500")
        self.assertEqual(clerk["mensaje_proveedor"], "RegCode Not found")

    def test_un_rechazo_que_no_es_del_catalogo_queda_como_estaba(self):
        d = self.vender(Emulador(aprobar=False, response_code="51")).json()
        self.assertEqual(d["desenlace"], "rechazada")
        self.assertEqual(d["codigo"], "51")
        for campo in ("causa", "atiende", "mensaje_proveedor", "reintentable"):
            self.assertNotIn(campo, d)
