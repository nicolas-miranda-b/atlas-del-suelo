"""Saneado por lista blanca: de cada aviso pasa solo lo que está en la lista.

Reglas:

* un campo que no está en la lista se descarta, sea cual sea su contenido;
* un campo descartado que no estaba en la lista de «conocidos» se cuenta aparte
  (``campos_descartados`` de la corrida): avisa que el portal cambió de forma;
* un campo de la lista que debía ser un valor simple y llega como objeto o lista se
  descarta y se cuenta como ``campo (forma)``: un objeto nuevo no se cuela por un nombre viejo;
* en los textos libres se quitan teléfonos y correos (``sin_contactos``).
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
_ENLACE_WHATSAPP = re.compile(r"(?:https?://)?(?:wa\.me|api\.whatsapp\.com)/\S*", re.IGNORECASE)

_SIMPLES = (str, int, float, bool)


def sin_contactos(texto: str) -> str:
    """Quita correos, teléfonos y enlaces de WhatsApp de un texto libre, y normaliza los espacios."""
    texto = _ENLACE_WHATSAPP.sub(" ", texto)
    texto = _CORREO.sub(" ", texto)
    texto = _TELEFONO.sub(" ", texto)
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
