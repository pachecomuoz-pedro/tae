"""
Ejemplo para conectar un punto de venta a la API de tiempo aire.
Corre en el SERVIDOR del punto de venta. Requiere: pip install requests

    TAE_URL=http://SERVIDOR/api/externo/v1  TAE_LLAVE=tae_test_...  python cliente_api.py
        -> prueba la conexión y muestra saldo y catálogo (no vende)

    python cliente_api.py SKU TELEFONO [MONTO]
        -> hace UNA recarga
"""
import os
import sys
import time
import uuid

import requests

URL = os.environ["TAE_URL"].rstrip("/")
sesion = requests.Session()
sesion.headers["Authorization"] = "Api-Key " + os.environ["TAE_LLAVE"]


def consultar(ruta):
    r = sesion.get(f"{URL}/{ruta}", timeout=20)
    print(ruta, r.status_code, r.json())


def recargar(sku, telefono, monto=None):
    # En tu sistema: guarda la referencia en tu base ANTES de enviar.
    referencia = uuid.uuid4().hex
    datos = {"referencia": referencia, "sku": sku, "telefono": telefono}
    if monto:
        datos["monto"] = monto
    print("referencia", referencia)
    try:
        r = sesion.post(f"{URL}/ventas", json=datos, timeout=100)
        print(r.status_code, r.json())
        if r.status_code != 202 and r.status_code < 500:
            return
    except requests.RequestException as e:
        print("Sin respuesta:", e)
    # No se sabe cómo terminó: se CONSULTA, nunca se vende de nuevo.
    for _ in range(6):
        time.sleep(10)
        try:
            r = sesion.get(f"{URL}/ventas/{referencia}", timeout=20)
        except requests.RequestException as e:
            print("Sin respuesta:", e)
            continue
        print(r.status_code, r.json())
        if r.status_code == 200:
            return
    print("Sigue pendiente. Consulta más tarde esta referencia:", referencia)


if __name__ == "__main__":
    if len(sys.argv) >= 3:
        recargar(*sys.argv[1:4])
    else:
        for ruta in ("estado", "saldo", "catalogo"):
            consultar(ruta)
