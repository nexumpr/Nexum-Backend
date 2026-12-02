#!/usr/bin/env python3
"""Sondeo de disponibilidad HTTPS de la API (varias rutas y varios intentos; un solo 200 no basta).

Solo solicitudes GET sin credenciales a rutas publicas. Exige HTTPS salvo para loopback (pruebas).
Salida: una linea JSON con totales; codigo 1 si los fallos superan `--max-fallos`.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

RUTAS_POR_DEFECTO = "/api/v1/health/live,/api/v1/health/ready,/api/v1/catalogs/categories"


def base_valida(base: str) -> bool:
    partes = urllib.parse.urlsplit(base)
    if partes.scheme == "https" and partes.netloc:
        return True
    return partes.scheme == "http" and partes.hostname in {"127.0.0.1", "localhost"}


def sondear(base: str, rutas: list[str], intentos: int, intervalo: float, timeout: float) -> dict:
    total = ok = 0
    fallos: list[str] = []
    for i in range(intentos):
        for ruta in rutas:
            total += 1
            try:
                with urllib.request.urlopen(base.rstrip("/") + ruta, timeout=timeout) as r:  # noqa: S310
                    codigo = r.status
            except urllib.error.HTTPError as exc:
                codigo = exc.code
            except (urllib.error.URLError, TimeoutError, OSError):
                codigo = 0
            if codigo == 200:
                ok += 1
            else:
                fallos.append(f"{ruta}->{codigo}")
        if i + 1 < intentos:
            time.sleep(intervalo)
    return {"total": total, "ok": ok, "fallos": len(fallos), "detalle_fallos": fallos[:10]}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--rutas", default=RUTAS_POR_DEFECTO)
    parser.add_argument("--intentos", type=int, default=1)
    parser.add_argument("--intervalo", type=float, default=2.0)
    parser.add_argument("--timeout", type=float, default=10.0)
    parser.add_argument("--max-fallos", type=int, default=0)
    args = parser.parse_args(argv[1:])
    if not base_valida(args.base_url) or args.intentos < 1:
        print("SONDEO_FAIL: base-url debe ser https (o loopback) e intentos >= 1")
        return 2
    rutas = [r.strip() for r in args.rutas.split(",") if r.strip().startswith("/")]
    if not rutas:
        print("SONDEO_FAIL: rutas invalidas")
        return 2
    resultado = sondear(args.base_url, rutas, args.intentos, args.intervalo, args.timeout)
    print(json.dumps(resultado, ensure_ascii=False))
    return 1 if resultado["fallos"] > args.max_fallos else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
