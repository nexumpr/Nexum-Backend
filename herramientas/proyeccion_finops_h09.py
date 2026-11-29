#!/usr/bin/env python3
"""Proyección FinOps local de Nexum-Backend para H09.

No consulta AWS, Cost Explorer ni facturación. Toma un baseline declarado y
verificado por el responsable, una tasa de consumo y un horizonte, y calcula:

- días calendario hasta el horizonte;
- consumo y crédito restante proyectados;
- fecha de agotamiento de la reserva y del crédito;
- alerta si la proyección incumple la reserva objetivo o el presupuesto
  incremental máximo.

Los precios de partidas auxiliares (SNS/KMS, logs, WAF, restore, refresh) NO se
inventan: se listan como pendientes hasta que otro frente entregue un importe
verificado con fuente. Las partidas verificadas se pueden incluir con
``--partidas``.

Códigos: 0 proyección OK, 1 alerta/bloqueo, 2 uso o dato inválido.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Mapping, Sequence

SEIS_DECIMALES = Decimal("0.000001")

BASELINE_DEFECTO = Decimal("117.008736")
BASELINE_UTC_DEFECTO = datetime(2026, 11, 29, 5, 3, tzinfo=timezone.utc)
BURN_DEFECTO = Decimal("3.03")
RESERVA_DEFECTO = Decimal("25")
INCREMENTAL_DEFECTO = Decimal("10")
HORIZONTE_DEFECTO = date(2026, 12, 18)

# Partidas que dependen de otros frentes. Nunca se suman sin un monto verificado.
PARTIDAS_PENDIENTES = (
    {
        "nombre": "SNS + CMK de alertas (RFC-007)",
        "frente": "observabilidad",
        "estado": "PENDIENTE_CONSULTA",
        "monto_usd": None,
        "incluido_en_proyeccion": False,
    },
    {
        "nombre": "CloudWatch Logs y metricas adicionales",
        "frente": "observabilidad",
        "estado": "PENDIENTE_CONSULTA",
        "monto_usd": None,
        "incluido_en_proyeccion": False,
    },
    {
        "nombre": "WAF de CloudFront",
        "frente": "red-tls",
        "estado": "PENDIENTE_CONSULTA",
        "monto_usd": None,
        "incluido_en_proyeccion": False,
    },
    {
        "nombre": "Restauracion PITR del drill",
        "frente": "datos-recuperacion",
        "estado": "PENDIENTE_CONSULTA",
        "monto_usd": None,
        "incluido_en_proyeccion": False,
    },
    {
        "nombre": "Capacidad transitoria del instance refresh",
        "frente": "cd-release",
        "estado": "PENDIENTE_CONSULTA",
        "monto_usd": None,
        "incluido_en_proyeccion": False,
    },
)


class ErrorProyeccion(Exception):
    """Dato ausente, inválido o no verificable (código 2)."""


def cuantizar(valor: Decimal) -> Decimal:
    return valor.quantize(SEIS_DECIMALES, rounding=ROUND_HALF_UP)


def _decimal(nombre: str, valor: Any, *, positivo: bool = False) -> Decimal:
    if valor is None or isinstance(valor, bool):
        raise ErrorProyeccion(f"'{nombre}' debe ser un decimal, no {valor!r}.")
    texto = str(valor).strip().lower()
    if texto in ("nan", "inf", "+inf", "-inf", "infinity", "-infinity"):
        raise ErrorProyeccion(f"'{nombre}' no admite NaN ni infinitos.")
    try:
        numero = Decimal(texto)
    except (InvalidOperation, ValueError) as exc:
        raise ErrorProyeccion(f"'{nombre}' no es un decimal: {exc}") from exc
    if not numero.is_finite():
        raise ErrorProyeccion(f"'{nombre}' no admite NaN ni infinitos.")
    if numero < 0:
        raise ErrorProyeccion(f"'{nombre}' no puede ser negativo.")
    if positivo and numero == 0:
        raise ErrorProyeccion(f"'{nombre}' debe ser mayor que cero.")
    return numero


def _fecha_hora(nombre: str, valor: str) -> datetime:
    try:
        fecha = datetime.strptime(valor, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise ErrorProyeccion(f"'{nombre}' debe ser UTC YYYY-MM-DDTHH:MM:SSZ: {exc}") from exc
    return fecha


def _fecha(nombre: str, valor: str) -> date:
    try:
        return datetime.strptime(valor, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ErrorProyeccion(f"'{nombre}' debe ser YYYY-MM-DD: {exc}") from exc


def _redondear_segundo(momento: datetime) -> datetime:
    if momento.microsecond >= 500_000:
        momento = momento + timedelta(seconds=1)
    return momento.replace(microsecond=0)


def _formato_utc(momento: datetime) -> str:
    return momento.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _partidas_verificadas(partidas: Sequence[Mapping[str, Any]] | None) -> tuple[Decimal, list[dict[str, Any]]]:
    total = Decimal("0")
    normalizadas: list[dict[str, Any]] = []
    for indice, partida in enumerate(partidas or []):
        if not isinstance(partida, Mapping):
            raise ErrorProyeccion(f"Partida {indice} no es un objeto.")
        nombre = str(partida.get("nombre", "")).strip()
        if not nombre:
            raise ErrorProyeccion(f"Partida {indice} sin nombre.")
        if partida.get("verificado") is not True:
            raise ErrorProyeccion(f"Partida '{nombre}' sin verificación; no se suma.")
        if partida.get("monto_usd") in (None, ""):
            raise ErrorProyeccion(f"Partida '{nombre}' sin monto; no se suma.")
        monto = _decimal(f"partida {nombre}", partida["monto_usd"])
        fuente = str(partida.get("fuente", "")).strip()
        if not fuente:
            raise ErrorProyeccion(f"Partida '{nombre}' sin fuente.")
        total += monto
        normalizadas.append(
            {
                "nombre": nombre,
                "monto_usd": str(cuantizar(monto)),
                "fuente": fuente,
                "incluido_en_proyeccion": True,
            }
        )
    return total, normalizadas


def evaluar(
    *,
    baseline_usd: Decimal | str = BASELINE_DEFECTO,
    baseline_utc: str = "2026-11-29T05:03:00Z",
    burn_usd_dia: Decimal | str = BURN_DEFECTO,
    reserva_usd: Decimal | str = RESERVA_DEFECTO,
    incremental_max_usd: Decimal | str = INCREMENTAL_DEFECTO,
    horizonte: str = "2026-12-18",
    partidas: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Calcula la proyección. No consulta AWS ni modifica nada."""
    baseline = _decimal("baseline_usd", baseline_usd)
    burn = _decimal("burn_usd_dia", burn_usd_dia, positivo=True)
    reserva = _decimal("reserva_usd", reserva_usd)
    incremental = _decimal("incremental_max_usd", incremental_max_usd)
    inicio = _fecha_hora("baseline_utc", baseline_utc)
    fin = _fecha("horizonte", horizonte)

    if fin < inicio.date():
        raise ErrorProyeccion("El horizonte no puede ser anterior al baseline.")

    dias = (fin - inicio.date()).days
    consumo = burn * Decimal(dias)
    restante = baseline - consumo
    restante_con_incremental = restante - incremental
    partidas_total, partidas_normalizadas = _partidas_verificadas(partidas)
    restante_neto = restante - partidas_total
    restante_neto_con_incremental = restante_con_incremental - partidas_total

    dias_reserva = (baseline - reserva) / burn if baseline > reserva else Decimal("0")
    dias_cero = baseline / burn
    fecha_reserva = _redondear_segundo(inicio + timedelta(days=float(dias_reserva)))
    fecha_cero = _redondear_segundo(inicio + timedelta(days=float(dias_cero)))

    nivel = "OK"
    motivos: list[str] = []
    if baseline <= 0:
        nivel = "SIN_CREDITOS"
        motivos.append("El baseline es cero: no hay crédito proyectable.")
    elif baseline <= reserva:
        nivel = "SIN_COLCHON"
        motivos.append("El baseline no supera la reserva objetivo.")
    elif restante_neto < reserva:
        nivel = "INCUMPLE_RESERVA"
        motivos.append(
            f"El restante proyectado ({cuantizar(restante_neto)}) es menor que la reserva ({cuantizar(reserva)})."
        )
    elif restante_neto_con_incremental < reserva:
        nivel = "INCUMPLE_RESERVA_CON_INCREMENTAL"
        motivos.append(
            "El restante proyectado con el incremental máximo "
            f"({cuantizar(restante_neto_con_incremental)}) es menor que la reserva ({cuantizar(reserva)})."
        )
    else:
        motivos.append("La reserva se mantiene en el horizonte con el burn declarado.")

    return {
        "nivel": nivel,
        "motivos": motivos,
        "baseline_usd": str(cuantizar(baseline)),
        "baseline_utc": _formato_utc(inicio),
        "burn_usd_dia": str(cuantizar(burn)),
        "reserva_usd": str(cuantizar(reserva)),
        "incremental_max_usd": str(cuantizar(incremental)),
        "horizonte": fin.isoformat(),
        "dias_calendario_hasta_horizonte": dias,
        "consumo_proyectado_usd": str(cuantizar(consumo)),
        "restante_proyectado_usd": str(cuantizar(restante)),
        "restante_con_incremental_usd": str(cuantizar(restante_con_incremental)),
        "partidas_verificadas_usd": str(cuantizar(partidas_total)),
        "restante_neto_usd": str(cuantizar(restante_neto)),
        "restante_neto_con_incremental_usd": str(cuantizar(restante_neto_con_incremental)),
        "colchon_sobre_reserva_usd": str(cuantizar(restante_neto - reserva)),
        "colchon_con_incremental_usd": str(cuantizar(restante_neto_con_incremental - reserva)),
        "dias_hasta_reserva": str(cuantizar(dias_reserva)),
        "dias_hasta_cero": str(cuantizar(dias_cero)),
        "fecha_agotamiento_reserva": _formato_utc(fecha_reserva),
        "fecha_agotamiento_credito": _formato_utc(fecha_cero),
        "partidas_pendientes": [dict(partida) for partida in PARTIDAS_PENDIENTES],
        "partidas_incluidas": partidas_normalizadas,
        "proyeccion_incompleta_por_partidas": True,
        "bloquea_gasto_incremental": nivel != "OK" or restante_neto_con_incremental < reserva,
        "autoriza_ejecucion_real": False,
        "aws_consultado": False,
        "es_proyeccion_lineal": True,
        "advertencia": (
            "Baseline y burn son datos declarados; no se releyeron de AWS. "
            "Las partidas pendientes no se contabilizan y el coste real sigue NOT_VERIFIED."
        ),
    }


def construir_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="proyeccion_finops_h09.py",
        description="Proyección FinOps local H09. No consulta AWS.",
    )
    parser.add_argument("--baseline-usd", default=str(BASELINE_DEFECTO))
    parser.add_argument("--baseline-utc", default="2026-11-29T05:03:00Z")
    parser.add_argument("--burn-usd-dia", default=str(BURN_DEFECTO))
    parser.add_argument("--reserva-usd", default=str(RESERVA_DEFECTO))
    parser.add_argument("--incremental-max-usd", default=str(INCREMENTAL_DEFECTO))
    parser.add_argument("--horizonte", default=HORIZONTE_DEFECTO.isoformat())
    parser.add_argument(
        "--partidas",
        default=None,
        help="JSON con partidas verificadas: nombre, monto_usd, fuente, verificado=true",
    )
    parser.add_argument("--salida", default=None)
    return parser


def ejecutar(argv: Sequence[str] | None = None) -> tuple[int, dict[str, Any]]:
    args = construir_parser().parse_args(list(argv) if argv is not None else None)
    partidas = None
    if args.partidas:
        try:
            partidas = json.loads(Path(args.partidas).read_text(encoding="utf-8"))
        except OSError as exc:
            raise ErrorProyeccion(f"No se puede leer --partidas: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise ErrorProyeccion(f"--partidas no es JSON válido: {exc}") from exc
        if not isinstance(partidas, list):
            raise ErrorProyeccion("--partidas debe ser una lista JSON.")
    resultado = evaluar(
        baseline_usd=args.baseline_usd,
        baseline_utc=args.baseline_utc,
        burn_usd_dia=args.burn_usd_dia,
        reserva_usd=args.reserva_usd,
        incremental_max_usd=args.incremental_max_usd,
        horizonte=args.horizonte,
        partidas=partidas,
    )
    if args.salida:
        Path(args.salida).write_text(
            json.dumps(resultado, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    return (0 if resultado["nivel"] == "OK" else 1), resultado


def main(argv: Sequence[str] | None = None) -> int:
    try:
        codigo, resultado = ejecutar(argv)
    except ErrorProyeccion as exc:
        print(f"PROYECCION_INVALIDA: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(resultado, ensure_ascii=False, indent=2, sort_keys=True))
    return codigo


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
