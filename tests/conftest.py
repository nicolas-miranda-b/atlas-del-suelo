"""Configuración común de las pruebas.

Ninguna prueba sale a la red: un guardián bloquea toda conexión que no sea local. Los pedidos
van a un C21 sintético (``tests/c21_falso.py``) a través de ``httpx.MockTransport``.
"""

from __future__ import annotations

import socket
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from atlas.http import ClienteEducado, PoliticaReintentos

_LOCAL = {"127.0.0.1", "::1", "localhost"}


@pytest.fixture(autouse=True)
def sin_red(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bloquea toda conexión saliente: las pruebas no hacen pedidos reales."""
    original = socket.socket.connect

    def guardia(self: socket.socket, direccion: Any) -> Any:
        if isinstance(direccion, tuple) and direccion[0] not in _LOCAL:
            raise RuntimeError(f"Una prueba intentó salir a la red: {direccion}")
        return original(self, direccion)

    monkeypatch.setattr(socket.socket, "connect", guardia)


@pytest.fixture(autouse=True)
def sin_actions(monkeypatch: pytest.MonkeyPatch) -> None:
    """Las pruebas no escriben en el resumen ni en las salidas de un job de Actions."""
    for variable in ("GITHUB_STEP_SUMMARY", "GITHUB_OUTPUT", "GITHUB_SHA"):
        monkeypatch.delenv(variable, raising=False)


@pytest.fixture(autouse=True)
def sin_clave_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ninguna prueba usa un modelo real: sin clave, el lector por omisión es el simulado."""
    for variable in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(variable, raising=False)


class Reloj:
    """Reloj falso: dormir avanza el tiempo sin esperar."""

    def __init__(self) -> None:
        self.ahora = 1000.0
        self.siestas: list[float] = []

    def __call__(self) -> float:
        return self.ahora

    def dormir(self, segundos: float) -> None:
        self.siestas.append(segundos)
        self.ahora += segundos


HacerCliente = Callable[..., ClienteEducado]


@pytest.fixture
def reloj() -> Reloj:
    return Reloj()


@pytest.fixture
def hacer_cliente(reloj: Reloj) -> HacerCliente:
    """Arma un cliente que habla con un manejador falso y no duerme de verdad."""

    def hacer(manejador: Callable[[httpx.Request], httpx.Response], **opciones: Any) -> ClienteEducado:
        opciones.setdefault("reintentos", PoliticaReintentos(max_intentos=3, espera_base=1.0, espera_max=60.0))
        return ClienteEducado(transport=httpx.MockTransport(manejador), dormir=reloj.dormir, reloj=reloj, **opciones)

    return hacer
