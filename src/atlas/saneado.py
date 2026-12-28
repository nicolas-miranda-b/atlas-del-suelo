"""Saneado por lista blanca: de cada aviso pasa solo lo que está en la lista.

Reglas:

* un campo que no está en la lista se descarta, sea cual sea su contenido;
* un campo descartado que no estaba en la lista de «conocidos» se cuenta aparte
  (``campos_descartados`` de la corrida): avisa que el portal cambió de forma;
* un campo de la lista que debía ser un valor simple y llega como objeto o lista se
  descarta y se cuenta como ``campo (forma)``: un objeto nuevo no se cuela por un nombre viejo;
* en los textos libres se quitan teléfonos, correos y usuarios de redes (``sin_contactos``). Los nombres
  de personas de las descripciones se quitan aparte (:mod:`atlas.firmas`).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

type ListaBlanca = Mapping[str, ListaBlanca | None]
"""Campo → ``None`` si es un valor simple, o la lista blanca de sus subcampos si es un objeto."""

_CORREO = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Siete dígitos o más, con a lo sumo dos separadores (espacio, guion o paréntesis) entre dígito y dígito.
# No toca números con punto o coma de miles ni decimales (precios como «1.250.000»), ni fechas con barras.
_TELEFONO = re.compile(r"(?<![\w.,/])\+?\(?\d(?:[\s()\-]{0,2}\d){6,}(?!\w|[.,/]\d)")
# Un celular de Bolivia (8 dígitos que empiezan en 6 o 7, con o sin 591) escrito de corrido, aunque esté
# pegado a una palabra o a una barra («Telf.70000001», «70000001/70000002»). No toca los decimales de una
# coordenada («-17.70000001»).
_CELULAR = re.compile(r"(?<!\d)(?<!\d[.,])(?:\+?591)?[67]\d{7}(?![.,]?\d)")
# El mismo celular partido con puntos o barras («700.00.001», «7000/0001»): con 8 dígitos y esas particiones
# no es un precio (que va de a tres: «70.000.001») ni una fecha (que empieza por el día o el año).
_CELULAR_PARTIDO = re.compile(
    r"(?<![\d.,/])(?:\+?591[\s.\-]?)?[67](?:\d{2}[./\-]\d{5}|\d{2}[./\-]\d{2}[./\-]\d{3}|\d{2}[./\-]\d{3}[./\-]\d{2}"
    r"|\d{3}[./\-]\d{4}|\d[./\-]\d{2}[./\-]\d{2}[./\-]\d{2})(?![.,/]?\d)"
)
# Fijos separados por barras («3000001/3000002»).
_FIJOS_CON_BARRA = re.compile(r"(?<![\d.,/])[2-4]\d{6}(?:\s*/\s*[2-7]\d{6,7})+(?!\d)")
# Después de «telf.», «cel:»... cualquier número de 7 a 12 dígitos, separado como sea.
_TELEFONO_ANUNCIADO = re.compile(
    r"\b((?:tel[eé]fonos?|telfs?|tels?|tlf|celular(?:es)?|cels?|m[oó]vil(?:es)?|whats?app|wsp|wpp|fono)[\s.:#°º\-]*)"
    r"\+?\(?\d(?:[\s()./\-]{0,2}\d){6,11}(?!\d)",
    re.IGNORECASE,
)
_ENLACE_WHATSAPP = re.compile(r"(?:https?://)?(?:wa\.me|wa\.link|api\.whatsapp\.com)/\S*", re.IGNORECASE)
_ENLACE_DE_REDES = re.compile(
    r"(?:https?://)?(?:\w+\.)?(?:facebook|instagram|tiktok|linkedin|fb|t)\.(?:com|me)/\S*", re.IGNORECASE
)
# «@usuario»; el correo ya se quitó antes. «2 @ 100» no es un usuario.
_USUARIO = re.compile(r"(?<!\w)@[^\W\d][\w.]{2,}")

_SIMPLES = (str, int, float, bool)


def sin_contactos(texto: str) -> str:
    """Quita correos, teléfonos y usuarios o enlaces de redes de un texto libre, y normaliza los espacios."""
    for patron in (_ENLACE_WHATSAPP, _ENLACE_DE_REDES, _CORREO, _USUARIO):
        texto = patron.sub(" ", texto)
    texto = _TELEFONO_ANUNCIADO.sub(r"\1", texto)
    for patron in (_FIJOS_CON_BARRA, _CELULAR_PARTIDO, _CELULAR, _TELEFONO):
        texto = patron.sub(" ", texto)
    return " ".join(texto.split())


@dataclass
class Saneador:
    """Aplica una lista blanca y lleva la cuenta de lo inesperado."""

    lista: ListaBlanca
    #: Campos que se descartan a sabiendas (personales o de presentación), con su ruta («fotos.propiedadThumbnail»).
    conocidos: frozenset[str]
    #: Campos de texto libre donde se quitan contactos.
    textos_libres: frozenset[str]
    #: Campo inesperado → en cuántos avisos apareció.
    descartados: Counter[str] = field(default_factory=Counter)

    def sanear(self, aviso: Mapping[str, Any]) -> dict[str, Any]:
        """Copia del aviso con solo los campos de la lista blanca."""
        return self._objeto(aviso, self.lista, "")

    def _objeto(self, objeto: Mapping[str, Any], lista: ListaBlanca, prefijo: str) -> dict[str, Any]:
        limpio: dict[str, Any] = {}
        for clave, valor in objeto.items():
            ruta = f"{prefijo}{clave}"
            if clave not in lista:
                if ruta not in self.conocidos:
                    self.descartados[ruta] += 1
                continue
            sub = lista[clave]
            if valor is None:
                limpio[clave] = None
            elif sub is None and isinstance(valor, _SIMPLES):
                limpio[clave] = sin_contactos(valor) if ruta in self.textos_libres and isinstance(valor, str) else valor
            elif sub is not None and isinstance(valor, Mapping):
                limpio[clave] = self._objeto(valor, sub, f"{ruta}.")
            else:
                self.descartados[f"{ruta} (forma)"] += 1
        return limpio
