"""
On-ramp: cuando la venta sale y no hay una respuesta concluyente, se consulta
por lookup (Invoice-No) a los 40 s desde el envío y luego cada 10 s, hasta 3
veces. Es lo que Emida revisa en la certificación ("recuperación por lookup").
"""
from apps.proveedor import on_ramp
from apps.proveedor.emulador import Emulador, _Resp
from apps.proveedor.modelos_on_ramp import DesenlaceOnRamp, RegistroOnRamp
from apps.proveedor.tests.test_on_ramp import BaseOnRamp, Pendiente, TELEFONO
from apps.saldo.models import EstadoReserva


class TimeoutQueSiEntro(Emulador):
    """El proveedor la procesa, pero la respuesta se pierde (timeout del cliente)."""

    def __init__(self, *, aprobar=True, **kw):
        super().__init__(responde_en=35, aprobar=aprobar, **kw)  # > timeout_venta (30), < 40 s


class PendienteQueSeResuelve(Pendiente):
    """PENDING al enviar; en el lookup ya trae el desenlace."""

    def __init__(self, final, **kw):
        super().__init__(**kw)
        self.final = final

    def _lookup(self, invoice, timeout):
        return _Resp(200, {"transactionId": "172670349", "status": self.final})


class LookupInmediato(BaseOnRamp):
    def lineas(self, cm):
        return [r.getMessage() for r in cm.records if r.name == "tae.emida"]

    def test_timeout_espera_40s_desde_el_envio_y_consulta_antes_de_cerrar(self):
        self.usar(TimeoutQueSiEntro())
        cierre = self.vender(amount=100)

        self.assertEqual(len(self.emulador.lookups), 1)
        # El lookup va por Invoice-No, no por transactionId.
        registro = RegistroOnRamp.objects.get()
        self.assertTrue(self.emulador.lookups[0]["ruta"].endswith(f"/lookup/invoice-no/{registro.invoice_no}"))
        # 30 s de timeout del envío + la espera hasta los 40 s.
        self.assertGreaterEqual(self.emulador.reloj, 40)

    def test_timeout_con_transaccion_completada_se_captura(self):
        self.usar(TimeoutQueSiEntro(aprobar=True))
        cierre = self.vender(amount=100)

        self.assertEqual(cierre.desenlace, "aprobada")
        self.assertEqual(self.estado_reserva(cierre), EstadoReserva.CAPTURADA)
        registro = RegistroOnRamp.objects.get()
        self.assertEqual(registro.desenlace, DesenlaceOnRamp.APROBADA)
        self.assertTrue(registro.transaction_id)
        self.assertEqual(
            list(registro.intentos_detalle.values_list("tipo", "aprobada")),
            [("envio", False), ("lookup", True)],
        )
        self.assertEqual(self.emulador.cobros(), 1)

    def test_timeout_con_transaccion_fallida_se_libera(self):
        self.usar(TimeoutQueSiEntro(aprobar=False))
        cierre = self.vender(amount=100)

        self.assertEqual(cierre.desenlace, "rechazada")
        self.assertEqual(self.estado_reserva(cierre), EstadoReserva.LIBERADA)
        self.assertEqual(self.emulador.cobros(), 0)

    def test_pendiente_se_resuelve_con_el_lookup(self):
        for final, desenlace, estado in (
            ("COMPLETED", "aprobada", EstadoReserva.CAPTURADA),
            ("FAILED", "rechazada", EstadoReserva.LIBERADA),
        ):
            with self.subTest(final=final):
                self.usar(PendienteQueSeResuelve(final))
                cierre = self.vender(amount=10)
                self.assertEqual(cierre.desenlace, desenlace)
                self.assertEqual(self.estado_reserva(cierre), estado)
                self.assertEqual(len(self.emulador.lookups), 1)

    def test_pendiente_que_sigue_pendiente_hace_las_3_consultas_y_queda_abierta(self):
        self.usar(Pendiente())
        cierre = self.vender(amount=100)

        self.assertEqual(len(self.emulador.lookups), 3)
        self.assertEqual(cierre.desenlace, "sin_resolver")
        self.assertEqual(self.estado_reserva(cierre), EstadoReserva.ACTIVA)
        # Conserva el identificador que dio el proveedor para la conciliación.
        self.assertEqual(RegistroOnRamp.objects.get().transaction_id, "172670349")
        self.assertEqual(cierre.transaction_id, "172670349")

    def test_5xx_tambien_consulta_y_un_404_no_libera(self):
        self.usar(Emulador(rechazar_http=503))
        cierre = self.vender(amount=100)

        self.assertEqual(len(self.emulador.lookups), 3)
        self.assertEqual(cierre.desenlace, "sin_resolver")
        self.assertEqual(self.estado_reserva(cierre), EstadoReserva.ACTIVA)

    def test_nunca_responde_ni_el_lookup_deja_todo_como_estaba(self):
        self.usar(Emulador(nunca_responde=True))
        cierre = self.vender(amount=100)

        self.assertEqual(len(self.emulador.lookups), 3)
        self.assertEqual(cierre.desenlace, "sin_resolver")
        self.assertEqual(self.estado_reserva(cierre), EstadoReserva.ACTIVA)

    def test_401_y_4xx_no_consultan(self):
        for http in (401, 422):
            with self.subTest(http=http):
                self.usar(Emulador(rechazar_http=http))
                try:
                    self.vender(amount=10)
                except on_ramp.ProveedorNoDisponible:
                    pass
                self.assertEqual(self.emulador.lookups, [])

    def test_aprobada_directa_no_consulta(self):
        self.usar(Emulador())
        self.assertEqual(self.vender(amount=10).desenlace, "aprobada")
        self.assertEqual(self.emulador.lookups, [])

    def test_el_tiempo_respeta_40s_y_luego_10s_entre_consultas(self):
        esperas = []
        anterior = on_ramp._dormir
        on_ramp._dormir = lambda s: (esperas.append(s), self.emulador.avanzar(s))
        self.addCleanup(setattr, on_ramp, "_dormir", anterior)
        self.usar(Emulador(nunca_responde=True))

        self.vender(amount=100)

        # nunca_responde: el envío agota su timeout (30 s) y faltan 10 s para los 40.
        self.assertEqual(len(esperas), 3)          # 1 espera inicial + 2 entre consultas
        self.assertEqual(esperas[1:], [10, 10])

    def test_la_bitacora_muestra_el_lookup_en_orden(self):
        self.usar(TimeoutQueSiEntro())
        with self.assertLogs("tae.emida", level="DEBUG") as cm:
            self.vender(amount=100)
        texto = "\n".join(self.lineas(cm))
        orden = ["ON_RAMP_INICIO", "TIMEOUT", "ESPERA_LOOKUP", "LOOKUP_INTENTO",
                 "metodo=lookup", "LOOKUP_RESULTADO", "ON_RAMP_CIERRE"]
        posiciones = [texto.find(e) for e in orden]
        self.assertNotIn(-1, posiciones, texto)
        self.assertEqual(posiciones, sorted(posiciones), texto)
        self.assertIn("flujo=on_ramp", texto)
        # Lo que Emida lee en el veredicto del lookup: aprobada, no "no".
        self.assertIn("VEREDICTO        metodo=lookup invoice=", texto)
        self.assertNotIn("metodo=lookup invoice=1 aprobada=no", texto)
        self.assertIn("/lookup/invoice-no/", texto)
        self.assertNotIn(TELEFONO, texto)


class ConteoDesdeElEnvio(BaseOnRamp):
    def test_los_40s_se_cuentan_desde_que_el_post_salio_no_desde_el_login(self):
        """
        Emida midió 36 s entre el inicio y el primer lookup: el login que va
        antes del POST estaba contando dentro de los 40 s.
        """
        import time as _t
        from apps.proveedor.cliente import SinRespuesta

        class Falso:
            class config:
                lookup_desde_envio = 40
                espera_entre_lookups = 10
                max_lookups = 1
            ultimo_envio = None

            def lookup(self, invoice):
                raise SinRespuesta("x")

        self.usar(Emulador(nunca_responde=True))
        self.vender(amount=10)  # deja un registro y una reserva reales
        registro = RegistroOnRamp.objects.get()
        esperas = []
        ahora = _t.monotonic()
        falso = Falso()
        falso.ultimo_envio = ahora - 30     # el POST salió hace 30 s (venció su timeout)

        # `salio` (4 s antes, cuando se pidió el login) daría una espera de 6 s.
        on_ramp._resolver_por_lookup(
            falso, registro, registro.operacion.reserva,
            salio=ahora - 34, dormir=esperas.append, motivo="t",
        )
        self.assertAlmostEqual(esperas[0], 10, delta=0.5)   # 40 - 30, no 40 - 34
