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
# Contexto
# ---------------------------------------------------------------------------
def _leer(ruta: Path) -> str:
    return ruta.read_text(encoding="utf-8", errors="replace")


def verificar_contexto(
    var_files: list[Path],
    *,
    env_dir: Path | None = None,
    region_esperada: str | None = None,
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

    # Fase D: si la base vacia el singular, la lista del release es obligatoria.
    # Esto NO relaja la prohibicion de redefinir la base: el release sigue sin
    # poder declarar `redis_password_aplicacion`; solo aporta la lista.
    singular_vacio = bool(
        re.search(r'^\s*redis_password_aplicacion\s*=\s*""\s*$', texto_base, re.MULTILINE)
    )
    if singular_vacio:
        m = re.search(
            r"^\s*redis_passwords_aplicacion\s*=\s*\[(.*?)\]\s*$",
            texto_release,
            re.MULTILINE | re.DOTALL,
        )
        if not m:
            errores.append(
                "BASE_SINGULAR_VACIO_SIN_LISTA: la base vacio redis_password_aplicacion "
                "y el release no declara redis_passwords_aplicacion"
            )
        else:
            items = re.findall(r'"(?:[^"\\]|\\.)*"', m.group(1))
            if not 1 <= len(items) <= 2:
                errores.append(
                    f"BASE_SINGULAR_VACIO_LISTA_INVALIDA: {len(items)} credencial(es); "
                    "se exigen 1 o 2 (limite de ElastiCache)"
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
) -> list[str]:
    permisos_acciones = permisos_acciones or {}
    permisos_atributos = permisos_atributos or {}
    waf_categorias = waf_categorias or set()

    errores, cambios = _validar_estructura(plan)
    if errores:
        return errores
    if not cambios:
        return []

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
    p.add_argument("--max-creates", type=int, default=0)
    args = p.parse_args(argv)

    if args.contexto:
        errores = verificar_contexto(args.contexto, env_dir=args.env_dir, region_esperada=args.region_esperada)
        if errores:
            for e in errores:
                print(f"CONTEXTO_RECHAZADO {e}")
            return 1
        print(f"CONTEXTO_OK base={args.contexto[0].name} release={args.contexto[1].name}")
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
    )
    if errores:
        for e in errores:
            print(f"PLAN_RECHAZADO {e}")
        return 1

    print(f"PLAN_ACEPTADO {_resumen(datos)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
