#!/usr/bin/env python3
"""Validador de evidencia de CD ASISTIDO (Q31) — esquema cerrado, fallo cerrado.

Contexto: el CD automatico con OIDC esta bloqueado por la SCP `p-ys0pa0u8`
(`iam:CreateOpenIDConnectProvider` = explicitDeny). El sustituto formal es un
registro de despliegue ASISTIDO: workflow productor, artefacto, tag anotado,
GitHub Release, autorizacion humana por SHA, plan verificado por la guardia,
apply, verificacion posterior y rollback. Este validador comprueba ese registro.

Uso:
    verificar_cd_asistido.py <evidencia.json>

Salida:
    0  CD_ASISTIDO_OK ...
    1  CD_ASISTIDO_RECHAZADO <codigo> ...   (esquema o coherencia)
    2  CD_ASISTIDO_ILEGIBLE ...             (archivo o JSON invalido)

Reglas de rechazo relevantes:
  - `commit_runtime` debe ser SHA40 y la autorizacion humana debe citar ese SHA;
  - `binario.sha256` y `sbom.sha256` deben ser 64 hex;
  - `cd_automatico=true` exige `oidc.disponible=true` (no se declara automatico
    un despliegue asistido);
  - todo release exige `rollback` con otro release y su SHA-256;
  - un `apply` APLICADO exige plan y guardia en estado aceptado;
  - `verificacion_post` exige HTTP 200, dos instancias y dos targets;
  - cualquier campo desconocido o tipo incorrecto se rechaza.

No consulta AWS, no ejecuta Terraform y no escribe archivos.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import quote

RAIZ = Path(__file__).resolve().parents[1]

PATRON_RELEASE = re.compile(r"^v\d+\.\d+\.\d+\+[0-9a-f]{12,40}$")
PATRON_SHA40 = re.compile(r"^[0-9a-f]{40}$")
PATRON_SHA256 = re.compile(r"^[0-9a-f]{64}$")
PATRON_WORKFLOW = re.compile(r"^\.github/workflows/[A-Za-z0-9._-]+\.yml$")
PATRON_FRASE = re.compile(r"^APRUEBO_[A-Z0-9_]+$")
PREFIJO_RELEASE = "https://github.com/nexumpr/Nexum-Backend/releases/tag/"

CAMPOS_RAIZ = {
    "release_id",
    "commit_runtime",
    "ci_run_id",
    "workflow_productor",
    "binario",
    "sbom",
    "tag_anotado",
    "github_release",
    "autorizacion_humana",
    "plan",
    "guardia",
    "apply",
    "verificacion_post",
    "rollback",
    "cd_automatico",
    "oidc",
}

CAMPOS_RELEASE = {
    "release_id",
    "commit_runtime",
    "ci_run_id",
    "workflow_productor",
    "binario",
    "sbom",
    "tag_anotado",
    "github_release",
    "rollback",
}

SUBESQUEMAS = {
    "binario": {"nombre", "bytes", "sha256"},
    "sbom": {"sha256"},
    "autorizacion_humana": {"frase", "sha40"},
    "plan": {"archivo", "sha256", "recursos", "resumen"},
    "guardia": {"resultado", "codigo"},
    "apply": {"resultado", "cambios"},
    "verificacion_post": {"http", "instancias", "targets"},
    "rollback": {"release_previo", "sha256"},
    "oidc": {"disponible", "motivo"},
}

RESULTADO_GUARDIA_ESPERADO = "PLAN_ACEPTADO"
RESULTADO_APPLY_ESPERADO = "APLICADO"


def _es_entero(valor: object) -> bool:
    return isinstance(valor, int) and not isinstance(valor, bool)


def _validar_subobjeto(datos: dict, nombre: str, errores: list[str]) -> dict | None:
    valor = datos.get(nombre)
    if valor is None:
        errores.append(f"FALTA_{nombre.upper()}")
        return None
    if not isinstance(valor, dict):
        errores.append(f"TIPO_INVALIDO {nombre}: se esperaba objeto")
        return None
    desconocidos = sorted(set(valor) - SUBESQUEMAS[nombre])
    if desconocidos:
        errores.append(f"CAMPO_DESCONOCIDO {nombre}: {','.join(desconocidos)}")
    faltantes = sorted(SUBESQUEMAS[nombre] - set(valor))
    for campo in faltantes:
        errores.append(f"FALTA_{nombre.upper()}_{campo.upper()}")
    return valor if not faltantes else None


def _validar_sha256(valor: object, etiqueta: str, errores: list[str]) -> None:
    if not isinstance(valor, str) or not PATRON_SHA256.match(valor):
        errores.append(f"{etiqueta}_SHA256_INVALIDO: se esperan 64 hex en minuscula")


def verificar_campos_de_release(datos: dict) -> list[str]:
    """Valida solo el bloque de release (sin plan/apply/verificacion).

    Es la parte que puede contrastarse con `git` y `gh` (tag, commit, CI run,
    assets y rollback). La validacion completa exige ademas plan, guardia,
    apply y verificacion posterior.
    """
    errores: list[str] = []
    if not isinstance(datos, dict):
        return ["RAIZ_NO_OBJETO"]

    release_id = datos.get("release_id")
    if not isinstance(release_id, str) or not PATRON_RELEASE.match(release_id):
        errores.append("RELEASE_ID_INVALIDO: se espera vX.Y.Z+<sha12..40>")

    commit = datos.get("commit_runtime")
    if not isinstance(commit, str) or not PATRON_SHA40.match(commit):
        errores.append("COMMIT_INVALIDO: se espera SHA40 en minuscula")

    ci_run = datos.get("ci_run_id")
    if not (_es_entero(ci_run) and ci_run > 0) and not (isinstance(ci_run, str) and ci_run.isdigit()):
        errores.append("CI_RUN_INVALIDO: se espera entero positivo")

    workflow = datos.get("workflow_productor")
    if not isinstance(workflow, str) or not PATRON_WORKFLOW.match(workflow):
        errores.append("WORKFLOW_INVALIDO: se espera .github/workflows/<archivo>.yml")
    elif not (RAIZ / workflow).is_file():
        errores.append(f"WORKFLOW_INEXISTENTE: {workflow}")

    binario = _validar_subobjeto(datos, "binario", errores)
    if binario is not None:
        nombre = binario.get("nombre")
        if not isinstance(nombre, str) or not nombre or "/" in nombre or "\\" in nombre:
            errores.append("BINARIO_NOMBRE_INVALIDO")
        if not (_es_entero(binario.get("bytes")) and binario.get("bytes") > 0):
            errores.append("BINARIO_BYTES_INVALIDO")
        _validar_sha256(binario.get("sha256"), "BINARIO", errores)

    sbom = _validar_subobjeto(datos, "sbom", errores)
    if sbom is not None:
        _validar_sha256(sbom.get("sha256"), "SBOM", errores)

    tag = datos.get("tag_anotado")
    if not isinstance(tag, str) or not PATRON_RELEASE.match(tag):
        errores.append("TAG_INVALIDO")
    elif isinstance(release_id, str) and tag != release_id:
        errores.append("TAG_DISTINTO_DEL_RELEASE: el tag anotado debe ser el release")

    url = datos.get("github_release")
    if not isinstance(url, str) or not url.startswith(PREFIJO_RELEASE):
        errores.append("GITHUB_RELEASE_URL_INVALIDA")
    elif isinstance(release_id, str) and not (
        url.endswith(release_id) or url.endswith(quote(release_id, safe=""))
    ):
        errores.append("GITHUB_RELEASE_NO_CORRESPONDE: la URL no apunta al release")

    rollback = _validar_subobjeto(datos, "rollback", errores)
    if rollback is not None:
        previo = rollback.get("release_previo")
        if not isinstance(previo, str) or not PATRON_RELEASE.match(previo):
            errores.append("ROLLBACK_RELEASE_INVALIDO")
        elif isinstance(release_id, str) and previo == release_id:
            errores.append("ROLLBACK_IGUAL_AL_RELEASE: el rollback debe ser otro release")
        _validar_sha256(rollback.get("sha256"), "ROLLBACK", errores)

    return errores


def validar(datos: object) -> list[str]:
    """Validacion completa del registro de CD asistido."""
    if not isinstance(datos, dict):
        return ["RAIZ_NO_OBJETO"]

    errores: list[str] = []
    desconocidos = sorted(set(datos) - CAMPOS_RAIZ)
    if desconocidos:
        errores.append(f"CAMPO_DESCONOCIDO raiz: {','.join(desconocidos)}")
    for campo in sorted(CAMPOS_RAIZ - set(datos)):
        errores.append(f"FALTA_{campo.upper()}")

    errores.extend(verificar_campos_de_release(datos))

    # Autorizacion humana: frase propia y el SHA exacto del runtime.
    autorizacion = _validar_subobjeto(datos, "autorizacion_humana", errores)
    if autorizacion is not None:
        frase = autorizacion.get("frase")
        if not isinstance(frase, str) or not PATRON_FRASE.match(frase):
            errores.append("AUTORIZACION_FRASE_INVALIDA: se espera APRUEBO_<MAYUS>")
        sha40 = autorizacion.get("sha40")
        if not isinstance(sha40, str) or not PATRON_SHA40.match(sha40):
            errores.append("AUTORIZACION_SHA40_INVALIDO")
        elif isinstance(datos.get("commit_runtime"), str) and sha40 != datos.get("commit_runtime"):
            errores.append("AUTORIZACION_SHA_DISTINTO: no autoriza este commit")

    # Plan verificado.
    plan = _validar_subobjeto(datos, "plan", errores)
    plan_ok = False
    if plan is not None:
        archivo = plan.get("archivo")
        if not isinstance(archivo, str) or not archivo.endswith(".tfplan"):
            errores.append("PLAN_ARCHIVO_INVALIDO: se espera un .tfplan")
        _validar_sha256(plan.get("sha256"), "PLAN", errores)
        if not (_es_entero(plan.get("recursos")) and plan.get("recursos") >= 0):
            errores.append("PLAN_RECURSOS_INVALIDO")
        if not isinstance(plan.get("resumen"), str) or not plan.get("resumen").strip():
            errores.append("PLAN_RESUMEN_INVALIDO")
        plan_ok = not any(e.startswith(("PLAN_", "FALTA_PLAN")) for e in errores)

    # Guardia de planificacion.
    guardia = _validar_subobjeto(datos, "guardia", errores)
    guardia_ok = False
    if guardia is not None:
        if guardia.get("resultado") != RESULTADO_GUARDIA_ESPERADO:
            errores.append(f"GUARDIA_NO_ACEPTADA: resultado={guardia.get('resultado')!r}")
        if not (_es_entero(guardia.get("codigo")) and guardia.get("codigo") == 0):
            errores.append("GUARDIA_CODIGO_DISTINTO_DE_CERO")
        guardia_ok = guardia.get("resultado") == RESULTADO_GUARDIA_ESPERADO and guardia.get("codigo") == 0

    # Apply: un apply declarado exige plan y guardia validos.
    apply_ = _validar_subobjeto(datos, "apply", errores)
    if apply_ is not None:
        if apply_.get("resultado") != RESULTADO_APPLY_ESPERADO:
            errores.append(f"APPLY_NO_APLICADO: resultado={apply_.get('resultado')!r}")
        if not (_es_entero(apply_.get("cambios")) and apply_.get("cambios") >= 0):
            errores.append("APPLY_CAMBIOS_INVALIDO")
        if apply_.get("resultado") == RESULTADO_APPLY_ESPERADO and not (plan_ok and guardia_ok):
            errores.append("APPLY_SIN_PLAN_VERIFICADO")

    # Verificacion posterior: dos nodos y dos targets sanos por HTTP.
    verificacion = _validar_subobjeto(datos, "verificacion_post", errores)
    if verificacion is not None:
        if not (_es_entero(verificacion.get("http")) and verificacion.get("http") == 200):
            errores.append("VERIFICACION_HTTP_INVALIDA: se espera 200")
        if not (_es_entero(verificacion.get("instancias")) and verificacion.get("instancias") >= 2):
            errores.append("VERIFICACION_INSTANCIAS_INSUFICIENTES: se exigen 2")
        if not (_es_entero(verificacion.get("targets")) and verificacion.get("targets") >= 2):
            errores.append("VERIFICACION_TARGETS_INSUFICIENTES: se exigen 2")

    # Modo de ejecucion: asistido no puede declararse automatico sin OIDC.
    automatico = datos.get("cd_automatico")
    if not isinstance(automatico, bool):
        errores.append("CD_AUTOMATICO_TIPO_INVALIDO")
    oidc = _validar_subobjeto(datos, "oidc", errores)
    oidc_disponible = False
    if oidc is not None:
        disponible = oidc.get("disponible")
        if not isinstance(disponible, bool):
            errores.append("OIDC_DISPONIBLE_TIPO_INVALIDO")
        else:
            oidc_disponible = disponible
        motivo = oidc.get("motivo")
        if not isinstance(motivo, str):
            errores.append("OIDC_MOTIVO_TIPO_INVALIDO")
        elif disponible is False and not motivo.strip():
            errores.append("OIDC_SIN_MOTIVO: sin OIDC hay que declarar la causa")
    if automatico is True and not oidc_disponible:
        errores.append("CD_AUTOMATICO_SIN_OIDC: no se declara automatico sin proveedor OIDC")

    return errores


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validador de evidencia de CD asistido (H09)")
    parser.add_argument("evidencia", type=Path)
    args = parser.parse_args(argv)

    if not args.evidencia.is_file():
        print(f"CD_ASISTIDO_ILEGIBLE no existe {args.evidencia}")
        return 2
    try:
        datos = json.loads(args.evidencia.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"CD_ASISTIDO_ILEGIBLE {type(exc).__name__}")
        return 2

    errores = validar(datos)
    if errores:
        for error in errores:
            print(f"CD_ASISTIDO_RECHAZADO {error}")
        return 1

    print(
        "CD_ASISTIDO_OK "
        f"release={datos['release_id']} commit={datos['commit_runtime'][:12]} "
        f"apply={datos['apply']['resultado']} cambios={datos['apply']['cambios']} "
        f"rollback={datos['rollback']['release_previo']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
