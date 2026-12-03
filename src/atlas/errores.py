"""Errores que cortan una corrida.

Cada uno se traduce en un estado de la corrida (``captura.EstadoCorrida``):
``Bloqueada`` → ``bloqueada``; los demás → ``error``.
"""

from __future__ import annotations


class ErrorFuente(Exception):
    """La fuente no respondió como se esperaba (red, HTTP o reintentos agotados)."""


class Bloqueada(ErrorFuente):
    """La fuente dijo que no: desafío anti-bot, 403 o ``robots.txt`` que prohíbe.

    No se reintenta ni se evade: la corrida se detiene y queda ``bloqueada``.
    """

    def __init__(self, motivo: str, *, estado_http: int | None = None, cabeceras: dict[str, str] | None = None) -> None:
        super().__init__(motivo)
        self.motivo = motivo
        self.estado_http = estado_http
        self.cabeceras = cabeceras or {}


class FormaCambiada(ErrorFuente):
    """La respuesta ya no tiene la forma conocida: hay que revisar el lector antes de seguir."""
