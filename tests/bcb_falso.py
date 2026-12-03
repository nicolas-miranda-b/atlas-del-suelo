"""Una página sintética de la consulta «Tipo de cambio por períodos» del BCB.

Imita la forma observada el 2026-12-03: un formulario, una tabla de COMPRA y VENTA por día hábil
(con celdas de íconos vacías) hasta el 26-jun-2026 y otra con el «Tipo de Cambio Oficial» único
desde el 27-jun-2026. **Los montos son inventados**: no son la serie real.
"""

from __future__ import annotations

from datetime import date

MESES = ("Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre",
         "Noviembre", "Diciembre")  # fmt: skip

ROBOTS_BCB = """\
User-agent: *
Crawl-delay: 10
Disallow: /admin/
Disallow: /search/
"""


def _fecha(dia: date) -> str:
    return f"{dia.day} de {MESES[dia.month - 1]} {dia.year}"


def _monto(valor: float) -> str:
    return f"{valor:.2f}".replace(".", ",")


def pagina(compra_venta: list[tuple[date, float, float]], oficial: list[tuple[date, float]]) -> str:
    """HTML con las dos tablas (una puede quedar vacía y entonces no se escribe)."""
    partes = [
        "<html><head><meta charset='utf-8'><title>BCB :: INDI :: Tipo de cambio por per&iacute;odos</title></head>",
        "<body><form name='formone' method='get' action='periodos.php'>",
        "<table><tr><td>Fecha inicial</td><td>D&iacute;a <select name='sdd'><option value='1'>1</option></select></td>"
        "<td>Mes</td></tr></table></form>",
    ]
    if compra_venta:
        partes.append(
            "<table class='tablaborde'><tr class='listas-fila0'><td><strong>Nro</strong></td>"
            "<td><strong>Fecha</strong></td><td colspan='2'><strong>COMPRA</strong></td>"
            "<td colspan='2'><strong>VENTA</strong></td></tr>"
        )
        for n, (dia, compra, venta) in enumerate(compra_venta, start=1):
            partes.append(
                f"<tr class='listas-fila1'><td><div align='right'>{n}</div></td>"
                f"<td><div align='center'>{_fecha(dia)}</div></td>"
                f"<td><div align='right'><strong>Bs</strong>{_monto(compra)}&nbsp;&nbsp;&nbsp;</div></td>"
                "<td><div align='center'><img src='ico-igual.gif' /></div></td>"
                f"<td><div align='right'><strong>Bs</strong>{_monto(venta)}&nbsp;&nbsp;&nbsp;</div></td>"
                "<td><div align='center'><img src='ico-igual.gif' /></div></td></tr>"
            )
        partes.append("</table>")
    if oficial:
        partes.append(
            "<table class='tablaborde'><tr class='listas-fila0'><td><strong>Nro</strong></td>"
            "<td><strong>Fecha</strong></td>"
            "<td><strong>Tipo de Cambio Oficial del d&oacute;lar Estadounidense</strong></td></tr>"
        )
        for n, (dia, valor) in enumerate(oficial, start=1):
            partes.append(
                f"<tr class='listas-fila2'><td><div align='right'>{n}</div></td>"
                f"<td><div align='center'>{_fecha(dia)}</div></td>"
                f"<td><div align='right'><strong>Bs</strong>{_monto(valor)} por 1 US$&nbsp;&nbsp;&nbsp;</div></td></tr>"
            )
        partes.append("</table>")
    partes.append("</body></html>")
    return "\n".join(partes)


#: Una página de ejemplo que cruza el cambio de régimen (montos inventados).
CRUZA_REGIMEN = pagina(
    [(date(2026, 6, 25), 6.81, 6.91), (date(2026, 6, 26), 6.81, 6.91)],
    [(date(2026, 6, 27), 9.5), (date(2026, 6, 28), 9.5), (date(2026, 6, 29), 9.62)],
)
