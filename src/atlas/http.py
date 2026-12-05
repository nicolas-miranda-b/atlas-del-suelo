"""Cliente HTTP educado: un pedido por vez, con pausa, reintentos medidos y sin evadir nada.

Todo lo que sale a la red pasa por :class:`ClienteEducado`, que aplica:

* una pausa mínima entre pedidos al mismo host (3 s por omisión);
* reintentos ante 429 y 5xx con espera exponencial y jitter, respetando ``Retry-After``;
  si ``Retry-After`` pide esperar más que el tope, no se espera menos: se abandona;
* un ``User-Agent`` que dice qué es, sin nombres ni correos de personas;
* parada inmediata ante un desafío anti-bot o un 403 (:class:`atlas.errores.Bloqueada`).

El cliente nunca registra cuerpos de respuesta: solo cuenta pedidos.
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from types import TracebackType
from typing import Self
from urllib.parse import urlsplit

import httpx

from atlas import __version__
from atlas.errores import Bloqueada, ErrorFuente

USER_AGENT = f"atlas-del-suelo/{__version__} (lector de avisos publicos)"

#: Cabeceras que se pueden mostrar en un informe: dicen quién respondió, no qué.
CABECERAS_VISIBLES = ("server", "cf-ray", "content-type")

#: Marcas que delatan un desafío anti-bot en una respuesta HTML. Ante cualquiera, se para.
MARCAS_DESAFIO = (
    "challenge-platform",
    "cf-turnstile",
    "cf-challenge",
    "cf_chl_",
    "just a moment...",
    "g-recaptcha",
    "h-captcha",
    "hcaptcha.com",
    "px-captcha",
    "datadome",
)

Dormir = Callable[[float], None]


@dataclass(frozen=True)
class PoliticaReintentos:
    """Cuántas veces y con qué espera se reintenta un pedido que falló de forma pasajera."""

    max_intentos: int = 4
    espera_base: float = 2.0
    espera_max: float = 120.0
    estados: frozenset[int] = frozenset({429, 500, 502, 503, 504})

    def espera(self, intento: int, rng: random.Random, retry_after: float | None = None) -> float:
        """Espera antes del intento siguiente: jitter sobre un tope exponencial, nunca menos que ``Retry-After``."""
        techo = min(self.espera_max, self.espera_base * (2 ** (intento - 1)))
        con_jitter = rng.uniform(techo / 2, techo)
        return con_jitter if retry_after is None else max(con_jitter, retry_after)


class LimitadorRitmo:
    """Pausa mínima entre pedidos al mismo host."""

    def __init__(self, min_intervalo: float, *, dormir: Dormir, reloj: Callable[[], float]) -> None:
        self._min_intervalo = min_intervalo
        self._dormir = dormir
        self._reloj = reloj
        self._ultimo: dict[str, float] = {}

    def esperar(self, host: str) -> None:
        """Duerme lo que falte para cumplir la pausa del host."""
        ultimo = self._ultimo.get(host)
        if ultimo is not None:
            falta = self._min_intervalo - (self._reloj() - ultimo)
            if falta > 0:
                self._dormir(falta)
        self._ultimo[host] = self._reloj()


@dataclass
class ClienteEducado:
    """Cliente HTTP de una corrida. Se usa como contexto (``with``) para cerrar las conexiones."""

    user_agent: str = USER_AGENT
    min_intervalo: float = 3.0
    reintentos: PoliticaReintentos = field(default_factory=PoliticaReintentos)
    timeout: float = 60.0
    transport: httpx.BaseTransport | None = None
    dormir: Dormir = time.sleep
    reloj: Callable[[], float] = time.monotonic
    rng: random.Random = field(default_factory=random.Random)

    def __post_init__(self) -> None:
        self._cliente = httpx.Client(
            headers={"User-Agent": self.user_agent, "Accept": "application/json, text/plain;q=0.9, */*;q=0.5"},
            timeout=self.timeout,
            transport=self.transport,
            follow_redirects=True,
        )
        self._limitador = LimitadorRitmo(self.min_intervalo, dormir=self.dormir, reloj=self.reloj)
        #: Pedidos HTTP hechos de verdad (cada reintento cuenta).
        self.pedidos = 0

    def get(self, url: str, *, cabeceras: Mapping[str, str] | None = None) -> httpx.Response:
        """GET con pausa y reintentos.

        ``cabeceras`` se suman a las del cliente en este pedido (el ``User-Agent`` no se cambia nunca).
        Devuelve la respuesta aunque sea 404 (para el lector, un 404 puede tener sentido).
        Lanza :class:`Bloqueada` ante un desafío o un 403, y :class:`ErrorFuente` si se agotan los intentos.
        """
        host = urlsplit(url).netloc
        extra = {k: v for k, v in (cabeceras or {}).items() if k.lower() != "user-agent"}
        ultimo_error = "sin respuesta"
        for intento in range(1, self.reintentos.max_intentos + 1):
            self._limitador.esperar(host)
            self.pedidos += 1
            retry_after: float | None = None
            try:
                respuesta = self._cliente.get(url, headers=extra)
            except httpx.HTTPError as exc:
                ultimo_error = type(exc).__name__
            else:
                if es_desafio(respuesta):
                    raise Bloqueada(
                        f"{host} respondió con un desafío anti-bot; no se resuelve ni se evade",
                        estado_http=respuesta.status_code,
                        cabeceras=cabeceras_visibles(respuesta),
                    )
                if respuesta.status_code == 403:
                    raise Bloqueada(
                        f"{host} respondió 403; no se insiste",
                        estado_http=403,
                        cabeceras=cabeceras_visibles(respuesta),
                    )
                if respuesta.status_code not in self.reintentos.estados:
                    return respuesta
                ultimo_error = f"HTTP {respuesta.status_code}"
                retry_after = leer_retry_after(respuesta)
                if retry_after is not None and retry_after > self.reintentos.espera_max:
                    tope = self.reintentos.espera_max
                    raise ErrorFuente(f"{host} pide esperar {retry_after:.0f} s, más que el tope de {tope:.0f} s")
            if intento < self.reintentos.max_intentos:
                self.dormir(self.reintentos.espera(intento, self.rng, retry_after))
        raise ErrorFuente(f"{url}: {ultimo_error} tras {self.reintentos.max_intentos} intentos")

    def close(self) -> None:
        """Cierra las conexiones."""
        self._cliente.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, tipo: type[BaseException] | None, exc: BaseException | None, traza: TracebackType | None
    ) -> None:
        self.close()


def cabeceras_visibles(respuesta: httpx.Response) -> dict[str, str]:
    """Las cabeceras que se pueden mostrar en un log público."""
    return {nombre: respuesta.headers.get(nombre, "") for nombre in CABECERAS_VISIBLES}


def leer_retry_after(respuesta: httpx.Response) -> float | None:
    """``Retry-After`` en segundos, venga como número o como fecha HTTP."""
    crudo = respuesta.headers.get("Retry-After", "").strip()
    if not crudo:
        return None
    if crudo.isdigit():
        return float(crudo)
    try:
        cuando = parsedate_to_datetime(crudo)
    except (TypeError, ValueError):
        return None
    if cuando.tzinfo is None:
        cuando = cuando.replace(tzinfo=UTC)
    return max(0.0, (cuando - datetime.now(UTC)).total_seconds())


def es_desafio(respuesta: httpx.Response) -> bool:
    """Detecta un desafío anti-bot: la cabecera de Cloudflare o una marca conocida en el HTML."""
    if respuesta.headers.get("cf-mitigated", "").lower() == "challenge":
        return True
    if "html" not in respuesta.headers.get("content-type", "").lower():
        return False
    inicio = respuesta.text[:20000].lower()
    return any(marca in inicio for marca in MARCAS_DESAFIO)
