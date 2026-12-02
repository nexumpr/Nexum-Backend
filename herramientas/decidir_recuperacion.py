#!/usr/bin/env python3
"""Decide, sin ejecutar AWS, que acciones de recuperacion estan permitidas tras un fallo del CD (Q31-E3).

Entradas (todas datos ya leidos, nunca credenciales ni inputs del operador):

- el valor del bloqueo (`bloqueo_promocion.py estado --salida`): fase, `lt_previa`, `release_previo`,
  `max_size_previo`, `refresh_id` propio;
- `describe-instance-refreshes` y `describe-auto-scaling-groups` frescos.

Garantias:

1. Solo hay recuperacion si ESTA ejecucion llego a mutar el ASG (fase registrada ANTES de mutar). Antes de
   eso no hay acciones sobre el ASG y no se inicia ningun refresh.
2. Un refresh se cancela unicamente si su `InstanceRefreshId` es EXACTAMENTE el registrado en el bloqueo. Un
   refresh activo con otro id, o un refresh activo sin id registrado, es AJENO: nunca se cancela; se exige al
   propietario. No se confia en la ultima entrada de la lista.
3. La version a restaurar es la `lt_previa` del bloqueo (estado previo real leido de AWS antes de mutar), nunca
   un input del workflow. `lt_previa` igual a `lt_objetivo` o ausente es inconsistencia.
4. Un release previo cuya version SemVer esta en `DESTINOS_PROHIBIDOS` (v0.23.0, colision de hash conocida)
   jamas es destino de recuperacion automatica; el CD ni siquiera empieza a mutar si ese seria el destino.
5. Una promocion ya VERIFICADA no se revierte por un fallo administrativo posterior.
6. `max-size` 3 se mantiene durante la recuperacion; la restauracion a `max_size_previo` queda CONDICIONADA a
   evidencia (LT previa, 2 targets sanos, 2 AZ) y la ejecuta el workflow solo tras verificarla.

Una decision `RECUPERAR` es un permiso, no una garantia: la ejecucion real nunca se ha ejercitado.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import os
import re
import sys
from pathlib import Path

DESTINOS_PROHIBIDOS = ("0.23.0",)
REFRESH_ACTIVOS = frozenset({"Pending", "InProgress", "Cancelling", "Baking", "RollbackInProgress"})
PATRON_RELEASE = re.compile(r"^v(\d+\.\d+\.\d+)\+[0-9a-f]{12}$")
PATRON_URI_RELEASE = re.compile(r"releases/(v\d+\.\d+\.\d+\+[0-9a-f]{12})/nexum-backend-linux-arm64")
PATRON_LT = re.compile(r"^[0-9]{1,6}$")

FASES_CON_MUTACION = frozenset(
    {"ASG_MAX3", "ASG_LT_APLICADA", "REFRESH_INICIADO", "REFRESH_COMPLETADO", "VERIFICADO",
     "RECUPERACION_EN_CURSO", "RECUPERADA", "RECUPERACION_FALLIDA"}
)
FASES_LIBERABLES = frozenset({"ADQUIRIDA", "PREFLIGHT_OK", "S3_NO_PUBLICADO", "S3_COMPLETA"})


def extraer_release_lt(datos_lt: dict) -> str | None:
    """Release (`vX.Y.Z+sha12`) que referencia el UserData de una version de Launch Template."""
    versiones = (datos_lt or {}).get("LaunchTemplateVersions") or []
    if not versiones:
        return None
    user_data = ((versiones[0].get("LaunchTemplateData") or {}).get("UserData"))
    if not user_data:
        return None
    try:
        texto = base64.b64decode(user_data).decode("utf-8", errors="replace")
    except (binascii.Error, ValueError):
        return None
    encontrados = set(PATRON_URI_RELEASE.findall(texto))
    return encontrados.pop() if len(encontrados) == 1 else None


def destinos_prohibidos() -> tuple[str, ...]:
    """Lista configurable (`NEXUM_DESTINOS_PROHIBIDOS`, versiones SemVer separadas por coma); por defecto 0.23.0."""
    crudo = os.environ.get("NEXUM_DESTINOS_PROHIBIDOS")
    if crudo is None:
        return DESTINOS_PROHIBIDOS
    return tuple(x.strip().lstrip("v") for x in crudo.split(",") if x.strip())


def destino_prohibido(release_id: str) -> bool:
    m = PATRON_RELEASE.fullmatch(release_id or "")
    return bool(m and m.group(1) in destinos_prohibidos())


def _semver(release_id: str) -> tuple[int, int, int] | None:
    m = PATRON_RELEASE.fullmatch(release_id or "")
    return tuple(int(x) for x in m.group(1).split(".")) if m else None  # type: ignore[return-value]


def compatibilidad_release_previo(release_previo: str, release_objetivo: str) -> list[str]:
    """Comprobaciones MECANICAS sobre el release previo deducido del estado real (UserData de la LT previa).

    No prueba compatibilidad de esquema ni de API: eso es politica (contrato Android, RFC, migraciones). Solo
    rechaza lo que no puede ser una recuperacion hacia atras valida.
    """
    problemas: list[str] = []
    if destino_prohibido(release_previo):
        problemas.append("DESTINO_DE_RECUPERACION_PROHIBIDO")
    previo, objetivo = _semver(release_previo), _semver(release_objetivo)
    if previo is None:
        problemas.append("RELEASE_PREVIO_DESCONOCIDO")
    elif objetivo is not None:
        if release_previo == release_objetivo:
            problemas.append("RELEASE_PREVIO_IGUAL_AL_OBJETIVO")
        elif previo > objetivo:
            problemas.append("RELEASE_PREVIO_POSTERIOR_AL_OBJETIVO")
    return problemas


def _salida(decision: str, acciones: list[str] | None = None, motivos: list[str] | None = None, **extra) -> dict:
    datos = {
        "decision": decision,
        "acciones": acciones or [],
        "motivos": motivos or [],
        "refresh_propio_a_cancelar": None,
        "restaurar_lt": None,
        "max_size_recuperacion": 3,
        "max_size_final": None,
        "liberable_sin_reconciliacion": False,
        "condicionadas": {},
        "convergido": False,
    }
    datos.update(extra)
    return datos


def decidir(bloqueo: dict, refreshes: dict, asg: dict, *, refresh_id_complementario: str = "") -> dict:
    estado = (bloqueo or {}).get("estado")
    fase = (bloqueo or {}).get("fase")
    if estado == "RECONCILIACION_PENDIENTE":
        return _salida("NO_APLICA", motivos=["RECONCILIACION_PENDIENTE: no hay recuperacion automatica; ver el procedimiento"])
    if estado != "ACTIVA" or not fase:
        return _salida("REQUIERE_PROPIETARIO", motivos=["BLOQUEO_INVALIDO_O_SIN_FASE"])
    if fase not in FASES_CON_MUTACION:
        motivos = ["SIN_MUTACION_AWS"]
        if fase in ("S3_PARCIAL", "S3_PUBLICANDO"):
            motivos.append("S3_PARCIAL_SIN_ROLLBACK_DE_ASG: el propietario reanuda la publicacion con publicar_s3_reanudable.py")
        return _salida("SIN_MUTACION", motivos=motivos, liberable_sin_reconciliacion=fase in FASES_LIBERABLES)

    if fase == "VERIFICADO":
        # La promocion ya se verifico (2 sanos, HTTP, sondeo sostenido). Un fallo posterior es administrativo
        # (escritura del bloqueo, evidencia): revertir un despliegue sano seria peor; decide el propietario.
        return _salida(
            "PROMOCION_VERIFICADA",
            motivos=["VERIFICADO: no se revierte; completar la reconciliacion IaC con el propietario"],
        )

    # --- A partir de aqui ESTA ejecucion pudo mutar el ASG ---
    problemas: list[str] = []
    lt_previa = str(bloqueo.get("lt_previa") or "")
    lt_objetivo = str(bloqueo.get("lt_objetivo") or "")
    release_previo = str(bloqueo.get("release_previo") or "")
    max_previo = bloqueo.get("max_size_previo")
    if not PATRON_LT.fullmatch(lt_previa):
        problemas.append("LT_PREVIA_AUSENTE_O_INVALIDA")
    elif lt_previa == lt_objetivo:
        problemas.append("LT_PREVIA_IGUAL_A_OBJETIVO")
    if not PATRON_RELEASE.fullmatch(release_previo):
        problemas.append("RELEASE_PREVIO_DESCONOCIDO")
    elif destino_prohibido(release_previo):
        problemas.append("DESTINO_DE_RECUPERACION_PROHIBIDO")
    if not isinstance(max_previo, int) or max_previo < 1:
        problemas.append("MAX_SIZE_PREVIO_AUSENTE")
    grupos = (asg or {}).get("AutoScalingGroups") or []
    if not grupos:
        problemas.append("ASG_AUSENTE")
    if not isinstance((refreshes or {}).get("InstanceRefreshes"), list):
        problemas.append("REFRESHES_NO_VERIFICABLES")
    if problemas:
        return _salida("REQUIERE_PROPIETARIO", motivos=problemas)

    grupo = grupos[0]
    lt_actual = str((grupo.get("LaunchTemplate") or {}).get("Version", ""))
    max_actual = grupo.get("MaxSize")
    versiones_instancias = {
        str((i.get("LaunchTemplate") or {}).get("Version", "")) for i in grupo.get("Instances") or []
    }
    id_propio = str(bloqueo.get("refresh_id") or "")
    if not id_propio and fase == "ASG_LT_APLICADA" and refresh_id_complementario:
        id_propio = refresh_id_complementario  # solo si el runner sigue vivo y el id no llego a registrarse
    id_recuperacion = str(bloqueo.get("refresh_recuperacion_id") or "")

    activos = [r for r in refreshes["InstanceRefreshes"] if isinstance(r, dict) and r.get("Status") in REFRESH_ACTIVOS]
    ajenos = [r for r in activos if r.get("InstanceRefreshId") not in {id_propio, id_recuperacion} - {""}]
    if ajenos:
        return _salida(
            "REQUIERE_PROPIETARIO",
            motivos=["REFRESH_ACTIVO_AJENO_O_NO_ATRIBUIBLE: no se cancela un refresh que no es el registrado"],
            restaurar_lt=None,
        )
    propio_prom = [r for r in activos if id_propio and r.get("InstanceRefreshId") == id_propio]
    propio_rec = [r for r in activos if id_recuperacion and r.get("InstanceRefreshId") == id_recuperacion]

    acciones: list[str] = []
    cancelar = None
    if propio_prom:
        estado_prom = propio_prom[0].get("Status")
        if estado_prom == "RollbackInProgress":
            acciones.append("ESPERAR_ROLLBACK_PROPIO")
        elif estado_prom == "Cancelling":
            acciones.append("ESPERAR_CANCELACION_PROPIA")
        else:
            acciones += ["CANCELAR_REFRESH_PROPIO", "ESPERAR_CANCELACION_PROPIA"]
            cancelar = id_propio
    if max_actual != 3:
        acciones.append("ESTABLECER_MAX_SIZE_3")
    necesita_lt = lt_actual != lt_previa
    if necesita_lt:
        acciones.append("RESTAURAR_LT_PREVIA")
    if propio_rec:
        acciones.append("ESPERAR_REFRESH_RECUPERACION_PROPIO")
    elif necesita_lt or versiones_instancias != {lt_previa}:
        acciones.append("INICIAR_REFRESH_RECUPERACION")
        acciones.append("ESPERAR_REFRESH_RECUPERACION_PROPIO")
    acciones.append("VERIFICAR_2_SANOS_Y_LT_PREVIA")
    convergido = not necesita_lt and versiones_instancias == {lt_previa} and not activos
    condicionadas = {
        "RESTAURAR_MAX_SIZE": {
            "valor": max_previo,
            "condicion": "solo tras verificar LT previa, 2 targets sanos y 2 AZ distintas",
        }
    }
    return _salida(
        "RECUPERAR", acciones, ["MUTACION_REGISTRADA_EN_EL_BLOQUEO"],
        refresh_propio_a_cancelar=cancelar, refresh_propio_activo=propio_prom[0].get("InstanceRefreshId") if propio_prom else None, restaurar_lt=lt_previa, max_size_final=max_previo,
        condicionadas=condicionadas, convergido=convergido,
        fase_a_registrar=fase if fase in ("RECUPERACION_EN_CURSO", "RECUPERADA") else "RECUPERACION_EN_CURSO",
    )


def _leer_json(ruta: Path):
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description="Decision de recuperacion del CD (Q31-E3)")
    sub = p.add_subparsers(dest="comando", required=True)
    d = sub.add_parser("decidir")
    d.add_argument("--bloqueo", type=Path, required=True)
    d.add_argument("--refreshes", type=Path, required=True)
    d.add_argument("--asg", type=Path, required=True)
    d.add_argument("--refresh-id-complementario", default="")
    d.add_argument("--salida", type=Path, required=True)
    x = sub.add_parser("extraer-release", help="release que referencia una version de LT; rechaza destinos prohibidos")
    x.add_argument("lt_json", type=Path)
    x.add_argument("--release-objetivo", default="")
    x.add_argument("--salida", type=Path)
    try:
        args = p.parse_args(argv)
    except SystemExit as exc:
        return 3 if exc.code not in (0, None) else 0

    if args.comando == "extraer-release":
        datos = _leer_json(args.lt_json)
        release = extraer_release_lt(datos) if datos is not None else None
        if not release:
            print("RELEASE_PREVIO_DESCONOCIDO")
            return 1
        problemas = compatibilidad_release_previo(release, args.release_objetivo)
        if problemas:
            print(f"{' '.join(problemas)} {release}")
            return 1
        if args.salida:
            args.salida.write_text(release, encoding="utf-8")
        print(release)
        return 0

    bloqueo, refreshes, asg = (_leer_json(r) for r in (args.bloqueo, args.refreshes, args.asg))
    if bloqueo is None or refreshes is None or asg is None:
        decision = _salida("REQUIERE_PROPIETARIO", motivos=["ENTRADAS_ILEGIBLES"])
    else:
        decision = decidir(bloqueo, refreshes, asg, refresh_id_complementario=args.refresh_id_complementario)
    args.salida.write_text(json.dumps(decision, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(decision, ensure_ascii=False))
    return 1 if decision["decision"] == "REQUIERE_PROPIETARIO" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
