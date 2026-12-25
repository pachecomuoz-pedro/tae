# API de tiempo aire para puntos de venta externos

## Para quien se conecta

**Base:** `http://31.97.103.118:8080/api/externo/v1` (pruebas)

Cada petición lleva tu llave:

    Authorization: Api-Key tae_test_...

La llave va **solo en tu servidor**: nunca en JavaScript del navegador ni en una
app instalada, y no la subas a tu repositorio.

| Método y ruta | Qué devuelve |
| --- | --- |
| `GET /estado` | Que la llave y la conexión funcionan |
| `GET /catalogo` | Productos de tiempo aire: `sku`, compañía y montos |
| `GET /saldo` | Disponible de tu caja |
| `POST /ventas` | Hace una recarga |
| `GET /ventas/{referencia}` | Cómo terminó una recarga |

No pongas diagonal al final de las rutas.

### Vender

    POST /ventas
    Content-Type: application/json

    {"referencia": "POS1-000123", "sku": "SKU_DEL_CATALOGO",
     "telefono": "9990000000", "monto": "100.00"}

- `referencia`: tuya, única por venta, hasta 40 caracteres (letras, números,
  punto, guion y guion bajo). No distingue mayúsculas. Guárdala antes de enviar.
- `sku`: tal como viene en el catálogo.
- `telefono`: 10 dígitos.
- `monto`: solo para productos de monto abierto; en los fijos se ignora.

Respuesta: `referencia`, `folio`, `desenlace`, `sku`, `telefono`, `monto`,
`autorizacion`, `mensaje`, `repetida`.

| HTTP | Significa | Qué hacer |
| --- | --- | --- |
| 201 | `aprobada` | Entregar comprobante |
| 200 | `rechazada`, o repetiste la referencia | Ver `desenlace` |
| 202 | `sin_resolver` o `en_proceso` | Consultar después. **No vender de nuevo** |
| 400 | Datos mal | Corregir |
| 401 / 403 | Llave no válida / caja suspendida | Avisar al administrador |
| 402 | Sin saldo | Pedir saldo |
| 404 | Producto o referencia desconocidos | Revisar |
| 409 | Referencia usada con otros datos, o regla de negocio | Revisar |
| 429 | Demasiadas peticiones | Esperar |
| 503 | La venta no salió | Reintentar con referencia **nueva** |
| 500, 502, 504 o sin respuesta | No se sabe | Consultar por `referencia` |

Los errores llegan como `{"error": "...", "clave": "..."}`.

Espera al menos **100 segundos** la respuesta de una venta. Si al consultar una
referencia recibes 404 después de un corte, la venta no se registró.

Ejemplo listo para correr: `ejemplos/cliente_api.py`.

## Para quien administra la plataforma

### Instalar en el servidor de pruebas

1. Copia los archivos nuevos al proyecto y reconstruye:
   `docker compose -f deploy/docker-compose.prod.yml --env-file .env up -d --build`
2. `docker compose -f deploy/docker-compose.prod.yml --env-file .env exec api python manage.py migrate`
3. En `.env`: `DJANGO_ALLOWED_HOSTS` debe incluir `31.97.103.118` (sin puerto).

### Dar acceso

1. En la plataforma: crea el Cliente de tu compañero y su caja, apruébala y
   asígnale saldo (y límite, si es bolsa asignada).
2. `python manage.py llave_api cajas` para ver el uuid de la caja.
3. `python manage.py llave_api crear --caja <uuid> --nombre "POS" --dias 90`
4. Entrega la llave por un canal privado. Solo se muestra una vez.

Apagarla: `llave_api listar` y `llave_api revocar <prefijo>`. Para una tienda
más, crea otra caja y otra llave.

### Pendiente antes de producción

- HTTPS con dominio, publicar el puerto 8080 solo en `127.0.0.1` y reactivar el
  bloque de seguridad de `settings.py`. Luego `TAE_API_AMBIENTE=live`.
- Firma HMAC de las peticiones y lista de IPs permitidas.
- Límite de intentos de entrada en las pantallas.
- Pantalla para que el Super Admin administre las llaves.
