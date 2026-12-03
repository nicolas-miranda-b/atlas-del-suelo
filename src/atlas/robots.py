"""``robots.txt`` según el RFC 9309, y la regla de no pedir lo que no está permitido.

Se escribió un lector propio porque el de la biblioteca estándar (``urllib.robotparser``)
se queda con el primer grupo ``User-agent: *`` e ignora los siguientes, y no entiende los
comodines ``*`` y ``$``. El ``robots.txt`` de C21 tiene justamente dos grupos ``*``: el
primero permite todo y el segundo prohíbe las fichas en PDF (``/pdf/``, ``/*/ft/``...).
Con la biblioteca estándar esas prohibiciones no contarían.

Reglas que se aplican (RFC 9309):

* los grupos cuyo ``User-agent`` coincide con nuestro producto se combinan; si ninguno
  coincide, se combinan todos los grupos ``*``;
* gana la regla más larga que coincide; ante un empate, ``Allow``;
* ``*`` vale por cualquier secuencia y ``$`` ancla el final.

Si el ``robots.txt`` no se puede leer (error de red, 5xx, o una respuesta que no es texto),
**no se asume permiso**. Un 404 o 410 quiere decir que el sitio no declara reglas.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from atlas.errores import Bloqueada, ErrorFuente
from atlas.http import ClienteEducado


@dataclass(frozen=True)
class Regla:
    """Una línea ``Allow`` o ``Disallow``."""

    permite: bool
    patron: str

    def coincide(self, ruta: str) -> bool:
        """Indica si la regla se aplica a ``ruta`` (con su consulta)."""
        return _regex(self.patron).match(ruta) is not None


def _regex(patron: str) -> re.Pattern[str]:
    anclado = patron.endswith("$")
    cuerpo = patron[:-1] if anclado else patron
    texto = ".*".join(re.escape(parte) for parte in cuerpo.split("*"))
    return re.compile(texto + ("$" if anclado else ""))


@dataclass
class Robots:
    """Las reglas de un ``robots.txt`` ya leído."""

    grupos: list[tuple[list[str], list[Regla]]] = field(default_factory=list)

    @classmethod
    def desde_texto(cls, texto: str) -> Robots:
        """Arma los grupos a partir del texto del archivo."""
        robots = cls()
        agentes: list[str] = []
        reglas: list[Regla] = []
        en_reglas = False
        for linea in texto.splitlines():
            linea = linea.split("#", 1)[0].strip()
            if ":" not in linea:
                continue
            clave, valor = (parte.strip() for parte in linea.split(":", 1))
            clave = clave.lower()
            if clave == "user-agent":
                if en_reglas:
                    robots.grupos.append((agentes, reglas))
                    agentes, reglas, en_reglas = [], [], False
                agentes.append(valor.lower())
            elif clave in ("allow", "disallow"):
                en_reglas = True
                if valor:
                    reglas.append(Regla(permite=clave == "allow", patron=valor))
        if agentes:
            robots.grupos.append((agentes, reglas))
        return robots

    def permite(self, agente: str, url: str) -> bool:
        """Indica si ``agente`` (el producto, sin versión) puede pedir ``url``."""
        partes = urlsplit(url)
        ruta = (partes.path or "/") + (f"?{partes.query}" if partes.query else "")
        producto = agente.lower()
        propias = [reglas for agentes, reglas in self.grupos if producto in agentes]
        aplicables = propias or [reglas for agentes, reglas in self.grupos if "*" in agentes]
        coincidentes = [regla for reglas in aplicables for regla in reglas if regla.coincide(ruta)]
        if not coincidentes:
            return True
        # La más larga gana; ante un empate de largo, gana Allow (True > False).
        return max(coincidentes, key=lambda regla: (len(regla.patron), regla.permite)).permite


class VerificadorRobots:
    """Lee y recuerda el ``robots.txt`` de cada host, y exige permiso antes de cada pedido."""

    def __init__(self, cliente: ClienteEducado) -> None:
        self._cliente = cliente
        # Lo que se compara es el nombre del producto, sin versión ni comentario.
        self._agente = cliente.user_agent.split("/")[0].strip() or "*"
        self._por_host: dict[str, Robots] = {}

    def robots(self, url: str) -> Robots:
        """Las reglas del host de ``url``; las pide la primera vez."""
        partes = urlsplit(url)
        host = f"{partes.scheme}://{partes.netloc}"
        if host not in self._por_host:
            respuesta = self._cliente.get(f"{host}/robots.txt")
            if respuesta.status_code in (404, 410):
                self._por_host[host] = Robots()
            elif respuesta.status_code == 200 and "text/plain" in respuesta.headers.get("content-type", ""):
                self._por_host[host] = Robots.desde_texto(respuesta.text)
            else:
                # Sin poder leer las reglas no se asume permiso.
                raise ErrorFuente(
                    f"{host}/robots.txt no se pudo leer (HTTP {respuesta.status_code}); no se asume permiso"
                )
        return self._por_host[host]

    def permite(self, url: str) -> bool:
        """Indica si el ``robots.txt`` del host permite pedir ``url``."""
        return self.robots(url).permite(self._agente, url)

    def exigir(self, url: str) -> None:
        """Lanza :class:`Bloqueada` si el ``robots.txt`` no permite pedir ``url``."""
        if not self.permite(url):
            raise Bloqueada(f"{url}: su robots.txt no permite pedirla")
