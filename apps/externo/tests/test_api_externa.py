"""La API para puntos de venta externos, vista desde fuera."""
from django.core.cache import cache
from django.test import Client, override_settings
from django.conf import settings

from apps.api import proveedor as puente
from apps.api.tests.test_api import BaseAPI, cliente_con
from apps.core.models import EstadoPuntoVenta
from apps.externo import llaves
from apps.externo.models import VentaExterna
from apps.proveedor.emulador import Emulador
from apps.saldo import services

BASE = "/api/externo/v1/"


class ApiExterna(BaseAPI):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.credencial, self.llave = llaves.crear(self.m.pdv, "POS de prueba")

    def pedir(self, metodo, ruta, datos=None, llave=None, **extra):
        extra.setdefault("HTTP_AUTHORIZATION", f"Api-Key {llave or self.llave}")
        c = Client(enforce_csrf_checks=True)
        if metodo == "post":
            return c.post(BASE + ruta, datos, content_type="application/json", **extra)
        return c.get(BASE + ruta, **extra)

    def vender(self, referencia="POS-1", **cambios):
        datos = {"referencia": referencia, "sku": "TEL-TAE-100", "telefono": "9991234567"}
        datos.update(cambios)
        return self.pedir("post", "ventas", datos)

    def saldo(self):
        return services.bolsa_de(self.m.cliente).saldo

    def test_sin_llave_o_con_llave_mala_no_entra(self):
        for extra in ({"HTTP_AUTHORIZATION": ""},
                      {"HTTP_AUTHORIZATION": f"Api-Key {self.llave[:-1]}x"},
                      {"HTTP_AUTHORIZATION": "Api-Key basura"}):
            r = self.pedir("get", "estado", **extra)
            self.assertEqual(r.status_code, 401, extra)
            self.assertEqual(r.json()["clave"], "llave")

    def test_llave_revocada_o_vencida_no_entra(self):
        _, vencida = llaves.crear(self.m.pdv, "vieja", dias=-1)
        self.assertEqual(self.pedir("get", "estado", llave=vencida).status_code, 401)
        self.assertEqual(self.pedir("get", "estado").status_code, 200)
        llaves.revocar(self.credencial.prefijo)
        self.assertEqual(self.pedir("get", "estado").status_code, 401)

    def test_no_se_guarda_el_secreto(self):
        self.assertNotIn(self.llave.split("_")[3], self.credencial.huella)

    def test_la_llave_no_sirve_en_las_rutas_internas(self):
        r = Client().get("/api/saldo", HTTP_AUTHORIZATION=f"Api-Key {self.llave}")
        self.assertIn(r.status_code, (401, 403))

    def test_llave_de_produccion(self):
        _, viva = llaves.crear(self.m.pdv, "live", ambiente="live")
        # En un servidor de pruebas no se acepta.
        self.assertEqual(self.pedir("get", "estado", llave=viva).status_code, 401)
        with override_settings(TAE={**settings.TAE, "API_AMBIENTE": "live"}):
            self.assertEqual(self.pedir("get", "estado", llave=viva).status_code, 401)
            r = self.pedir("get", "estado", llave=viva, secure=True)
            self.assertEqual(r.status_code, 200, r.content)

    def test_catalogo_y_saldo(self):
        self.assertEqual(self.pedir("get", "catalogo").json()[0]["sku"], "TEL-TAE-100")
        self.assertEqual(self.pedir("get", "saldo").json()["disponible"], "5000.0000")

    def test_venta_aprobada_y_consulta(self):
        antes = self.saldo()
        r = self.vender()
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["desenlace"], "aprobada")
        self.assertEqual(antes - self.saldo(), 100)
        c = self.pedir("get", "ventas/POS-1")
        self.assertEqual(c.status_code, 200)
        self.assertEqual(c.json()["folio"], r.json()["folio"])

    def test_repetir_la_referencia_no_cobra_dos_veces(self):
        primera = self.vender()
        antes = self.saldo()
        segunda = self.vender()
        self.assertEqual(segunda.status_code, 200)
        self.assertTrue(segunda.json()["repetida"])
        self.assertEqual(segunda.json()["folio"], primera.json()["folio"])
        self.assertEqual(self.saldo(), antes)
        self.assertEqual(len(self.emulador.topups), 1)

    def test_misma_referencia_con_otros_datos(self):
        self.vender()
        self.assertEqual(self.vender(telefono="9997654321").status_code, 409)

    def test_datos_malos_no_apartan_saldo(self):
        antes = self.saldo()
        for cambios in ({"telefono": "123"}, {"telefono": "99912345ab"},
                        {"referencia": "con espacio"}, {"monto": "abc"}):
            self.assertEqual(self.vender(**cambios).status_code, 400, cambios)
        self.assertEqual(self.vender(sku="NO-EXISTE").status_code, 404)
        self.assertEqual(self.saldo(), antes)
        self.assertFalse(VentaExterna.objects.exists())

    def test_sin_saldo_la_referencia_queda_libre(self):
        from apps.saldo.models import BolsaPuntoVenta
        BolsaPuntoVenta.objects.filter(punto_venta=self.m.pdv).update(limite=0)
        self.assertEqual(self.vender().status_code, 402)
        self.assertFalse(VentaExterna.objects.exists())

    def test_sin_respuesta_queda_sin_resolver(self):
        self.emulador = Emulador(nunca_responde=True)
        puente.usar_fabrica(lambda: cliente_con(self.emulador))
        r = self.vender()
        self.assertEqual(r.status_code, 202, r.content)
        self.assertEqual(self.pedir("get", "ventas/POS-1").status_code, 202)
        self.assertEqual(self.vender().status_code, 202)
        self.assertEqual(len(self.emulador.topups), 1)

    def test_caja_suspendida_no_vende_pero_si_consulta(self):
        self.vender()
        self.m.pdv.estado = EstadoPuntoVenta.SUSPENDIDO
        self.m.pdv.save()
        self.assertEqual(self.vender("POS-2").status_code, 403)
        self.assertEqual(self.pedir("get", "ventas/POS-1").status_code, 200)

    def test_una_caja_no_ve_las_ventas_de_otra(self):
        self.vender()
        _, otra = llaves.crear(self.m.otra_caja, "otra")
        self.assertEqual(self.pedir("get", "ventas/POS-1", llave=otra).status_code, 404)

    def test_limite_de_peticiones(self):
        with override_settings(TAE={**settings.TAE, "API_LIMITE_PETICIONES": "2/min"}):
            codigos = [self.pedir("get", "estado").status_code for _ in range(3)]
        self.assertEqual(codigos, [200, 200, 429])
