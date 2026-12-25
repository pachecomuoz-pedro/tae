"""
El catálogo de errores de producción de Emida (apps/proveedor/errores.py).

Los cuatro errores que mandó Emida, cada uno por los DOS caminos por los que
puede llegar (HTTP de error, o HTTP 200 con un responseCode que no es 0/00),
porque no sabemos cuál usa Emida en cada caso y la clasificación no debe
depender de eso.

Lo que se vigila:
  - que cada error se reconozca y se le diga al cajero algo que sirva;
  - que "500" no se adivine: dos errores distintos comparten ese código;
  - que el saldo siempre se libere y la evidencia conserve el texto ORIGINAL
    de Emida (es lo que se le muestra a Emida, no lo que ve el cajero).
"""
from django.test import SimpleTestCase

from apps.proveedor import errores
from apps.proveedor.cliente import RechazoProveedor, Respuesta
from apps.proveedor.emulador import Emulador, _Resp
from apps.proveedor.modelos import Desenlace, RegistroEnvio
from apps.saldo import services

from .test_cierre import Base


class ConCodigo(Emulador):
    """Emida contesta HTTP 200, pero con un responseCode de error y su texto."""

    def __init__(self, codigo, texto, **kw):
        super().__init__(aprobar=False, response_code=codigo, **kw)
        self._texto = texto

    def _armar(self, invoice, cuerpo):
        datos = super()._armar(invoice, cuerpo)
        datos["responseMessage"] = self._texto
        return datos


class ConHttp500(Emulador):
    """Emida contesta HTTP 500 con su sobre habitual y `data: null`."""

    def __init__(self, texto, **kw):
        super().__init__(**kw)
        self._texto = texto

    def _topup(self, headers, cuerpo, timeout):
        return _Resp(500, {"success": False, "data": None, "message": self._texto, "code": 500})


class ConSobre200(ConHttp500):
    """El mismo error, pero con HTTP 200: el código vive solo en el sobre."""

    def _topup(self, headers, cuerpo, timeout):
        return _Resp(200, {"success": False, "data": None, "message": self._texto, "code": 500})


class Clasificacion(SimpleTestCase):
    def test_los_cuatro_errores_del_catalogo_de_produccion(self):
        casos = [
            ("FAILED - PROCESSING ERROR", "9", "producto_no_autorizado"),
            ("FAILED - INVALID PRODUCT CODE", "5", "codigo_producto_invalido"),
            ("INVALID TERMINAL SITE ID", "500", "terminal_site_invalida"),
            ("RegCode Not found", "500", "clerk_invalido"),
        ]
        for texto, codigo, esperado in casos:
            with self.subTest(texto=texto):
                e = errores.clasificar(textos=[texto], codigos=[codigo])
                self.assertEqual(e.clave, esperado)

    def test_el_codigo_500_se_distingue_por_el_texto(self):
        """Dos errores distintos, un solo código: lo único que los separa es el mensaje."""
        site = errores.clasificar(textos=["INVALID TERMINAL SITE ID"], codigos=["500"])
        clerk = errores.clasificar(textos=["RegCode Not found"], codigos=["500"])
        self.assertNotEqual(site.clave, clerk.clave)

    def test_el_codigo_9_manda_aunque_el_texto_diga_otra_cosa(self):
        """El texto dice 'PROCESSING ERROR'; el catálogo dice que en realidad es 'no autorizado'."""
        e = errores.clasificar(textos=["FAILED - PROCESSING ERROR"], codigos=["9"])
        self.assertEqual(e.clave, "producto_no_autorizado")
        self.assertIn("no está autorizado", e.cajero)

    def test_mayusculas_acentos_y_signos_no_importan(self):
        for texto in ("regcode not found", "REGCODE NOT FOUND.", "  RegCode   Not-found ",
                      "Reg Code Not Found"):
            with self.subTest(texto=texto):
                self.assertEqual(errores.clasificar(textos=[texto]).clave, "clerk_invalido")
        self.assertEqual(
            errores.clasificar(textos=["Invalid terminal Site ID!"]).clave,
            "terminal_site_invalida",
        )

    def test_un_500_sin_texto_conocido_no_se_adivina(self):
        self.assertIsNone(errores.clasificar(textos=["Internal Server Error"], codigos=["500"]))
        self.assertIsNone(errores.clasificar(codigos=["500"]))

    def test_un_processing_error_con_otro_codigo_no_es_el_9(self):
        """El texto genérico solo es 'no autorizado' con el código 9."""
        self.assertIsNone(errores.clasificar(textos=["FAILED - PROCESSING ERROR"], codigos=["51"]))
        self.assertIsNone(errores.clasificar(textos=["FAILED - PROCESSING ERROR"]))

    def test_los_codigos_se_comparan_enteros(self):
        for codigo in ("90", "19", "09", "95", "500"):
            with self.subTest(codigo=codigo):
                self.assertIsNone(errores.clasificar(codigos=[codigo]))

    def test_lee_el_texto_y_el_codigo_dentro_del_sobre_y_de_data(self):
        r = RechazoProveedor(
            "HTTP 500", http=500,
            cuerpo={"success": False, "code": 500,
                    "data": {"responseCode": "9", "responseMessage": "FAILED - PROCESSING ERROR"}},
        )
        self.assertEqual(errores.de_rechazo(r).clave, "producto_no_autorizado")

    def test_la_respuesta_200_con_el_error_solo_en_el_sobre(self):
        r = Respuesta.desde(
            "topup", 200, {"success": False, "data": None, "message": "RegCode Not found", "code": 500}
        )
        self.assertEqual(r.codigo_sobre, "500")
        self.assertEqual(errores.de_respuesta(r).clave, "clerk_invalido")

    def test_cada_entrada_dice_algo_util(self):
        for e in errores.CATALOGO:
            with self.subTest(e=e.clave):
                self.assertIn("No se te cobró", e.cajero)  # lo primero que quiere saber el cajero
                self.assertIn(e.atiende, ("administrador", "soporte"))
                self.assertGreater(len(e.soporte), 60)
                self.assertTrue(e.textos or e.codigos)
        # Los de configuración tumban todas las ventas y lo dicen.
        for clave in ("terminal_site_invalida", "clerk_invalido"):
            self.assertTrue(errores.por_clave(clave).afecta_todo)
        for clave in ("producto_no_autorizado", "codigo_producto_invalido"):
            self.assertFalse(errores.por_clave(clave).afecta_todo)


class EnLaVenta(Base):
    CASOS = {
        # clave esperada: (cómo contesta el emulador, texto original de Emida)
        "producto_no_autorizado": (lambda: ConCodigo("9", "FAILED - PROCESSING ERROR"),
                                   "FAILED - PROCESSING ERROR"),
        "codigo_producto_invalido": (lambda: ConCodigo("5", "FAILED - INVALID PRODUCT CODE"),
                                     "FAILED - INVALID PRODUCT CODE"),
        "terminal_site_invalida": (lambda: ConHttp500("INVALID TERMINAL SITE ID"),
                                   "INVALID TERMINAL SITE ID"),
        "clerk_invalido": (lambda: ConHttp500("RegCode Not found"), "RegCode Not found"),
    }

    def test_los_cuatro_se_reconocen_rechazan_y_liberan_el_saldo(self):
        for clave, (emulador, texto) in self.CASOS.items():
            with self.subTest(clave=clave):
                em = emulador()
                cierre = self.vender(em)
                self.assertEqual(cierre.desenlace, Desenlace.RECHAZADA)
                self.assertEqual(cierre.error.clave, clave)
                self.assertEqual(em.cobros(), 0)
                bolsa = services.bolsa_de(self.m.cliente)
                self.assertEqual(bolsa.saldo, self.saldo_inicial)
                self.assertEqual(bolsa.reservado, 0)
                # La evidencia conserva el texto ORIGINAL de Emida, no el del cajero.
                self.assertIn(texto, RegistroEnvio.objects.latest("pk").response_message)

    def test_los_dos_500_tambien_se_reconocen_si_llegan_con_http_200(self):
        for clave, texto in (("terminal_site_invalida", "INVALID TERMINAL SITE ID"),
                             ("clerk_invalido", "RegCode Not found")):
            with self.subTest(clave=clave):
                cierre = self.vender(ConSobre200(texto))
                self.assertEqual(cierre.desenlace, Desenlace.RECHAZADA)
                self.assertEqual(cierre.error.clave, clave)
                self.assertEqual(services.bolsa_de(self.m.cliente).saldo, self.saldo_inicial)

    def test_un_500_desconocido_se_rechaza_igual_pero_sin_inventar_una_causa(self):
        cierre = self.vender(ConHttp500("Internal Server Error"))
        self.assertEqual(cierre.desenlace, Desenlace.RECHAZADA)
        self.assertIsNone(cierre.error)
        self.assertEqual(cierre.mensaje, "Internal Server Error")

    def test_un_rechazo_comun_no_se_confunde_con_el_catalogo(self):
        cierre = self.vender(Emulador(aprobar=False, response_code="51"))
        self.assertEqual(cierre.desenlace, Desenlace.RECHAZADA)
        self.assertIsNone(cierre.error)

    def test_la_bitacora_avisa_quien_tiene_que_actuar(self):
        with self.assertLogs("tae.emida", level="INFO") as logs:
            self.vender(ConHttp500("INVALID TERMINAL SITE ID"))
        linea = next(t for t in logs.output if "ERROR_EMIDA" in t)
        self.assertTrue(linea.startswith("ERROR:"), linea)  # config rota: sube a ERROR
        self.assertIn("causa=terminal_site_invalida", linea)
        self.assertIn("atiende=soporte", linea)
        self.assertIn("afecta_todas_las_ventas=si", linea)
        self.assertIn("PROVEEDOR_SITE_ID", linea)
        self.assertTrue(any("CIERRE" in t and "causa=terminal_site_invalida" in t
                            for t in logs.output))

    def test_un_error_de_producto_es_warning_y_no_dice_que_todo_falla(self):
        with self.assertLogs("tae.emida", level="INFO") as logs:
            self.vender(ConCodigo("9", "FAILED - PROCESSING ERROR"))
        linea = next(t for t in logs.output if "ERROR_EMIDA" in t)
        self.assertTrue(linea.startswith("WARNING:"), linea)
        self.assertIn("afecta_todas_las_ventas=no", linea)
