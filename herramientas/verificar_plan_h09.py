#!/usr/bin/env python3
"""Guardia de planificacion Terraform para H09 — fallo cerrado.

Origen del control: en dos sesiones se genero un plan productivo usando solo
`release-*.tfvars`. Como `desplegar_aplicacion` tiene default `false`, el plan
proponia **destruir la CMK y modulos completos**.

Dos modos deliberadamente separados:

  # PRODUCTIVO (el unico que puede preceder a un apply)
  verificar_plan_h09.py --productivo \
      --tfplan h09.tfplan --sha-autorizado <sha256> \
      --contexto fase-base.tfvars release-v0221c.tfvars \
      --env-dir infra/terraform/envs/h08i --region us-east-2 \
      --permitir "ADDRESS|update|policy,description" [--permitir ...] \
      --permitir-waf-cambio override

  # FIXTURES (solo pruebas; nunca certifica un apply)
  verificar_plan_h09.py --plan fixture.json ...

En modo productivo el JSON **no se acepta de fuera**: el propio guardia ejecuta
`terraform show -json` sobre el binario autorizado y analiza esa salida, de modo
que un JSON sustituido no puede certificar otro plan.

No imprime valores de atributos (los planes contienen secretos en claro).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

# --- Formato JSON de Terraform ---------------------------------------------
# https://developer.hashicorp.com/terraform/internals/json-format
ACCIONES_CONOCIDAS = {
    ("no-op",),
    ("create",),
    ("update",),
    ("delete",),
    ("read",),
    ("delete", "create"),
    ("create", "delete"),
}
MODOS_CONOCIDOS = {"managed", "data"}

# Categorias de cambio WAF autorizables de forma independiente.
CATEGORIAS_WAF = {"default_action", "rate_limit", "ventana", "override", "prioridad", "reglas"}

ATRIBUTOS_CRITICOS = (
    "policy",
    "image_id",
    "user_data",
    "password",
    "access_string",
    "deletion_protection",
    "point_in_time_recovery",
    "server_side_encryption_configuration",
)

CLAVE_CREDENCIAL = "redis_password" + "_aplicacion"

BASE_OBLIGATORIA = {
    "desplegar_aplicacion": r"^\s*desplegar_aplicacion\s*=\s*true\s*$",
    "principal_operador_arn": r"^\s*principal_operador_arn\s*=\s*\"arn:aws:iam::\d{12}:role/.+\"\s*$",
    # Fase D H09: la base puede declarar el singular heredado VACIO para retirar
    # la credencial antigua. En ese caso el release DEBE declarar la lista con
    # 1-2 credenciales (se comprueba abajo). Un singular no vacio conserva el
    # contrato anterior y sigue prohibido repetirlo en el release.
    CLAVE_CREDENCIAL: r"^\s*redis_password_aplicacion\s*=\s*(\"\"|\".+\")\s*$",
}

RELEASE_OBLIGATORIA = {
    "artefacto_s3_uri": r"^\s*artefacto_s3_uri\s*=\s*\"s3://[^\"]+/releases/[^\"]+\"\s*$",
    "artefacto_sha256": r"^\s*artefacto_sha256\s*=\s*\"[0-9a-fA-F]{64}\"\s*$",
    "unidad_s3_uri": r"^\s*unidad_s3_uri\s*=\s*\"s3://[^\"]+\"\s*$",
    "unidad_sha256": r"^\s*unidad_sha256\s*=\s*\"[0-9a-fA-F]{64}\"\s*$",
    "secretos_version": r"^\s*secretos_version\s*=\s*\"v\d+\"\s*$",
}

BACKEND_ESPERADO = {
    "bucket": r'bucket\s*=\s*"([^"]+)"',
    "key": r'key\s*=\s*"([^"]+)"',
    "region": r'region\s*=\s*"([^"]+)"',
}

# Variables de entorno que alteran el plan sin pasar por los var-files.
ENTORNO_PROHIBIDO = ("TF_VAR_", "TF_CLI_ARGS", "TF_WORKSPACE", "TF_DATA_DIR")


# ---------------------------------------------------------------------------
# Credenciales Redis: validacion semantica (H09-1)
# ---------------------------------------------------------------------------
# El contrato anterior contaba comillas con una regex: un comentario con una
# cadena entrecomillada, una coma final o una cadena vacia alteraban el conteo.
# Aqui se parsea la lista HCL de verdad y se compara su huella SHA-256 sin
# imprimir jamas el valor. La huella es reproducible:
#   sha256(json.dumps(lista, ensure_ascii=False, separators=(",", ":")))
PATRON_SHA256_CREDENCIALES = re.compile(r"^[0-9a-f]{64}$")
ASIGNACION_LISTA = re.compile(r"^[ \t]*redis_passwords_aplicacion[ \t]*=[ \t]*\[", re.MULTILINE)
ASIGNACION_SINGULAR = re.compile(
    r'^[ \t]*redis_password_aplicacion[ \t]*=[ \t]*(?P<valor>"(?:[^"\\\n]|\\.)*")'
    r"[ \t]*(?:#.*)?$",
    re.MULTILINE,
)
NOMBRE_VARIABLE_CREDENCIAL = re.compile(
    r"^[ \t]*(?P<nombre>redis_passwords?_aplicacion)[ \t]*=", re.MULTILINE
)
MAXIMO_CREDENCIALES = 2


class ErrorCredenciales(ValueError):
    """Lista de credenciales con sintaxis o contenido invalido."""


class Credenciales:
    """Valores efectivos sin exponerlos: solo cantidad y huella SHA-256."""

    __slots__ = ("valores",)

    def __init__(self, valores: tuple[str, ...]) -> None:
        self.valores = tuple(valores)

    @property
    def cantidad(self) -> int:
        return len(self.valores)

    @property
    def sha256(self) -> str:
        return huella_credenciales(self.valores)

    def __eq__(self, otro: object) -> bool:
        return isinstance(otro, Credenciales) and self.valores == otro.valores

    def __repr__(self) -> str:  # nunca imprime valores
        return f"Credenciales(cantidad={self.cantidad})"


def huella_credenciales(valores: tuple[str, ...] | list[str]) -> str:
    """SHA-256 de la lista canonica, en el orden declarado."""
    canonico = json.dumps(list(valores), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()


def huella_conjunto(valores: tuple[str, ...] | list[str]) -> str:
    """SHA-256 del conjunto ordenado: misma huella si solo cambia el orden."""
    canonico = json.dumps(sorted(valores), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()


def _saltar_espacios_y_comentarios(texto: str, indice: int) -> int:
    total = len(texto)
    while indice < total:
        caracter = texto[indice]
        if caracter in " \t\r\n":
            indice += 1
            continue
        if caracter == "#" or texto.startswith("//", indice):
            fin = texto.find("\n", indice)
            indice = total if fin < 0 else fin + 1
            continue
        if texto.startswith("/*", indice):
            fin = texto.find("*/", indice + 2)
            if fin < 0:
                raise ErrorCredenciales("CREDENCIALES_SINTAXIS: comentario /* sin cerrar")
            indice = fin + 2
            continue
        break
    return indice


def _decodificar_cadena(texto: str, indice: int) -> tuple[str, int]:
    """Lee una cadena HCL entrecomillada. Rechaza interpolaciones."""
    total = len(texto)
    if indice >= total or texto[indice] != '"':
        raise ErrorCredenciales("CREDENCIALES_SINTAXIS: se esperaba una cadena entrecomillada")
    indice += 1
    salida: list[str] = []
    escapes = {
        '"': '"',
        "\\": "\\",
        "n": "\n",
        "r": "\r",
        "t": "\t",
        "b": "\b",
        "f": "\f",
        "/": "/",
    }
    while indice < total:
        caracter = texto[indice]
        if caracter == '"':
            return "".join(salida), indice + 1
        if caracter == "\n":
            raise ErrorCredenciales("CREDENCIALES_SINTAXIS: cadena sin cerrar antes de fin de linea")
        if caracter == "\\":
            indice += 1
            if indice >= total:
                raise ErrorCredenciales("CREDENCIALES_SINTAXIS: escape incompleto")
            escape = texto[indice]
            if escape in escapes:
                salida.append(escapes[escape])
                indice += 1
                continue
            if escape in ("u", "U"):
                ancho = 4 if escape == "u" else 8
                bruto = texto[indice + 1 : indice + 1 + ancho]
                if len(bruto) != ancho or not re.fullmatch(r"[0-9a-fA-F]+", bruto):
                    raise ErrorCredenciales("CREDENCIALES_SINTAXIS: escape unicode invalido")
                salida.append(chr(int(bruto, 16)))
                indice += 1 + ancho
                continue
            raise ErrorCredenciales(f"CREDENCIALES_SINTAXIS: escape no soportado \\{escape}")
        if caracter in ("$", "%") and texto.startswith(caracter + "{", indice):
            raise ErrorCredenciales(
                "CREDENCIALES_SINTAXIS: interpolacion no permitida en una credencial"
            )
        salida.append(caracter)
        indice += 1
    raise ErrorCredenciales("CREDENCIALES_SINTAXIS: cadena sin cerrar")


def _parsear_lista(texto: str, indice_corchete: int) -> tuple[tuple[str, ...], int]:
    """Parsea `[ ... ]` de forma estructural y devuelve (valores, indice tras `]`)."""
    total = len(texto)
    indice = indice_corchete + 1
    valores: list[str] = []
    esperando_valor = True
    while True:
        indice = _saltar_espacios_y_comentarios(texto, indice)
        if indice >= total:
            raise ErrorCredenciales("CREDENCIALES_SINTAXIS: lista sin cerrar")
        caracter = texto[indice]
        if caracter == "]":
            if esperando_valor and valores:
                # coma final antes de ]: permitida
                pass
            return tuple(valores), indice + 1
        if caracter == ",":
            raise ErrorCredenciales("CREDENCIALES_SINTAXIS: coma inesperada (elemento vacio)")
        if not esperando_valor:
            raise ErrorCredenciales("CREDENCIALES_SINTAXIS: falta la coma entre elementos")
        valor, indice = _decodificar_cadena(texto, indice)
        valores.append(valor)
        indice = _saltar_espacios_y_comentarios(texto, indice)
        if indice >= total:
            raise ErrorCredenciales("CREDENCIALES_SINTAXIS: lista sin cerrar")
        if texto[indice] == ",":
            indice += 1
            esperando_valor = True
            continue
        if texto[indice] == "]":
            return tuple(valores), indice + 1
        raise ErrorCredenciales(
            "CREDENCIALES_SINTAXIS: se esperaba ',' o ']' tras un elemento"
        )


def _validar_valores(valores: tuple[str, ...], origen: str) -> list[str]:
    problemas: list[str] = []
    if any(not isinstance(valor, str) for valor in valores):
        return [f"CREDENCIALES_TIPO_INVALIDO {origen}: se exigen cadenas"]
    if any(valor == "" for valor in valores):
        problemas.append(f"CREDENCIALES_VACIAS {origen}: ningun elemento puede ser cadena vacia")
    if len(set(valores)) != len(valores):
        problemas.append(
            f"CREDENCIALES_DUPLICADAS {origen}: {len(valores)} elementos con valores repetidos"
        )
    if len(valores) > MAXIMO_CREDENCIALES:
        problemas.append(
            f"CREDENCIALES_LISTA_INVALIDA {origen}: {len(valores)} credenciales; "
            f"ElastiCache admite como maximo {MAXIMO_CREDENCIALES}"
        )
    return problemas


def credenciales_de_texto(texto: str, origen: str) -> tuple[str | None, tuple[str, ...] | None, list[str]]:
    """Extrae el singular y la lista de un tfvars sin contar comillas.

    Devuelve (singular, lista, problemas). `singular` es None si la variable no
    aparece y "" si aparece vacia. `lista` es None si no aparece y () si es `[]`.
    """
    problemas: list[str] = []
    asignaciones = NOMBRE_VARIABLE_CREDENCIAL.findall(texto)
    if len([n for n in asignaciones if n == "redis_passwords_aplicacion"]) > 1:
        problemas.append(f"CREDENCIALES_DUPLICADAS {origen}: redis_passwords_aplicacion declarada mas de una vez")
    if len([n for n in asignaciones if n == "redis_password_aplicacion"]) > 1:
        problemas.append(f"CREDENCIALES_DUPLICADAS {origen}: redis_password_aplicacion declarada mas de una vez")

    singular: str | None = None
    coincidencias_singular = list(ASIGNACION_SINGULAR.finditer(texto))
    if coincidencias_singular:
        try:
            singular = _decodificar_cadena(coincidencias_singular[0].group("valor"), 0)[0]
        except ErrorCredenciales as exc:
            problemas.append(f"{exc} ({origen}: redis_password_aplicacion)")
        if singular is not None and len(singular) > 0 and singular.strip() == "":
            problemas.append(f"CREDENCIALES_VACIAS {origen}: redis_password_aplicacion solo contiene espacios")
    elif any(n == "redis_password_aplicacion" for n in asignaciones):
        problemas.append(
            f"CREDENCIALES_SINTAXIS {origen}: redis_password_aplicacion no es una cadena entrecomillada simple"
        )

    lista: tuple[str, ...] | None = None
    coincidencias_lista = list(ASIGNACION_LISTA.finditer(texto))
    if coincidencias_lista:
        indice_corchete = coincidencias_lista[0].end() - 1
        try:
            valores, fin = _parsear_lista(texto, indice_corchete)
        except ErrorCredenciales as exc:
            problemas.append(f"{exc} ({origen}: redis_passwords_aplicacion)")
            valores, fin = (), indice_corchete
        else:
            problemas.extend(_validar_valores(valores, origen))
        # Tras `]` solo se admite fin de linea o comentario.
        resto = texto[fin:]
        primera_linea = resto.split("\n", 1)[0].strip()
        if primera_linea and not primera_linea.startswith(("#", "//")):
            problemas.append(
                f"CREDENCIALES_SINTAXIS {origen}: contenido inesperado tras la lista de credenciales"
            )
        lista = valores
    elif any(n == "redis_passwords_aplicacion" for n in asignaciones):
        problemas.append(
            f"CREDENCIALES_SINTAXIS {origen}: redis_passwords_aplicacion debe ser una lista HCL"
        )

    if lista is not None:
        if len(set(lista)) != len(lista):
            pass  # ya reportado por _validar_valores
        if any(valor == "" for valor in lista):
            pass  # ya reportado

    return singular, lista, problemas


def credenciales_de_contexto(var_files: list[Path]) -> tuple[Credenciales | None, list[str]]:
    """Credenciales efectivas segun el contrato de `fase-base` + `release`."""
    if len(var_files) != 2:
        return None, []
    base, release = var_files
    try:
        singular_base, _, problemas_base = credenciales_de_texto(_leer(base), base.name)
        _, lista_release, problemas_release = credenciales_de_texto(_leer(release), release.name)
    except OSError as exc:
        return None, [f"CREDENCIALES_ILEGIBLES: {exc}"]
    problemas = problemas_base + problemas_release

    if lista_release is not None and len(lista_release) > 0:
        if singular_base:
            if singular_base not in lista_release:
                problemas.append(
                    "CREDENCIALES_SINGULAR_FUERA_DE_LISTA: redis_password_aplicacion no figura "
                    "en redis_passwords_aplicacion; la precondicion de Terraform fallaria"
                )
        return Credenciales(lista_release), problemas
    if lista_release == ():
        if singular_base:
            return Credenciales((singular_base,)), problemas
        problemas.append(
            "CREDENCIALES_AUSENTES: la lista esta vacia y no hay redis_password_aplicacion"
        )
        return None, problemas
    if singular_base:
        return Credenciales((singular_base,)), problemas
    if singular_base == "":
        problemas.append(
            "BASE_SINGULAR_VACIO_SIN_LISTA: la base vacio redis_password_aplicacion "
            "y el release no declara redis_passwords_aplicacion"
        )
    return None, problemas


def credenciales_del_plan(plan: object) -> tuple[Credenciales | None, list[str]]:
    """Credenciales efectivas declaradas en `terraform show -json` (variables)."""
    if not isinstance(plan, dict):
        return None, ["PLAN_VARIABLES_MALFORMADAS: el plan no es un objeto"]
    variables = plan.get("variables")
    if variables is None:
        return None, []
    if not isinstance(variables, dict):
        return None, ["PLAN_VARIABLES_MALFORMADAS: 'variables' no es un objeto"]

    _ENTRADA_INVALIDA = object()

    def _valor(nombre: str) -> tuple[bool, object]:
        entrada = variables.get(nombre)
        if entrada is None:
            return False, None
        if not isinstance(entrada, dict) or "value" not in entrada:
            return True, _ENTRADA_INVALIDA
        return True, entrada.get("value")

    problemas: list[str] = []

    presente_singular, valor_singular = _valor("redis_password_aplicacion")
    presente_lista, valor_lista = _valor("redis_passwords_aplicacion")

    singular: str | None = None
    if presente_singular:
        if valor_singular is _ENTRADA_INVALIDA or not isinstance(valor_singular, str):
            problemas.append("PLAN_CREDENCIALES_TIPO_INVALIDO: redis_password_aplicacion no es cadena")
        else:
            singular = valor_singular
            if singular.strip() == "" and singular != "":
                problemas.append("CREDENCIALES_VACIAS plan: redis_password_aplicacion solo contiene espacios")

    lista: tuple[str, ...] = ()
    if presente_lista:
        if valor_lista is _ENTRADA_INVALIDA or not isinstance(valor_lista, list):
            problemas.append("PLAN_CREDENCIALES_TIPO_INVALIDO: redis_passwords_aplicacion no es lista")
        elif not all(isinstance(elemento, str) for elemento in valor_lista):
            problemas.append("PLAN_CREDENCIALES_TIPO_INVALIDO: la lista contiene elementos no cadena")
        else:
            lista = tuple(valor_lista)
            problemas.extend(_validar_valores(lista, "plan"))

    if lista:
        if singular:
            problemas.append(
                "CREDENCIALES_AMBIGUAS plan: se declaran redis_password_aplicacion y "
                "redis_passwords_aplicacion a la vez"
            )
            if singular not in lista:
                problemas.append(
                    "CREDENCIALES_SINGULAR_FUERA_DE_LISTA plan: la singular no figura en la lista"
                )
        return Credenciales(lista), problemas
    if singular:
        return Credenciales((singular,)), problemas
    if presente_singular or presente_lista:
        problemas.append("CREDENCIALES_AUSENTES plan: no hay ninguna credencial efectiva")
    return None, problemas


# ---------------------------------------------------------------------------
# Contexto
# ---------------------------------------------------------------------------
def _leer(ruta: Path) -> str:
    return ruta.read_text(encoding="utf-8", errors="replace")


def verificar_contexto(
    var_files: list[Path],
    *,
    env_dir: Path | None = None,
    region_esperada: str | None = None,
    credenciales_sha256_esperado: str | None = None,
) -> list[str]:
    """Valida el contexto efectivo. Sin banderas que desactiven las protecciones."""
    errores: list[str] = []

    if len(var_files) != 2:
        return [
            f"VAR_FILES_INVALIDOS: {len(var_files)} archivo(s). Se exige exactamente "
            "`fase-base.tfvars` y el `release-<version>.tfvars` vigente, en ese orden. "
            "Con un solo archivo `desplegar_aplicacion` cae a su default false y el plan "
            "destruye la CMK y los modulos; con un tercero se puede sobrescribir la base."
        ]

    base, release = var_files
    for r in (base, release):
        if not r.is_file():
            errores.append(f"VAR_FILE_NO_EXISTE {r.name}")
    if errores:
        return errores

    if "fase-base" not in base.name:
        errores.append(f"BASE_NOMBRE_INESPERADO {base.name}: se esperaba `fase-base.tfvars`")

    texto_base = _leer(base)
    texto_release = _leer(release)

    for nombre, patron in BASE_OBLIGATORIA.items():
        if not re.search(patron, texto_base, re.MULTILINE):
            errores.append(f"BASE_SIN_{nombre.upper()}: ausente o invalido en {base.name}")

    for nombre, patron in RELEASE_OBLIGATORIA.items():
        if not re.search(patron, texto_release, re.MULTILINE):
            errores.append(f"RELEASE_SIN_{nombre.upper()}: ausente o invalido en {release.name}")

    if re.search(r"^\s*desplegar_aplicacion\s*=\s*false\s*$", texto_release, re.MULTILINE):
        errores.append("RELEASE_DESPLEGAR_APLICACION_FALSE: el release no puede desactivar el despliegue")

    for nombre, patron in BASE_OBLIGATORIA.items():
        if nombre != "desplegar_aplicacion" and re.search(rf"^\s*{nombre}\s*=", texto_release, re.MULTILINE):
            errores.append(f"RELEASE_REDEFINE_{nombre.upper()}: el release no debe repetir variables de la base")

    # Semantica de credenciales: parser HCL real (no conteo de comillas), sin
    # elementos vacios, sin duplicados, maximo 2, singular contenido en la lista
    # y huella SHA-256 comparada cuando el Gate la aporta. Nunca se imprime el valor.
    credenciales, problemas_credenciales = credenciales_de_contexto([base, release])
    errores.extend(problemas_credenciales)
    if credenciales_sha256_esperado:
        esperado = credenciales_sha256_esperado.strip().lower()
        if not PATRON_SHA256_CREDENCIALES.fullmatch(esperado):
            errores.append(
                "CREDENCIALES_SHA_INVALIDO: --credenciales-sha256 exige 64 hexadecimales"
            )
        elif credenciales is None:
            errores.append(
                "CREDENCIALES_SHA_SIN_LISTA: se aporto una huella y el contexto no declara credenciales"
            )
        elif credenciales.sha256 != esperado:
            errores.append(
                "CREDENCIALES_SHA_DISTINTO: la huella de la lista no coincide con la autorizada "
                f"(declaradas {credenciales.cantidad})"
            )

    # Entorno: TF_VAR_*, TF_CLI_ARGS* y workspace alteran el plan efectivo.
    for clave in os.environ:
        for pref in ENTORNO_PROHIBIDO:
            if clave.startswith(pref):
                errores.append(
                    f"ENTORNO_PROHIBIDO {clave}: altera el plan fuera de los var-files aprobados"
                )
                break

    if env_dir is not None:
        if not env_dir.is_dir():
            errores.append(f"ENV_DIR_NO_EXISTE {env_dir}")
        else:
            for patron in ("*.auto.tfvars", "*.auto.tfvars.json", "terraform.tfvars", "terraform.tfvars.json"):
                for p in sorted(env_dir.glob(patron)):
                    errores.append(f"TFVARS_AUTOMATICO {p.name}: se aplica sin control explicito")
            backend = env_dir / "backend.tf"
            if not backend.is_file():
                errores.append("BACKEND_TF_AUSENTE")
            else:
                tb = _leer(backend)
                for campo, patron in BACKEND_ESPERADO.items():
                    if not re.search(patron, tb):
                        errores.append(f"BACKEND_SIN_{campo.upper()}")
                if region_esperada:
                    m = re.search(BACKEND_ESPERADO["region"], tb)
                    if m and m.group(1) != region_esperada:
                        errores.append(f"BACKEND_REGION_DISTINTA: {m.group(1)} != {region_esperada}")

    return errores


# ---------------------------------------------------------------------------
# Estructura
# ---------------------------------------------------------------------------
def _validar_estructura(plan: object) -> tuple[list[str], list[dict]]:
    if not isinstance(plan, dict):
        return ["PLAN_RAIZ_NO_OBJETO"], []
    errores: list[str] = []

    fv = plan.get("format_version")
    if not isinstance(fv, str) or not re.fullmatch(r"\d+\.\d+", fv):
        errores.append("PLAN_FORMAT_VERSION_INVALIDO")
    else:
        if int(fv.split(".")[0]) < 1:
            errores.append("PLAN_FORMAT_VERSION_INCOMPATIBLE")

    tv = plan.get("terraform_version")
    if not isinstance(tv, str) or not re.fullmatch(r"\d+\.\d+\.\d+", tv):
        errores.append("PLAN_TERRAFORM_VERSION_INVALIDA")
    else:
        if tuple(int(x) for x in tv.split(".")) < (1, 5, 0):
            errores.append("PLAN_TERRAFORM_VERSION_ANTIGUA")

    if plan.get("complete") is False:
        errores.append("PLAN_INCOMPLETO")
    if plan.get("errored") is True:
        errores.append("PLAN_CON_ERRORES")

    # `applyable=false` es normal en un plan no-op (no hay nada que aplicar).
    # Solo es un error si el plan declara cambios reales.
    if "resource_changes" not in plan:
        errores.append("PLAN_SIN_RESOURCE_CHANGES: un JSON vacio no certifica ausencia de cambios")
        return errores, []
    cambios = plan.get("resource_changes")
    if not isinstance(cambios, list):
        errores.append("PLAN_RESOURCE_CHANGES_NO_LISTA")
        return errores, []

    def _hay_cambios() -> bool:
        for c in cambios:
            if isinstance(c, dict):
                acts = (c.get("change") or {}).get("actions") or []
                if list(acts) != ["no-op"]:
                    return True
        return False

    if plan.get("applyable") is False and _hay_cambios():
        errores.append("PLAN_NO_APLICABLE: declara cambios y no es aplicable")

    vistos: set[str] = set()
    for c in cambios:
        if not isinstance(c, dict):
            errores.append("PLAN_CAMBIO_NO_OBJETO")
            continue
        address = c.get("address")
        if not isinstance(address, str) or not address.strip():
            errores.append("PLAN_RECURSO_SIN_ADDRESS")
            continue
        if address in vistos:
            errores.append(f"PLAN_ADDRESS_DUPLICADO {address}")
        vistos.add(address)

        modo = c.get("mode")
        if modo not in MODOS_CONOCIDOS:
            errores.append(f"PLAN_MODE_DESCONOCIDO {address} modo={modo}")

        ch = c.get("change")
        if not isinstance(ch, dict):
            errores.append(f"PLAN_CAMBIO_SIN_CHANGE {address}")
            continue
        acts = ch.get("actions")
        if not isinstance(acts, list) or not acts:
            errores.append(f"PLAN_ACCIONES_AUSENTES {address}")
            continue
        if not all(isinstance(a, str) for a in acts):
            errores.append(f"PLAN_ACCION_NO_STRING {address}")
            continue
        if tuple(acts) not in ACCIONES_CONOCIDAS:
            errores.append(f"PLAN_ACCION_DESCONOCIDA {address} {'+'.join(acts)}")
            continue

        # Coherencia modo/acciones.
        if modo == "data" and tuple(acts) != ("read",):
            errores.append(f"PLAN_DATA_CON_MUTACION {address} acciones={'+'.join(acts)}")
        if modo == "managed" and tuple(acts) == ("read",):
            errores.append(f"PLAN_MANAGED_COMO_LECTURA {address}")

    return errores, [c for c in cambios if isinstance(c, dict)]


# ---------------------------------------------------------------------------
# WAF estructural
# ---------------------------------------------------------------------------
def _reglas_waf(bloque) -> dict:
    salida: dict = {}
    if not isinstance(bloque, list):
        return salida
    for r in bloque:
        if not isinstance(r, dict) or not r.get("name"):
            continue
        override = r.get("override_action") or []
        modo_override = None
        for o in override if isinstance(override, list) else []:
            if isinstance(o, dict):
                if o.get("count") is not None:
                    modo_override = "count"
                elif o.get("none") is not None:
                    modo_override = "none"
        modos_accion = []
        for a in (r.get("action") or []) if isinstance(r.get("action"), list) else []:
            if isinstance(a, dict):
                modos_accion.extend([k for k, v in a.items() if v not in ([], None)])
        stmt = r.get("statement") if isinstance(r.get("statement"), dict) else {}
        rbs = stmt.get("rate_based_statement") if isinstance(stmt.get("rate_based_statement"), dict) else {}
        salida[r["name"]] = {
            "priority": r.get("priority"),
            "override": modo_override,
            "acciones": tuple(sorted(modos_accion)),
            "rate": (rbs.get("limit"), rbs.get("aggregate_key_type"),
                     json.dumps(rbs.get("forwarded_ip_config"), sort_keys=True)),
            "ventana": rbs.get("evaluation_window_sec"),
            "rule_action_override": json.dumps(r.get("rule_action_override"), sort_keys=True),
        }
    return salida


def _verificar_waf(cambio: dict, address: str, categorias: set[str]) -> list[str]:
    errores: list[str] = []
    ch = cambio.get("change") or {}
    antes, despues = ch.get("before") or {}, ch.get("after") or {}
    if not isinstance(antes, dict) or not isinstance(despues, dict):
        return [f"WAF_CAMBIO_ILEGIBLE {address}"]

    if json.dumps(antes.get("default_action"), sort_keys=True) != json.dumps(despues.get("default_action"), sort_keys=True):
        if "default_action" not in categorias:
            errores.append(f"WAF_DEFAULT_ACTION_CAMBIADA {address}")
    if isinstance(despues.get("default_action"), dict) and despues["default_action"].get("block"):
        if "default_action" not in categorias:
            errores.append(f"WAF_DEFAULT_ACTION_BLOCK {address}")

    r_a, r_d = _reglas_waf(antes.get("rule")), _reglas_waf(despues.get("rule"))

    eliminadas = sorted(set(r_a) - set(r_d))
    if eliminadas and "reglas" not in categorias:
        errores.append(f"WAF_REGLAS_ELIMINADAS {address}: {', '.join(eliminadas)}")
    nuevas = sorted(set(r_d) - set(r_a))
    if nuevas and "reglas" not in categorias:
        errores.append(f"WAF_REGLAS_NUEVAS {address}: {', '.join(nuevas)}")

    for nombre in sorted(set(r_a) & set(r_d)):
        a, d = r_a[nombre], r_d[nombre]
        if a["priority"] != d["priority"] and "prioridad" not in categorias:
            errores.append(f"WAF_PRIORIDAD_CAMBIADA {address}:{nombre}")
        if a["override"] != d["override"] and "override" not in categorias:
            errores.append(f"WAF_OVERRIDE_CAMBIADO {address}:{nombre}: {a['override']}->{d['override']}")
        if a["acciones"] != d["acciones"] and "override" not in categorias:
            errores.append(f"WAF_ACCION_CAMBIADA {address}:{nombre}")
        if a["rate"] != d["rate"] and "rate_limit" not in categorias:
            errores.append(f"WAF_RATE_LIMIT_CAMBIADO {address}:{nombre}")
        if a["ventana"] != d["ventana"] and "ventana" not in categorias:
            errores.append(f"WAF_VENTANA_CAMBIADA {address}:{nombre}")
        if a["rule_action_override"] != d["rule_action_override"] and "reglas" not in categorias:
            errores.append(f"WAF_RULE_ACTION_OVERRIDE_CAMBIADO {address}:{nombre}")

    return errores


# ---------------------------------------------------------------------------
# Auditoria
# ---------------------------------------------------------------------------
def _parsear_permisos(entradas: list[str]) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """`ADDRESS|accion1+accion2|attr1,attr2` -> (acciones, atributos) por direccion.

    Una autorizacion de `update` sin lista de atributos es ambigua y se rechaza:
    autorizar una actualizacion no equivale a autorizar cualquier cambio.
    """
    acciones: dict[str, set[str]] = {}
    atributos: dict[str, set[str]] = {}
    for e in entradas:
        partes = [x.strip() for x in e.split("|")]
        if len(partes) < 2 or not partes[0] or not partes[1]:
            raise ValueError(f"permiso mal formado: {e!r}")
        addr, accs = partes[0], partes[1]
        attrs = partes[2] if len(partes) > 2 else ""
        lista_acc = {a for a in accs.split("+") if a}
        if not lista_acc:
            raise ValueError(f"permiso sin acciones: {e!r}")
        desconocidas = lista_acc - {"update", "create", "no-op"}
        if desconocidas:
            raise ValueError(f"acciones no autorizables: {','.join(sorted(desconocidas))}")
        lista_attr = {a for a in attrs.split(",") if a}
        if "update" in lista_acc and not lista_attr:
            raise ValueError(
                f"permiso de update sin atributos: {addr!r}. Declare los atributos exactos "
                "(p. ej. '|update|policy') para que el Gate tenga alcance real."
            )
        acciones.setdefault(addr, set()).update(lista_acc)
        if lista_attr:
            atributos.setdefault(addr, set()).update(lista_attr)
    return acciones, atributos


def _atributos_cambiados(antes: dict, despues: dict) -> set[str]:
    claves = set(antes) | set(despues)
    return {k for k in claves if antes.get(k) != despues.get(k)}


def _desconocidos_recursivo(obj, ruta="") -> set[str]:
    """Claves de after_unknown relevantes en cualquier profundidad."""
    halladas: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ATRIBUTOS_CRITICOS and v:
                halladas.add(ruta + k)
            halladas |= _desconocidos_recursivo(v, ruta + k + ".")
    elif isinstance(obj, list):
        for x in obj:
            halladas |= _desconocidos_recursivo(x, ruta)
    return halladas


def verificar_plan(
    plan: object,
    *,
    permisos_acciones: dict[str, set[str]] | None = None,
    permisos_atributos: dict[str, set[str]] | None = None,
    waf_categorias: set[str] | None = None,
    max_creates: int = 0,
    credenciales_contexto: Credenciales | None = None,
    credenciales_sha256_esperado: str | None = None,
) -> list[str]:
    permisos_acciones = permisos_acciones or {}
    permisos_atributos = permisos_atributos or {}
    waf_categorias = waf_categorias or set()

    errores, cambios = _validar_estructura(plan)
    if errores:
        return errores

    # Valores efectivos del plan: la lista real, no el conteo de comillas.
    credenciales_plan, problemas_credenciales = credenciales_del_plan(plan)
    errores.extend(problemas_credenciales)
    if credenciales_plan is not None and credenciales_contexto is not None:
        if huella_conjunto(credenciales_plan.valores) != huella_conjunto(credenciales_contexto.valores):
            errores.append(
                "CREDENCIALES_PLAN_DISTINTO_CONTEXTO: el plan aplica "
                f"{credenciales_plan.cantidad} credencial(es) distinta(s) del contexto autorizado "
                f"({credenciales_contexto.cantidad})"
            )
    if credenciales_sha256_esperado:
        esperado = credenciales_sha256_esperado.strip().lower()
        if not PATRON_SHA256_CREDENCIALES.fullmatch(esperado):
            errores.append(
                "CREDENCIALES_SHA_INVALIDO: --credenciales-sha256 exige 64 hexadecimales"
            )
        elif credenciales_plan is None:
            errores.append(
                "CREDENCIALES_SHA_SIN_LISTA: el plan no declara variables de credenciales; "
                "la huella solo se puede comparar contra el contexto"
            )
        elif credenciales_plan.sha256 != esperado:
            errores.append(
                "CREDENCIALES_SHA_DISTINTO plan: la huella de la lista aplicada no coincide "
                f"(declaradas {credenciales_plan.cantidad})"
            )

    if not cambios:
        return errores

    creates = 0
    for c in cambios:
        address = c.get("address")
        tipo = c.get("type") or ""
        modo = c.get("mode") or "managed"
        ch = c.get("change") or {}
        acts = list(ch.get("actions") or [])
        if acts == ["no-op"]:
            continue
        # data source con lectura coherente: no muta nada (ya validado en estructura).
        if modo == "data" and acts == ["read"]:
            continue

        # Destructivo: siempre rechazado, aunque la direccion este autorizada.
        if "delete" in acts:
            errores.append(f"DELETE_NO_AUTORIZADO {address} tipo={tipo} acciones={'+'.join(acts)}")
            continue
        if ch.get("replace_paths"):
            errores.append(f"REEMPLAZO_PROHIBIDO {address} rutas={len(ch['replace_paths'])}")
            continue

        if acts == ["create"]:
            creates += 1

        for ruta in sorted(_desconocidos_recursivo(ch.get("after_unknown") or {})):
            errores.append(f"PLAN_VALOR_DESCONOCIDO {address} atributo={ruta}")

        # Autorizacion exacta por direccion + accion.
        permitidas = permisos_acciones.get(address)
        if permitidas is None:
            errores.append(f"MUTACION_NO_AUTORIZADA {address} tipo={tipo} acciones={'+'.join(acts)}")
            continue
        if not set(acts).issubset(permitidas):
            errores.append(
                f"ACCION_NO_AUTORIZADA {address} acciones={'+'.join(acts)} permitidas={','.join(sorted(permitidas))}"
            )
            continue

        # Atributos exactos cuando el Gate los delimita.
        if address in permisos_atributos:
            cambiados = _atributos_cambiados(ch.get("before") or {}, ch.get("after") or {})
            extra = cambiados - permisos_atributos[address]
            if extra:
                errores.append(
                    f"ATRIBUTOS_NO_AUTORIZADOS {address}: {','.join(sorted(extra))}"
                )

        if tipo == "aws_wafv2_web_acl":
            errores.extend(_verificar_waf(c, address, waf_categorias))

        if tipo == "aws_launch_template":
            ia = (ch.get("before") or {}).get("image_id")
            id_ = (ch.get("after") or {}).get("image_id")
            if ia and id_ and ia != id_:
                errores.append(f"CAMBIO_AMI_NO_AUTORIZADO {address}")

    if creates > max_creates:
        errores.append(f"CREATES_EXCEDIDOS {creates} > {max_creates}")

    return errores


# ---------------------------------------------------------------------------
# Binding real plan binario -> JSON
# ---------------------------------------------------------------------------
def _sha256(ruta: Path) -> str:
    h = hashlib.sha256()
    with ruta.open("rb") as f:
        for bloque in iter(lambda: f.read(1024 * 1024), b""):
            h.update(bloque)
    return h.hexdigest().upper()


def mostrar_plan_json(tfplan: Path, env_dir: Path) -> dict:
    """Ejecuta `terraform show -json` desde el entorno Terraform inicializado.

    El plan se pasa con ruta **absoluta**: la custodia del plan no contiene
    providers ni `.terraform`, por lo que ejecutar alli fallaria.
    No se crean copias del plan y no se imprime su contenido.
    """
    if not env_dir.is_dir():
        raise RuntimeError("env_dir no existe")
    plan_abs = tfplan.resolve()
    proc = subprocess.run(
        ["terraform", "show", "-json", str(plan_abs)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(env_dir.resolve()),
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"terraform show fallo (rc={proc.returncode})")
    return json.loads(proc.stdout.decode("utf-8", errors="replace"))


def _resumen(plan: dict) -> str:
    cuenta: dict[str, int] = {}
    for c in plan.get("resource_changes") or []:
        k = "+".join((c.get("change") or {}).get("actions") or [])
        cuenta[k] = cuenta.get(k, 0) + 1
    return f"recursos={len(plan.get('resource_changes') or [])} (" + \
        ", ".join(f"{k}={v}" for k, v in sorted(cuenta.items())) + ")"


def _entero_no_negativo(valor: str) -> int:
    try:
        n = int(valor)
    except ValueError:
        raise argparse.ArgumentTypeError(f"entero >= 0 requerido, recibido {valor!r}") from None
    if n < 0:
        raise argparse.ArgumentTypeError(f"entero >= 0 requerido, recibido {n}")
    return n


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Guardia de planificacion Terraform H09 (fallo cerrado)")
    p.add_argument("--productivo", action="store_true",
                   help="modo productivo: exige --tfplan y --sha-autorizado")
    p.add_argument("--tfplan", type=Path)
    p.add_argument("--sha-autorizado")
    p.add_argument("--plan", type=Path, help="solo fixtures; no certifica un apply")
    p.add_argument("--contexto", nargs="+", type=Path, metavar="TFVARS")
    p.add_argument("--env-dir", type=Path)
    p.add_argument("--region", dest="region_esperada")
    p.add_argument("--permitir", action="append", default=[], metavar="ADDR|acciones|atributos")
    p.add_argument("--permitir-waf-cambio", action="append", default=[], choices=sorted(CATEGORIAS_WAF))
    p.add_argument("--max-creates", type=_entero_no_negativo, default=0)
    p.add_argument(
        "--credenciales-sha256",
        default=None,
        help="huella SHA-256 autorizada de redis_passwords_aplicacion (sin imprimir el valor)",
    )
    p.add_argument(
        "--huella-credenciales",
        action="store_true",
        help="imprime solo la huella SHA-256 y la cantidad de credenciales del contexto",
    )
    args = p.parse_args(argv)

    credenciales_contexto: Credenciales | None = None
    if args.contexto:
        errores = verificar_contexto(
            args.contexto,
            env_dir=args.env_dir,
            region_esperada=args.region_esperada,
            credenciales_sha256_esperado=args.credenciales_sha256,
        )
        if errores:
            for e in errores:
                print(f"CONTEXTO_RECHAZADO {e}")
            return 1
        credenciales_contexto, problemas_credenciales = credenciales_de_contexto(args.contexto)
        if problemas_credenciales:
            for e in problemas_credenciales:
                print(f"CONTEXTO_RECHAZADO {e}")
            return 1
        if args.huella_credenciales:
            if credenciales_contexto is None:
                print("CREDENCIALES_SIN_LISTA: el contexto no declara credenciales")
                return 1
            print(
                "CREDENCIALES_HUELLA "
                f"n={credenciales_contexto.cantidad} sha256={credenciales_contexto.sha256}"
            )
            return 0
        print(f"CONTEXTO_OK base={args.contexto[0].name} release={args.contexto[1].name}")
        if credenciales_contexto is not None:
            print(f"CREDENCIALES_ESTRUCTURA_OK n={credenciales_contexto.cantidad}")
        # Preflight puro: valido y sin plan todavia no es un error.
        if not args.productivo and not args.plan:
            return 0

    try:
        permisos_acciones, permisos_atributos = _parsear_permisos(args.permitir)
    except ValueError as ex:
        print(f"PERMISO_MALFORMADO {ex}")
        return 2

    if args.productivo:
        if args.plan:
            print("PRODUCTIVO_CON_PLAN_EXTERNO: en modo productivo el JSON no se acepta de fuera")
            return 2
        if not args.tfplan or not args.sha_autorizado:
            print("PRODUCTIVO_INCOMPLETO: exige --tfplan, --sha-autorizado y --env-dir")
            return 2
        if not args.tfplan.is_file():
            print(f"TFPLAN_NO_EXISTE {args.tfplan}")
            return 2
        real = _sha256(args.tfplan)
        if real != args.sha_autorizado.strip().upper():
            print(f"TFPLAN_SHA_DISTINTO real={real[:16]}... esperado={args.sha_autorizado[:16]}...")
            return 1
        print(f"TFPLAN_SHA_OK {real[:16]}...")
        if not args.env_dir:
            print("PRODUCTIVO_SIN_ENV_DIR: `terraform show` se ejecuta en el entorno Terraform inicializado")
            return 2
        try:
            datos = mostrar_plan_json(args.tfplan, args.env_dir)
        except Exception as ex:  # noqa: BLE001
            print(f"SHOW_JSON_FALLO {type(ex).__name__}")
            return 2
        print("PLAN_JSON_PROPIO_OK (generado por terraform show sobre el plan autorizado)")
    else:
        if not args.plan:
            p.error("se requiere --productivo o --plan")
        if not args.plan.is_file():
            print(f"PLAN_NO_EXISTE {args.plan}")
            return 2
        try:
            datos = json.loads(args.plan.read_text(encoding="utf-8"))
        except Exception as ex:  # noqa: BLE001
            print(f"PLAN_ILEGIBLE {type(ex).__name__}")
            return 2

    errores = verificar_plan(
        datos,
        permisos_acciones=permisos_acciones,
        permisos_atributos=permisos_atributos,
        waf_categorias=set(args.permitir_waf_cambio),
        max_creates=args.max_creates,
        credenciales_contexto=credenciales_contexto,
        credenciales_sha256_esperado=args.credenciales_sha256,
    )
    if errores:
        for e in errores:
            print(f"PLAN_RECHAZADO {e}")
        return 1

    print(f"PLAN_ACEPTADO {_resumen(datos)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
