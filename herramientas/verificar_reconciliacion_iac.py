#!/usr/bin/env python3
"""Verifica la reconciliacion IaC pendiente tras una promocion y habilita `liberar` (Q31-E3).

Tras un despliegue exitoso (o una recuperacion) el bloqueo queda en RECONCILIACION_PENDIENTE con
`{variable: asg_launch_template_version, valor: N}`. El propietario fija ese pin en el tfvars de custodia,
ejecuta el plan con el wrapper autorizado y, si el resultado es `No changes`, ejecuta esta herramienta.

La herramienta NO lee tfvars, planes ni state: solo un RESUMEN SANITIZADO del plan, que puede ser:

- JSON: {"sin_cambios": true, "add": 0, "change": 0, "destroy": 0, "generado_utc": "2026-12-02T10:00:00Z"}
- texto: la salida de resumen de `terraform plan` (`No changes...` o `Plan: A to add, B to change, C to destroy.`),
  junto con `--generado-utc`.

Exige: cero cambios, resumen posterior al inicio de la reconciliacion (no vale un `No changes` anterior al
despliegue), el pin declarado igual al valor pendiente y la confirmacion `--confirmo-propietario nexumpr`.
Un `No changes` con el ASG realmente en la version N solo es posible si el pin coincide con N; el resumen es
la prueba de que no hay deriva. La herramienta no prueba que el resumen provenga de un plan real: eso lo
garantiza el procedimiento (wrapper) y la responsabilidad del propietario.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bloqueo_promocion as bq  # noqa: E402

PATRON_PLAN = re.compile(r"Plan:\s*(\d+)\s+to add,\s*(\d+)\s+to change,\s*(\d+)\s+to destroy", re.IGNORECASE)


def _parsear_utc(texto: str) -> datetime | None:
    try:
        return datetime.strptime(texto, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def interpretar_resumen(contenido: str, generado_utc: str | None) -> tuple[dict | None, list[str]]:
    """Devuelve ({sin_cambios, generado_utc}, problemas). Cualquier ambiguedad es un problema."""
    problemas: list[str] = []
    contenido = contenido.strip()
    datos: dict | None = None
    try:
        parsed = json.loads(contenido)
        datos = parsed if isinstance(parsed, dict) else None
    except ValueError:
        datos = None
    if datos is not None:
        cambios = [datos.get(k) for k in ("add", "change", "destroy")]
        if datos.get("sin_cambios") is not True or any(c != 0 for c in cambios):
            problemas.append("RESUMEN_CON_CAMBIOS_O_SIN_CONFIRMAR")
        marca = datos.get("generado_utc") or generado_utc
        pin = datos.get("lt_pin")
    else:
        marca = generado_utc
        pin = None
        if re.search(r"\bError\b", contenido):
            problemas.append("RESUMEN_CON_ERROR")
        plan = PATRON_PLAN.search(contenido)
        if plan:
            if any(int(x) != 0 for x in plan.groups()):
                problemas.append("RESUMEN_CON_CAMBIOS")
        elif "no changes" not in contenido.lower():
            problemas.append("RESUMEN_NO_RECONOCIDO")
    if _parsear_utc(marca or "") is None:
        problemas.append("GENERADO_UTC_AUSENTE_O_INVALIDO")
    return {"generado_utc": marca, "lt_pin": pin}, problemas


def verificar(
    backend: bq.Backend, run_id: str, contenido: str, *, generado_utc: str | None, pin_declarado: str,
    confirmo_propietario: str, verificada_por: str = bq.PROPIETARIO_REPOSITORIO,
) -> dict:
    if confirmo_propietario != bq.PROPIETARIO_REPOSITORIO:
        return {"ok": False, "codigo": "CONFIRMACION_PROPIETARIO_INVALIDA"}
    info, problemas = interpretar_resumen(contenido, generado_utc)
    if problemas:
        return {"ok": False, "codigo": "RESUMEN_RECHAZADO", "problemas": problemas}
    try:
        _, actual = bq._cargar(backend)
    except bq.ErrorAcceso as exc:
        return {"ok": False, "codigo": "ERROR_ACCESO", "detalle": str(exc)}
    if actual is None:
        return {"ok": False, "codigo": "SIN_BLOQUEO_LEGIBLE"}
    if actual.get("run_id") != run_id:
        return {"ok": False, "codigo": "NO_ES_TITULAR"}
    rec = actual.get("reconciliacion") or {}
    if actual.get("estado") != bq.ESTADO_RECONCILIACION or not rec:
        return {"ok": False, "codigo": "NO_HAY_RECONCILIACION_PENDIENTE"}
    if rec.get("variable") != bq.VARIABLE_IAC:
        return {"ok": False, "codigo": "VARIABLE_INESPERADA"}
    if str(pin_declarado) != str(rec.get("valor")):
        return {"ok": False, "codigo": "PIN_DISTINTO_DEL_PENDIENTE", "esperado": rec.get("valor")}
    if info["lt_pin"] is not None and str(info["lt_pin"]) != str(rec.get("valor")):
        return {"ok": False, "codigo": "PIN_DEL_RESUMEN_DISTINTO", "esperado": rec.get("valor")}
    desde = _parsear_utc(rec.get("pendiente_desde_utc", ""))
    generado = _parsear_utc(info["generado_utc"])
    if desde is None or generado is None or generado < desde:
        return {"ok": False, "codigo": "RESUMEN_ANTERIOR_A_LA_RECONCILIACION"}
    huella = hashlib.sha256(contenido.strip().encode("utf-8")).hexdigest()
    return bq.registrar_reconciliacion(backend, run_id, verificada_por=verificada_por, evidencia_sha256=huella)


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description="Reconciliacion IaC exigible (Q31-E3)")
    p.add_argument("--resumen", type=Path, required=True)
    p.add_argument("--generado-utc")
    p.add_argument("--pin-fijado", required=True, help="valor de asg_launch_template_version fijado en la custodia")
    p.add_argument("--confirmo-propietario", required=True)
    p.add_argument("--run-id", default=os.environ.get("NEXUM_BLOQUEO_RUN_ID", ""))
    p.add_argument("--backend", choices=("aws", "archivo"), default="aws")
    p.add_argument("--archivo", type=Path)
    p.add_argument("--parametro", default=bq.PARAMETRO_POR_DEFECTO)
    p.add_argument("--region", default=os.environ.get("AWS_REGION", bq.REGION_POR_DEFECTO))
    p.add_argument("--perfil", default=os.environ.get("NEXUM_BLOQUEO_PERFIL") or None)
    try:
        args = p.parse_args(argv)
    except SystemExit as exc:
        return 3 if exc.code not in (0, None) else 0
    if not args.resumen.is_file() or not args.run_id:
        print(json.dumps({"ok": False, "codigo": "ENTRADA_INCOMPLETA"}))
        return 1
    backend = bq.BackendArchivo(args.archivo) if args.backend == "archivo" else bq.BackendAws(args.parametro, args.region, args.perfil)
    resultado = verificar(
        backend, args.run_id, args.resumen.read_text(encoding="utf-8"), generado_utc=args.generado_utc,
        pin_declarado=args.pin_fijado, confirmo_propietario=args.confirmo_propietario,
    )
    print(json.dumps(resultado, ensure_ascii=False, sort_keys=True))
    return 0 if resultado.get("ok") else (2 if resultado.get("codigo") == "ERROR_ACCESO" else 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
