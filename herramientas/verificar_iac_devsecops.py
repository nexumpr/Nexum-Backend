#!/usr/bin/env python3
"""Escaneo estático DevSecOps de IaC (I-100, INF-100-05).

Complementa a Trivy (escáner principal) con comprobaciones explícitas exigidas por
el SDD. No ejecuta Terraform ni consulta AWS.

Reglas:
- SG_PUBLICO: ingreso público (0.0.0.0/0 o ::/0) en un bloque **ingress** de
  `aws_security_group`, en `aws_security_group_rule` con `type = "ingress"` o en
  `aws_vpc_security_group_ingress_rule`. Nunca se confunde con egress.
- S3_SIN_CIFRADO: cada bucket debe tener un recurso de cifrado que lo referencie
  **dentro de su propio bloque** y con `sse_algorithm` válido.
- S3_CIFRADO_NO_VERIFICABLE: cifrado con expresión dinámica no asociable.
- IAM_WILDCARD: comodín `*` en Action/Resource escalar o en listas. Única excepción de `Resource`:
  el statement EXACTO de `modules/iam/oidc_prueba.tf` (ver `EXCEPCION_RESOURCE_COMODIN`); cualquier
  otra variación, archivo o statement adicional sigue fallando; si no se puede verificar, falla cerrado.
- FORCE_DESTROY, ACL_PUBLICA.
- TFSTATE_RASTREADO / GIT_CHECK_FAILED: si Git no puede verificar, falla cerrado.

Límite declarado: análisis textual con emparejamiento de bloques por llaves. No
resuelve variables, módulos externos ni expresiones dinámicas; cuando no puede
asociar una configuración reporta `*_NO_VERIFICABLE` en lugar de asumir seguridad.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

EXTENSIONES = (".tf", ".tftpl", ".json")
PATRON_RECURSO = re.compile(r'resource\s+"([^"]+)"\s+"([^"]+)"\s*\{')
PATRON_DATA = re.compile(r'data\s+"([^"]+)"\s+"([^"]+)"\s*\{')
PATRON_REF_DOC = re.compile(r"data\.aws_iam_policy_document\.([A-Za-z0-9_-]+)(?:\[[^\]]*\])?\.json")
PATRON_BUCKET_REF = re.compile(r'bucket\s*=\s*aws_s3_bucket\.([A-Za-z0-9_-]+)')
PATRON_SSE = re.compile(r'sse_algorithm\s*=\s*"([^"]+)"')
PATRON_CIDR = re.compile(
    r"(cidr_blocks|ipv6_cidr_blocks|cidr_ipv4|cidr_ipv6)\s*=\s*(\[[^\]]*\]|\"[^\"]*\")",
    re.S,
)
PATRON_IAM_LISTA = re.compile(r"[\"']?(Action|Resource|actions|resources)[\"']?\s*[:=]\s*(\[[^\]]*\])", re.S)
PATRON_IAM_ESCALAR = re.compile(r"[\"']?(Action|Resource|actions|resources)[\"']?\s*[:=]\s*[\"']\*[\"']")
PATRON_FORCE = re.compile(r"force_destroy\s*=\s*true")

# Excepcion ESTRICTA y unica a IAM_WILDCARD de `Resource`. `autoscaling:DescribeAutoScalingGroups` no admite
# autorizacion a nivel de recurso (tabla de acciones, recursos y claves de condicion de Amazon EC2 Auto Scaling:
# la accion no tiene tipo de recurso, por lo que solo puede concederse con Resource "*"). Se admite UNICAMENTE el
# statement de lectura del rol de prueba OIDC: archivo exacto, Effect Allow, una sola accion, Resource "*" y
# la condicion aws:RequestedRegion = us-east-2, sin claves adicionales ni duplicadas, dentro del recurso
# `aws_iam_role_policy.oidc_prueba_ro` (policy = jsonencode con UN unico statement), y una sola vez por archivo.
EXCEPCION_RESOURCE_COMODIN = {
    "archivo": "modules/iam/oidc_prueba.tf",
    "recurso_tipo": "aws_iam_role_policy",
    "recurso_nombre": "oidc_prueba_ro",
    "claves_recurso": {"count", "name", "role", "policy"},
    "accion": "autoscaling:DescribeAutoScalingGroups",
    "condicion": '{StringEquals={"aws:RequestedRegion"="us-east-2"}}',
    "claves_permitidas": {"Sid", "Effect", "Action", "Resource", "Condition"},
    "maximo": 1,
}


def _bloque_envolvente(texto: str, posicion: int) -> tuple[int, int] | None:
    """Rango (inicio_de_llave, fin_de_llave) del bloque `{ ... }` mas interno que contiene `posicion`."""
    nivel = 0
    inicio = None
    for i in range(posicion, -1, -1):
        c = texto[i]
        if c == "}":
            nivel += 1
        elif c == "{":
            if nivel == 0:
                inicio = i
                break
            nivel -= 1
    if inicio is None:
        return None
    nivel = 0
    for j in range(inicio, len(texto)):
        if texto[j] == "{":
            nivel += 1
        elif texto[j] == "}":
            nivel -= 1
            if nivel == 0:
                return inicio, j
    return None


def _valores_de_primer_nivel(cuerpo: str) -> dict[str, str] | None:
    """Claves de primer nivel y su texto. None si hay claves DUPLICADAS o la estructura es ambigua."""
    valores: dict[str, str] = {}
    clave = None
    profundidad = 0
    for linea in cuerpo.splitlines():
        if profundidad == 0:
            m = re.match(r"\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)", linea)
            if m:
                clave = m.group(1)
                if clave in valores:
                    return None
                valores[clave] = m.group(2)
            elif clave and linea.strip():
                valores[clave] += linea
        elif clave:
            valores[clave] += linea
        profundidad += sum(linea.count(c) for c in "{[(") - sum(linea.count(c) for c in "}])")
        if profundidad < 0:
            return None
    return valores if profundidad == 0 else None


def _compacto(texto: str) -> str:
    return re.sub(r"\s+", "", texto)


def _statement_exento(texto: str, posicion: int) -> bool:
    """True solo si el comodin pertenece al statement EXACTO, dentro del recurso EXACTO autorizado.

    Exige, simultaneamente: recurso `aws_iam_role_policy.oidc_prueba_ro` con claves solo {count, name, role,
    policy}; `policy = jsonencode({ Version, Statement = [ <un unico statement> ] })`; el statement con
    Effect Allow, una sola accion, Resource `*` y la condicion regional, sin claves extra ni DUPLICADAS.
    Cualquier ambiguedad o estructura distinta falla cerrado.
    """
    exc = EXCEPCION_RESOURCE_COMODIN
    # 1) el recurso Terraform exacto debe contener el comodin
    recurso_ok = False
    for tipo, nombre, cuerpo_recurso, pos_recurso in _recursos(texto):
        if tipo != exc["recurso_tipo"] or nombre != exc["recurso_nombre"]:
            continue
        inicio_cuerpo = texto.find(cuerpo_recurso, pos_recurso)
        if inicio_cuerpo == -1 or not (inicio_cuerpo <= posicion < inicio_cuerpo + len(cuerpo_recurso)):
            continue
        valores_recurso = _valores_de_primer_nivel(cuerpo_recurso)
        if (
            valores_recurso is not None
            and "policy" in valores_recurso
            and set(valores_recurso) <= exc["claves_recurso"]
        ):
            recurso_ok = True
        break
    if not recurso_ok:
        return False
    # 2) statement -> objeto jsonencode del recurso
    rango = _bloque_envolvente(texto, posicion)
    if rango is None:
        return False
    cuerpo = texto[rango[0] + 1:rango[1]]
    if "${" in cuerpo or "%{" in cuerpo:
        return False
    padre = _bloque_envolvente(texto, rango[0] - 1)
    if padre is None:
        return False
    cuerpo_padre = texto[padre[0] + 1:padre[1]]
    if "${" in cuerpo_padre or not re.search(r"policy\s*=\s*jsonencode\(\s*$", texto[:padre[0]]):
        return False
    valores_padre = _valores_de_primer_nivel(cuerpo_padre)
    if valores_padre is None or set(valores_padre) != {"Version", "Statement"}:
        return False
    if _compacto(valores_padre["Statement"]) != "[{" + _compacto(cuerpo) + "}]":  # exactamente UN statement
        return False
    # 3) contenido exacto del statement
    valores = _valores_de_primer_nivel(cuerpo)
    if valores is None or not {"Effect", "Action", "Resource", "Condition"} <= set(valores):
        return False
    if not set(valores) <= exc["claves_permitidas"]:
        return False
    limpio = {k: _compacto(v) for k, v in valores.items()}
    accion = exc["accion"]
    return (
        limpio["Effect"] == '"Allow"'
        and limpio["Action"] in (f'["{accion}"]', f'"{accion}"')
        and limpio["Resource"] in ('["*"]', '"*"')
        and limpio["Condition"] == exc["condicion"]
    )


PATRON_ACL = re.compile(r"acl\s*=\s*\"(public-read|public-read-write|authenticated-read)\"")


def _archivos(raiz: Path) -> list[Path]:
    return sorted(p for p in raiz.rglob("*") if p.is_file() and p.suffix in EXTENSIONES)


def _sin_comentarios(texto: str) -> str:
    texto = re.sub(r"/\*.*?\*/", "", texto, flags=re.S)
    texto = re.sub(r"(?m)^\s*#.*$", "", texto)
    texto = re.sub(r"(?m)^\s*//.*$", "", texto)
    return texto


def _rangos_data(texto: str) -> list[tuple[str, str, int, int]]:
    """Rangos (tipo, nombre, inicio, fin) de bloques `data "..." "..." {}`."""
    rangos: list[tuple[str, str, int, int]] = []
    for coincidencia in PATRON_DATA.finditer(texto):
        inicio = coincidencia.end() - 1
        profundidad = 0
        fin = inicio
        en_cadena = False
        escape = False
        for posicion in range(inicio, len(texto)):
            caracter = texto[posicion]
            if en_cadena:
                if escape:
                    escape = False
                elif caracter == "\\":
                    escape = True
                elif caracter == '"':
                    en_cadena = False
            else:
                if caracter == '"':
                    en_cadena = True
                elif caracter == "{":
                    profundidad += 1
                elif caracter == "}":
                    profundidad -= 1
                    if profundidad == 0:
                        fin = posicion
                        break
        rangos.append((coincidencia.group(1), coincidencia.group(2), inicio, fin))
    return rangos


def _docs_de_kms(texto: str) -> set[str]:
    """Nombres de policy documents usados como `policy` de una `aws_kms_key`.

    Una key policy de KMS exige `Resource: "*"` porque la clave es el recurso
    implicito; marcarlo como wildcard seria un falso positivo. Solo se exime el
    `resources` de esos documentos, nunca sus `actions`.
    """
    nombres: set[str] = set()
    for tipo, _nombre, cuerpo, _posicion in _recursos(texto):
        if tipo == "aws_kms_key":
            nombres |= set(PATRON_REF_DOC.findall(cuerpo))
    return nombres


def _en_documento_de_kms(posicion: int, rangos: list[tuple[str, str, int, int]], nombres: set[str]) -> bool:
    return any(
        tipo == "aws_iam_policy_document" and nombre in nombres and inicio <= posicion <= fin
        for tipo, nombre, inicio, fin in rangos
    )


def _recursos(texto: str) -> list[tuple[str, str, str, int]]:
    """Devuelve (tipo, nombre, cuerpo, posición) con emparejamiento de llaves."""
    recursos: list[tuple[str, str, str, int]] = []
    for coincidencia in PATRON_RECURSO.finditer(texto):
        inicio = coincidencia.end() - 1
        profundidad = 0
        fin = inicio
        en_cadena = False
        escape = False
        for posicion in range(inicio, len(texto)):
            caracter = texto[posicion]
            if en_cadena:
                if escape:
                    escape = False
                elif caracter == "\\":
                    escape = True
                elif caracter == '"':
                    en_cadena = False
                continue
            if caracter == '"':
                en_cadena = True
            elif caracter == "{":
                profundidad += 1
            elif caracter == "}":
                profundidad -= 1
                if profundidad == 0:
                    fin = posicion
                    break
        recursos.append((coincidencia.group(1), coincidencia.group(2), texto[inicio + 1:fin], coincidencia.start()))
    return recursos


def _cidr_publico(cuerpo: str) -> bool:
    for coincidencia in PATRON_CIDR.finditer(cuerpo):
        valor = coincidencia.group(2)
        if "0.0.0.0/0" in valor or "::/0" in valor:
            return True
    return False


def _es_ingreso(tipo: str, cuerpo: str) -> bool:
    if tipo == "aws_vpc_security_group_ingress_rule":
        return True
    if tipo == "aws_vpc_security_group_egress_rule":
        return False
    if tipo == "aws_security_group_rule":
        return bool(re.search(r'type\s*=\s*"ingress"', cuerpo))
    if tipo == "aws_security_group":
        return "ingress" in cuerpo
    return False


def _bloques_ingreso(cuerpo: str) -> list[str]:
    """Extrae sub-bloques `ingress { ... }` de un aws_security_group."""
    bloques: list[str] = []
    for coincidencia in re.finditer(r"ingress\s*\{", cuerpo):
        inicio = coincidencia.end() - 1
        profundidad = 0
        for posicion in range(inicio, len(cuerpo)):
            if cuerpo[posicion] == "{":
                profundidad += 1
            elif cuerpo[posicion] == "}":
                profundidad -= 1
                if profundidad == 0:
                    bloques.append(cuerpo[inicio + 1:posicion])
                    break
    return bloques


def _state_rastreado(raiz: Path) -> tuple[list[str], str | None]:
    try:
        salida = subprocess.run(
            ["git", "ls-files", "*.tfstate", "*.tfstate.*"],
            cwd=raiz, capture_output=True, text=True, timeout=30, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return [], f"{type(exc).__name__}: {exc}"
    if salida.returncode != 0:
        return [], (salida.stderr.strip() or f"git exit {salida.returncode}")
    return [linea for linea in salida.stdout.splitlines() if linea.strip()], None


def analizar(raiz: Path, comprobar_git: bool = True) -> tuple[list[dict], str | None]:
    hallazgos: list[dict] = []
    archivos = _archivos(raiz)
    buckets: list[tuple[str, Path, int]] = []
    cifrados: set[str] = set()
    cifrado_dinamico = False

    for archivo in archivos:
        texto = _sin_comentarios(archivo.read_text(encoding="utf-8", errors="replace"))
        exentos_usados = 0
        es_archivo_excepcion = archivo.relative_to(raiz).as_posix() == EXCEPCION_RESOURCE_COMODIN["archivo"]
        rangos_data = _rangos_data(texto)
        docs_kms = _docs_de_kms(texto)
        for tipo, nombre, cuerpo, posicion in _recursos(texto):
            if tipo == "aws_s3_bucket":
                buckets.append((nombre, archivo, texto[:posicion].count("\n") + 1))
            elif tipo == "aws_s3_bucket_server_side_encryption_configuration":
                sse = PATRON_SSE.search(cuerpo)
                if not sse or sse.group(1) not in ("AES256", "aws:kms"):
                    continue
                referencias = {m.group(1) for m in PATRON_BUCKET_REF.finditer(cuerpo)}
                if referencias:
                    cifrados |= referencias
                else:
                    cifrado_dinamico = True
            elif _es_ingreso(tipo, cuerpo):
                cuerpos = _bloques_ingreso(cuerpo) if tipo == "aws_security_group" else [cuerpo]
                if any(_cidr_publico(bloque) for bloque in cuerpos):
                    hallazgos.append({
                        "regla": "SG_PUBLICO", "severidad": "HIGH",
                        "archivo": archivo.relative_to(raiz).as_posix(),
                        "linea": texto[:posicion].count("\n") + 1,
                    })
        for coincidencia in PATRON_IAM_LISTA.finditer(texto):
            if re.search(r"[\"']\*[\"']", coincidencia.group(2)):
                if coincidencia.group(1).lower() == "resources" and _en_documento_de_kms(
                    coincidencia.start(), rangos_data, docs_kms
                ):
                    continue
                if (
                    coincidencia.group(1).lower() == "resource"
                    and es_archivo_excepcion
                    and exentos_usados < EXCEPCION_RESOURCE_COMODIN["maximo"]
                    and _statement_exento(texto, coincidencia.start())
                ):
                    exentos_usados += 1
                    continue
                hallazgos.append({
                    "regla": "IAM_WILDCARD", "severidad": "HIGH",
                    "archivo": archivo.relative_to(raiz).as_posix(),
                    "linea": texto[:coincidencia.start()].count("\n") + 1,
                })
        for coincidencia in PATRON_IAM_ESCALAR.finditer(texto):
            if coincidencia.group(1).lower() == "resource" and _en_documento_de_kms(
                coincidencia.start(), rangos_data, docs_kms
            ):
                continue
            if (
                coincidencia.group(1).lower() == "resource"
                and es_archivo_excepcion
                and exentos_usados < EXCEPCION_RESOURCE_COMODIN["maximo"]
                and _statement_exento(texto, coincidencia.start())
            ):
                exentos_usados += 1
                continue
            hallazgos.append({
                "regla": "IAM_WILDCARD", "severidad": "HIGH",
                "archivo": archivo.relative_to(raiz).as_posix(),
                "linea": texto[:coincidencia.start()].count("\n") + 1,
            })
        for coincidencia in PATRON_FORCE.finditer(texto):
            hallazgos.append({
                "regla": "FORCE_DESTROY", "severidad": "HIGH",
                "archivo": archivo.relative_to(raiz).as_posix(),
                "linea": texto[:coincidencia.start()].count("\n") + 1,
            })
        for coincidencia in PATRON_ACL.finditer(texto):
            hallazgos.append({
                "regla": "ACL_PUBLICA", "severidad": "HIGH",
                "archivo": archivo.relative_to(raiz).as_posix(),
                "linea": texto[:coincidencia.start()].count("\n") + 1,
            })

    for nombre, archivo, linea in buckets:
        if nombre in cifrados:
            continue
        regla = "S3_CIFRADO_NO_VERIFICABLE" if cifrado_dinamico else "S3_SIN_CIFRADO"
        hallazgos.append({
            "regla": regla, "severidad": "HIGH",
            "archivo": archivo.relative_to(raiz).as_posix(), "linea": linea,
        })

    error_git = None
    if comprobar_git:
        rastreados, error_git = _state_rastreado(raiz)
        for ruta in rastreados:
            hallazgos.append({"regla": "TFSTATE_RASTREADO", "severidad": "CRITICAL", "archivo": ruta, "linea": 1})
        if error_git is not None:
            hallazgos.append({"regla": "GIT_CHECK_FAILED", "severidad": "CRITICAL", "archivo": ".", "linea": 1})
    return hallazgos, error_git


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Escaneo IaC DevSecOps (I-100)")
    parser.add_argument("--raiz", type=Path, default=Path("infra/terraform"))
    parser.add_argument("--sin-git", action="store_true")
    parser.add_argument("--json", type=Path, default=None)
    args = parser.parse_args(argv)
    raiz = args.raiz.resolve()
    if not raiz.is_dir():
        print(f"IAC_DEVSECOPS_FAIL: no existe {raiz}")
        return 1
    hallazgos, error_git = analizar(raiz, comprobar_git=not args.sin_git)
    if args.json is not None:
        args.json.write_text(
            json.dumps({"hallazgos": hallazgos, "git_error": error_git}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    if hallazgos:
        print("IAC_DEVSECOPS_FAIL")
        for hallazgo in hallazgos:
            print(f" - {hallazgo['severidad']} {hallazgo['regla']} {hallazgo['archivo']}:{hallazgo['linea']}")
        return 1
    print(f"IAC_DEVSECOPS_PASS: {len(_archivos(raiz))} archivos sin hallazgos")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
