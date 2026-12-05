"""
Catálogo de errores de Emida: qué significan de verdad y qué se le dice a cada quién.

Emida contesta con textos técnicos que no le sirven a nadie en la caja
("FAILED - PROCESSING ERROR") y, peor, a veces con un texto que dice una cosa y
un código que dice otra. Este módulo traduce cada error del catálogo de
producción a cuatro cosas distintas:

    cajero       lo que ve quien está vendiendo: qué pasó con SU dinero y qué hace
    soporte      lo que necesita quien lo arregla: causa y dónde corregirla
    atiende      quién tiene que actuar (administrador o soporte), no el cajero
    afecta_todo  True si, mientras no se corrija, TODA venta va a fallar igual

Fuente: catálogo de errores para producción que mandó Emida. Si Emida agrega o
cambia uno, es una entrada nueva en CATALOGO y una prueba en
tests/test_errores.py; no hay que tocar nada más.

Cómo se reconoce un error (ver `clasificar`):

  1. Por el TEXTO, normalizado (sin acentos, sin mayúsculas, sin signos). Va
     primero porque "INVALID TERMINAL SITE ID" y "RegCode Not found" llegan los
     dos con código 500: el código solo no los distingue.
  2. Por el CÓDIGO (responseCode), para los que Emida contesta con un texto
     genérico. El código 9 dice "PROCESSING ERROR", pero en producción significa
     "producto no autorizado para la terminal".

Un 500 suelto, sin ninguno de los textos conocidos, NO se clasifica: no se sabe
qué es, y adivinar sería peor que decirlo.

Esto solo CLASIFICA. No decide si se libera o se cobra: eso sigue siendo del
cierre de la venta, que ya trata estos rechazos como definitivos.
"""
import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class ErrorEmida:
    clave: str
    titulo: str
    cajero: str
    soporte: str
    atiende: str
    afecta_todo: bool = False
    # Reintentar sin corregir la causa da exactamente el mismo error.
    reintentable: bool = False
    # Lo que Emida manda para reconocerlo (ver la nota de arriba).
    textos: tuple = ()
    codigos: tuple = ()


CATALOGO = (
    ErrorEmida(
        clave="producto_no_autorizado",
        titulo="Producto no autorizado para esta terminal",
        cajero=(
            "Este producto no está autorizado para vender en esta terminal. "
            "No se te cobró. Avisa a tu administrador."
        ),
        soporte=(
            "Emida respondió código 9. Su texto dice 'FAILED - PROCESSING ERROR' "
            "pero, según su catálogo de producción, significa que el producto NO "
            "está autorizado para esta terminal. Pedir a Emida que habilite el "
            "producto para el Site-Id configurado, o desactivar la ruta aquí "
            "mientras tanto."
        ),
        atiende="administrador",
        codigos=("9",),
    ),
    ErrorEmida(
        clave="codigo_producto_invalido",
        titulo="Código de producto inválido",
        cajero=(
            "Este producto no está disponible en este momento. No se te cobró. "
            "Avisa a tu administrador."
        ),
        soporte=(
            "Emida respondió código 5 (INVALID PRODUCT CODE): no reconoce el "
            "productId que se mandó. La vinculación del producto o el catálogo "
            "local están desfasados. Revisar con `vincular_producto --listar` y "
            "volver a sincronizar el catálogo."
        ),
        atiende="administrador",
        textos=(r"INVALID PRODUCT CODE",),
        codigos=("5",),
    ),
    ErrorEmida(
        clave="terminal_site_invalida",
        titulo="Site-Id de la terminal inválido",
        cajero=(
            "El servicio de recargas no está disponible por un problema de "
            "configuración. No se te cobró. Avisa a soporte: mientras no se "
            "corrija, ninguna recarga va a pasar."
        ),
        soporte=(
            "Emida rechazó el Site-Id (INVALID TERMINAL SITE ID, código 500). "
            "Revisar PROVEEDOR_SITE_ID en el .env contra el que dio Emida para "
            "este ambiente (UAT y producción tienen distinto). Afecta a TODAS "
            "las ventas."
        ),
        atiende="soporte",
        afecta_todo=True,
        textos=(r"INVALID TERMINAL SITE ID",),
    ),
    ErrorEmida(
        clave="clerk_invalido",
        titulo="Clerk-Id inválido",
        cajero=(
            "El servicio de recargas no está disponible por un problema de "
            "configuración. No se te cobró. Avisa a soporte: mientras no se "
            "corrija, ninguna recarga va a pasar."
        ),
        soporte=(
            "Emida respondió 'RegCode Not found' (código 500), que en su catálogo "
            "de producción significa Clerk-Id inválido. Revisar "
            "PROVEEDOR_CLERK_ID en el .env contra el que dio Emida para este "
            "ambiente. Afecta a TODAS las ventas."
        ),
        atiende="soporte",
        afecta_todo=True,
        textos=(r"REG ?CODE NOT FOUND",),
    ),
)

_POR_CLAVE = {e.clave: e for e in CATALOGO}
_PATRONES = {e.clave: tuple(re.compile(t) for t in e.textos) for e in CATALOGO}

# Dónde puede venir el texto y el código en lo que contesta Emida, tanto en el
# sobre (`{"success", "data", "message", "code"}`) como dentro de `data`.
_CLAVES_TEXTO = ("message", "responseMessage", "detail", "title", "error")
_CLAVES_CODIGO = ("responseCode", "code")


def por_clave(clave):
    return _POR_CLAVE.get(clave)


def normalizar(texto):
    """'RegCode Not found' → 'REGCODE NOT FOUND'. Sin acentos ni signos."""
    ascii_ = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^A-Z0-9]+", " ", ascii_.upper()).split())


def clasificar(*, textos=(), codigos=()):
    """El error del catálogo que corresponde, o None si no es uno conocido."""
    normales = [normalizar(t) for t in textos if t]
    for e in CATALOGO:
        if any(p.search(t) for p in _PATRONES[e.clave] for t in normales):
            return e
    presentes = {str(c).strip() for c in codigos if c not in (None, "")}
    for e in CATALOGO:
        if presentes.intersection(e.codigos):
            return e
    return None


def _recolectar(cuerpo):
    """Todos los textos y códigos de una respuesta, en el sobre y dentro de `data`."""
    textos, codigos, pila = [], [], [cuerpo]
    while pila:
        actual = pila.pop()
        if not isinstance(actual, dict):
            continue
        for clave, valor in actual.items():
            if clave in _CLAVES_TEXTO and isinstance(valor, str):
                textos.append(valor)
            elif clave in _CLAVES_CODIGO and isinstance(valor, (str, int)) and valor != "":
                codigos.append(str(valor))
            elif isinstance(valor, dict):
                pila.append(valor)
    return textos, codigos


def de_rechazo(rechazo):
    """Para un rechazo HTTP 4xx/5xx (RechazoProveedor)."""
    textos, codigos = _recolectar(rechazo.cuerpo)
    return clasificar(
        textos=[str(rechazo), *textos], codigos=[rechazo.codigo, *codigos],
    )


def de_respuesta(respuesta):
    """Para una respuesta 200 que no fue aprobada (responseCode distinto de 0/00)."""
    textos, codigos = _recolectar(respuesta.cuerpo)
    return clasificar(
        textos=[respuesta.mensaje, *textos],
        codigos=[respuesta.response_code, respuesta.codigo_sobre, *codigos],
    )
