"""Si ``atlas.json`` se puede publicar hoy, y desde cuándo no se captura ni se publica bien.

La publicación mira lo mismo que pone el job en rojo, pero **antes** de exportar: un control que no pasó (código 4),
un control que se rompió (cualquier otro código, o ninguno) o una captura que no quedó completa dejan en su lugar el
último ``atlas.json`` válido. Lo capturado ya se guardó antes de llegar acá.

``web/estado.json`` lleva dos fechas por separado, porque fallan por motivos distintos: la última captura completa de
cada portal y la última publicación. Una captura al día con una publicación vieja es una alerta sin resolver.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from atlas.disponibles import Estado

#: Días sin una publicación válida a partir de los cuales se avisa aparte, aunque cada corrida diga por qué no salió.
ATRASO = 2

#: Lo que dice cada código de ``atlas capturar`` y ``atlas controlar`` (el 124 es de ``timeout``).
CAPTURA = {
    "2": "el portal bloqueó la corrida",
    "3": "la corrida quedó parcial",
    "124": "la corrida pasó su tope de tiempo",
}


@dataclass(frozen=True)
class Decision:
    """``publicar`` y por qué no. Sin motivos y sin publicar es que hoy ya se publicó y no hay nada nuevo."""

    publicar: bool
    motivos: tuple[str, ...] = ()


def decidir(
    controles: str,
    capturas: Mapping[str, tuple[bool, str]],
    publicada: date | None,
    hoy: date,
    fuentes: Mapping[str, Estado],
) -> Decision:
    """``controles`` es el código de salida del paso; ``capturas``, por portal, si corrió ahora y con qué código.

    ``fuentes`` es lo que hay de cada fuente obligatoria. Se mira otra vez acá, aunque ``atlas controlar`` ya lo haga:
    un código 0 dice que el programa terminó, no que dejó datos.
    """
    motivos = []
    if controles == "4":
        motivos.append("un control de la captura no pasó")
    elif controles != "0":
        motivos.append(f"los controles no terminaron (código {controles or 'ninguno'})")
    for portal, (corrio, codigo) in capturas.items():
        if corrio and codigo != "0":
            motivos.append(f"{portal}: {CAPTURA.get(codigo, f'la captura falló (código {codigo or "ninguno"})')}")
    if not fuentes:
        motivos.append("el catálogo no tiene ninguna fuente obligatoria")
    for portal, estado in fuentes.items():
        if portal not in capturas:
            motivos.append(f"{portal}: es obligatoria y el flujo no informó su captura")
        elif capturas[portal] == (True, "0") and estado.captura != hoy:
            motivos.append(f"{portal}: la captura terminó bien y no quedó una corrida completa de hoy")
        motivos.extend(f"{portal}: {problema}" for problema in estado.problemas)
    if motivos:
        return Decision(False, tuple(motivos))
    nada_nuevo = not any(corrio for corrio, _ in capturas.values())
    return Decision(not (nada_nuevo and publicada == hoy))


def leer_estado(ruta: Path) -> dict[str, Any]:
    """El estado anterior. Si falta o no se entiende se empieza de nuevo: nunca frena una corrida."""
    try:
        estado = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return estado if isinstance(estado, dict) else {}


def fecha_de(estado: Mapping[str, Any], clave: str) -> date | None:
    try:
        return date.fromisoformat(estado[clave])
    except (KeyError, TypeError, ValueError):
        return None


def anotar(
    ruta: Path,
    hoy: date,
    completos: Mapping[str, set[date]],
    decision: Decision | None,
    publicada: bool = False,
    fuentes: Mapping[str, Estado] | None = None,
) -> dict[str, Any]:
    """Escribe las dos fechas, cómo está cada fuente y, si hoy no se publicó por una alerta, el motivo."""
    estado = leer_estado(ruta)
    estado["captura"] = {p: (max(d).isoformat() if d else None) for p, d in sorted(completos.items())}
    estado["fuentes"] = {p: e.a_json() for p, e in (fuentes or {}).items()}
    estado.setdefault("publicacion", None)
    if publicada:
        estado["publicacion"], estado["bloqueo"] = hoy.isoformat(), None
    elif decision is not None and decision.motivos:
        estado["bloqueo"] = {"fecha": hoy.isoformat(), "motivos": list(decision.motivos)}
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(estado, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    return estado


def portales_que_faltan(archivo: Path, esperadas: Iterable[str]) -> list[str]:
    """Lo que impide que ``archivo`` reemplace al publicado: que no se lea o que no traiga unidades de un portal."""
    try:
        unidades = Counter(u.get("f") for u in json.loads(archivo.read_text(encoding="utf-8"))["unidades"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        return [f"no se puede leer ({type(error).__name__})"]
    return [f"no trae ninguna unidad de {p}" for p in esperadas if not unidades[p]]


def atrasada(estado: Mapping[str, Any], hoy: date) -> int | None:
    """Días desde la última publicación válida, si pasaron más de ``ATRASO``. Si nunca hubo una, no se cuenta."""
    ultima = fecha_de(estado, "publicacion")
    dias = (hoy - ultima).days if ultima else 0
    return dias if dias > ATRASO else None


def resumen_markdown(decision: Decision, estado: Mapping[str, Any], hoy: date) -> str:
    if decision.publicar:
        dice = "se exporta y se publica"
    elif decision.motivos:
        dice = "**no se publica**; queda el último atlas.json válido. " + "; ".join(decision.motivos)
    else:
        dice = "hoy ya se publicó y no hay nada nuevo"
    capturas = ", ".join(f"{p} {d or 'ninguna'}" for p, d in estado.get("captura", {}).items()) or "ninguna"
    lineas = [
        "### Publicación",
        "",
        f"- {dice}",
        f"- última captura completa: {capturas}",
        f"- última publicación válida: {estado.get('publicacion') or 'ninguna'}",
    ]
    if dias := atrasada(estado, hoy):
        lineas.append(f"- **atraso**: {dias} días sin publicar")
    return "\n".join(lineas)
