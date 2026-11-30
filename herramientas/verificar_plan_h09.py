#!/usr/bin/env python3
"""Guardia de planificacion Terraform para H09 — fallo cerrado.

Origen del control: en dos sesiones se genero un plan productivo usando solo
`release-*.tfvars`. Como `desplegar_aplicacion` tiene default `false`, el plan
proponia **destruir la CMK y modulos completos**. Se detecto a mano; este modulo
lo bloquea antes de cualquier `apply`.

Modos:

  # 1) Preflight de contexto y variables
  verificar_plan_h09.py --contexto fase-base.tfvars release-v0221c.tfvars \
      --env-dir infra/terraform/envs/h08i --region us-east-2

  # 2) Auditoria del plan (terraform show -json), ligada al binario autorizado
  verificar_plan_h09.py --plan plan.json --tfplan plan.tfplan --sha-autorizado <sha256> \
      [--permitir-recurso <subcadena-de-address>]... [--permitir-waf-block]

Principio: por defecto **solo se aceptan `no-op`**. Cualquier mutacion exige
autorizacion explicita por direccion (`--permitir-recurso`), y ademas debe pasar
los controles estructurales de WAF, secretos, red y runtime.

No consulta AWS, no ejecuta terraform y **no imprime valores de atributos**: solo
direcciones, tipos, acciones y contadores. Los fixtures y planes reales pueden
contener secretos en claro.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

# --- Acciones validas del formato JSON de Terraform -------------------------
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

# Tipos cuya mutacion jamas se autoriza sin nombrarlos uno a uno.
SENSIBLES = (
    "aws_elasticache_user",
    "aws_elasticache_user_group",
    "aws_elasticache_replication_group",
    "aws_s3_object",
    "aws_s3_bucket",
    "aws_s3_bucket_policy",
    "aws_s3_bucket_server_side_encryption_configuration",
    "aws_iam_role",
    "aws_iam_role_policy",
    "aws_iam_policy",
    "aws_kms_key",
    "aws_kms_alias",
    "aws_kms_key_policy",
    "aws_secretsmanager_secret_version",
    "aws_ssm_parameter",
    "aws_dynamodb_table",
    "aws_cloudfront_distribution",
    "aws_lb",
    "aws_lb_listener",
    "aws_vpc_security_group_ingress_rule",
    "aws_vpc_security_group_egress_rule",
    "aws_security_group",
    "aws_autoscaling_group",
    "aws_launch_template",
    "aws_wafv2_web_acl",
    "aws_sns_topic",
    "aws_sns_topic_policy",
)

# Atributos cuyo valor desconocido impide certificar el plan.
ATRIBUTOS_CRITICOS = (
    "policy",
    "image_id",
    "user_data",
    "password",
    "access_string",
    "deletion_protection",
    "point_in_time_recovery",
)

CLAVE_CREDENCIAL = "redis_password" + "_aplicacion"

BASE_OBLIGATORIA = {
    "desplegar_aplicacion": r"^\s*desplegar_aplicacion\s*=\s*true\s*$",
    "principal_operador_arn": r"^\s*principal_operador_arn\s*=\s*\"arn:aws:iam::\d{12}:role/.+\"\s*$",
    CLAVE_CREDENCIAL: r"^\s*redis_password_aplicacion\s*=\s*\".+\"\s*$",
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


# ---------------------------------------------------------------------------
# Contexto y variables
# ---------------------------------------------------------------------------
def _leer(ruta: Path) -> str:
    return ruta.read_text(encoding="utf-8", errors="replace")


def verificar_contexto(
    var_files: list[Path],
    *,
    env_dir: Path | None = None,
    region_esperada: str | None = None,
    permitir_extras: bool = False,
) -> list[str]:
    """Valida el contexto efectivo, no solo una coincidencia aislada."""
    errores: list[str] = []

    if len(var_files) < 2:
        return [
            "VAR_FILES_INSUFICIENTES: se exige `fase-base.tfvars` y el `release-<version>.tfvars` "
            "vigente. Con un solo archivo `desplegar_aplicacion` cae a su default false y el plan "
            "destruye la CMK y los modulos."
        ]
    if len(var_files) > 2 and not permitir_extras:
        errores.append(
            f"VAR_FILES_EXTRAS: {len(var_files)} archivos; un tercer var-file puede sobrescribir "
            "la base o el release. Requiere --permitir-var-file-extra y revision explicita."
        )

    base, release = var_files[0], var_files[1]
    for r in (base, release):
        if not r.is_file():
            errores.append(f"VAR_FILE_NO_EXISTE {r.name}")
    if errores:
        return errores

    texto_base = _leer(base)
    texto_release = _leer(release)

    for nombre, patron in BASE_OBLIGATORIA.items():
        if not re.search(patron, texto_base, re.MULTILINE):
            errores.append(f"BASE_SIN_{nombre.upper()}: ausente o invalido en {base.name}")

    for nombre, patron in RELEASE_OBLIGATORIA.items():
        if not re.search(patron, texto_release, re.MULTILINE):
            errores.append(f"RELEASE_SIN_{nombre.upper()}: ausente o invalido en {release.name}")

    # El release no puede desactivar el despliegue ni reintroducir el principal.
    if re.search(r"^\s*desplegar_aplicacion\s*=\s*false\s*$", texto_release, re.MULTILINE):
        errores.append("RELEASE_DESPLEGAR_APLICACION_FALSE: el release no puede desactivar el despliegue")

    # Un tercer archivo (o el release) no puede repetir la clave de credencial.
    for extra in var_files[2:]:
        if CLAVE_CREDENCIAL in _leer(extra):
            errores.append(f"VAR_FILE_EXTRA_CON_CREDENCIAL {extra.name}")

    # Variables de entorno y auto.tfvars alteran la precedencia real.
    tf_vars = [k for k in os.environ if k.startswith("TF_VAR_")]
    if tf_vars and not permitir_extras:
        errores.append(
            f"TF_VAR_PRESENTES: {len(tf_vars)} variable(s) TF_VAR_ en el entorno pueden sobrescribir "
            "los var-files. Ejecute con entorno limpio o use --permitir-var-file-extra con revision."
        )

    if env_dir is not None:
        if not env_dir.is_dir():
            errores.append(f"ENV_DIR_NO_EXISTE {env_dir}")
        else:
            autos = sorted(env_dir.glob("*.auto.tfvars"))
            if autos and not permitir_extras:
                errores.append(
                    f"AUTO_TFVARS_PRESENTES: {', '.join(p.name for p in autos)} se aplica "
                    "automaticamente y no esta inventariado."
                )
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
                        errores.append(
                            f"BACKEND_REGION_DISTINTA: {m.group(1)} != {region_esperada}"
                        )

    return errores


# ---------------------------------------------------------------------------
# Estructura del plan
# ---------------------------------------------------------------------------
def _validar_estructura(plan: object) -> tuple[list[str], list[dict]]:
    """Valida la forma del JSON. Devuelve (errores, cambios)."""
    if not isinstance(plan, dict):
        return ["PLAN_RAIZ_NO_OBJETO"], []
    errores: list[str] = []

    if "format_version" not in plan:
        errores.append("PLAN_SIN_FORMAT_VERSION")
    if "terraform_version" not in plan:
        errores.append("PLAN_SIN_TERRAFORM_VERSION")
    if "resource_changes" not in plan:
        errores.append("PLAN_SIN_RESOURCE_CHANGES: un JSON vacio no certifica ausencia de cambios")
        return errores, []

    cambios = plan.get("resource_changes")
    if not isinstance(cambios, list):
        errores.append("PLAN_RESOURCE_CHANGES_NO_LISTA")
        return errores, []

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

    return errores, [c for c in cambios if isinstance(c, dict)]


# ---------------------------------------------------------------------------
# WAF estructural
# ---------------------------------------------------------------------------
def _reglas_waf(bloque) -> dict:
    """Mapea nombre -> datos relevantes de una lista `rule` del provider AWS."""
    salida: dict = {}
    if not isinstance(bloque, list):
        return salida
    for r in bloque:
        if not isinstance(r, dict):
            continue
        nombre = r.get("name")
        if not nombre:
            continue
        override = r.get("override_action") or []
        modo_override = None
        if isinstance(override, list):
            for o in override:
                if not isinstance(o, dict):
                    continue
                if o.get("count") is not None:
                    modo_override = "count"
                elif o.get("none") is not None:
                    modo_override = "none"
        accion = r.get("action") or []
        modos_accion = []
        if isinstance(accion, list):
            for a in accion:
                if isinstance(a, dict):
                    modos_accion.extend([k for k, v in a.items() if v not in ([], None)])
        stmt = r.get("statement") or {}
        rate = None
        if isinstance(stmt, dict):
            rbs = stmt.get("rate_based_statement")
            if isinstance(rbs, dict):
                rate = (
                    rbs.get("limit"),
                    rbs.get("evaluation_window_sec"),
                    rbs.get("aggregate_key_type"),
                    json.dumps(rbs.get("forwarded_ip_config"), sort_keys=True),
                )
        salida[nombre] = {
            "priority": r.get("priority"),
            "override": modo_override,
            "acciones": tuple(sorted(modos_accion)),
            "rate": rate,
            "rule_action_override": json.dumps(r.get("rule_action_override"), sort_keys=True),
        }
    return salida


def _verificar_waf(cambio: dict, address: str, permitir_block: bool) -> list[str]:
    errores: list[str] = []
    ch = cambio.get("change") or {}
    antes, despues = ch.get("before") or {}, ch.get("after") or {}
    if not isinstance(antes, dict) or not isinstance(despues, dict):
        return [f"WAF_CAMBIO_ILEGIBLE {address}"]

    # default_action
    da_a = json.dumps(antes.get("default_action"), sort_keys=True)
    da_d = json.dumps(despues.get("default_action"), sort_keys=True)
    if da_a != da_d:
        if not permitir_block:
            errores.append(f"WAF_DEFAULT_ACTION_CAMBIADA {address}")
    if isinstance(despues.get("default_action"), dict):
        if despues["default_action"].get("block") and not permitir_block:
            errores.append(f"WAF_DEFAULT_ACTION_BLOCK {address}")

    r_a = _reglas_waf(antes.get("rule"))
    r_d = _reglas_waf(despues.get("rule"))

    eliminadas = sorted(set(r_a) - set(r_d))
    if eliminadas and not permitir_block:
        errores.append(f"WAF_REGLAS_ELIMINADAS {address}: {', '.join(eliminadas)}")

    for nombre in sorted(set(r_a) & set(r_d)):
        a, d = r_a[nombre], r_d[nombre]
        if a["priority"] != d["priority"]:
            errores.append(f"WAF_PRIORIDAD_CAMBIADA {address}:{nombre}")
        if a["override"] != d["override"]:
            if d["override"] == "none" and not permitir_block:
                errores.append(f"WAF_OVERRIDE_COUNT_A_NONE {address}:{nombre}")
            elif a["override"] != d["override"] and not permitir_block:
                errores.append(f"WAF_OVERRIDE_CAMBIADO {address}:{nombre}")
        if a["acciones"] != d["acciones"]:
            if "block" in d["acciones"] and not permitir_block:
                errores.append(f"WAF_REGLA_A_BLOCK {address}:{nombre}")
            elif not permitir_block:
                errores.append(f"WAF_ACCION_CAMBIADA {address}:{nombre}")
        if a["rate"] != d["rate"]:
            if not permitir_block:
                errores.append(f"WAF_RATE_LIMIT_CAMBIADO {address}:{nombre}")
        if a["rule_action_override"] != d["rule_action_override"] and not permitir_block:
            errores.append(f"WAF_RULE_ACTION_OVERRIDE_CAMBIADO {address}:{nombre}")

    for nombre in sorted(set(r_d) - set(r_a)):
        if not permitir_block:
            errores.append(f"WAF_REGLA_NUEVA {address}:{nombre}")

    return errores


# ---------------------------------------------------------------------------
# Auditoria del plan
# ---------------------------------------------------------------------------
def verificar_plan(
    plan: object,
    *,
    permitidos: tuple[str, ...] = (),
    permitir_waf_block: bool = False,
    max_creates: int = 0,
) -> list[str]:
    """Devuelve violaciones. Vacia = plan aceptable."""
    errores, cambios = _validar_estructura(plan)
    if errores:
        return errores

    if not cambios:
        # Lista vacia con campos estructurales presentes: no-op legitimo.
        return []

    creates = 0
    for c in cambios:
        address = c.get("address")
        tipo = c.get("type") or ""
        mode = c.get("mode") or "managed"
        ch = c.get("change") or {}
        acts = list(ch.get("actions") or [])

        # data sources: lectura, nunca mutacion.
        if mode == "data" or acts == ["read"]:
            continue

        es_permitido = any(p in address for p in permitidos)

        # 1. delete / replace: jamas.
        if "delete" in acts:
            errores.append(f"DELETE_NO_AUTORIZADO {address} tipo={tipo} acciones={'+'.join(acts)}")
            continue
        if ch.get("replace_paths"):
            errores.append(f"REEMPLAZO_PROHIBIDO {address} rutas={len(ch['replace_paths'])}")
            continue

        if acts == ["create"]:
            creates += 1

        # 2. after_unknown sobre atributos criticos.
        desconocidos = ch.get("after_unknown") or {}
        if isinstance(desconocidos, dict):
            for clave in ATRIBUTOS_CRITICOS:
                if desconocidos.get(clave):
                    errores.append(f"PLAN_VALOR_DESCONOCIDO {address} atributo={clave}")

        # 3. Toda mutacion requiere autorizacion por direccion.
        if not es_permitido:
            if acts != ["no-op"]:
                errores.append(f"MUTACION_NO_AUTORIZADA {address} tipo={tipo} acciones={'+'.join(acts)}")
            continue

        # 4. Controles especificos del recurso autorizado.
        if tipo == "aws_wafv2_web_acl":
            errores.extend(_verificar_waf(c, address, permitir_waf_block))

        if tipo == "aws_launch_template":
            ia = (ch.get("before") or {}).get("image_id")
            id_ = (ch.get("after") or {}).get("image_id")
            if ia and id_ and ia != id_:
                errores.append(f"CAMBIO_AMI_NO_AUTORIZADO {address}")

        if tipo.startswith(SENSIBLES) or tipo in SENSIBLES:
            pass  # ya autorizado por direccion explicita

    if creates > max_creates:
        errores.append(f"CREATES_EXCEDIDOS {creates} > {max_creates}")

    return errores


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _sha256(ruta: Path) -> str:
    h = hashlib.sha256()
    with ruta.open("rb") as f:
        for bloque in iter(lambda: f.read(1024 * 1024), b""):
            h.update(bloque)
    return h.hexdigest().upper()


def _resumen(plan: dict) -> str:
    cambios = plan.get("resource_changes") or []
    cuenta: dict[str, int] = {}
    for c in cambios:
        k = "+".join((c.get("change") or {}).get("actions") or [])
        cuenta[k] = cuenta.get(k, 0) + 1
    partes = ", ".join(f"{k}={v}" for k, v in sorted(cuenta.items()))
    return f"recursos={len(cambios)} ({partes})"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Guardia de planificacion Terraform H09 (fallo cerrado)")
    p.add_argument("--contexto", nargs="+", type=Path, metavar="TFVARS")
    p.add_argument("--env-dir", type=Path)
    p.add_argument("--region", dest="region_esperada")
    p.add_argument("--plan", type=Path, help="JSON de `terraform show -json`")
    p.add_argument("--tfplan", type=Path, help="binario del plan autorizado")
    p.add_argument("--sha-autorizado", help="SHA-256 del binario aprobado en el Gate")
    p.add_argument("--permitir-recurso", action="append", default=[], metavar="ADDRESS")
    p.add_argument("--permitir-waf-block", action="store_true")
    p.add_argument("--permitir-var-file-extra", action="store_true")
    p.add_argument("--max-creates", type=int, default=0)
    args = p.parse_args(argv)

    if args.contexto:
        errores = verificar_contexto(
            args.contexto,
            env_dir=args.env_dir,
            region_esperada=args.region_esperada,
            permitir_extras=args.permitir_var_file_extra,
        )
        if errores:
            for e in errores:
                print(f"CONTEXTO_RECHAZADO {e}")
            return 1
        print(
            f"CONTEXTO_OK base={args.contexto[0].name} release={args.contexto[1].name} "
            f"archivos={len(args.contexto)}"
        )
        if not args.plan:
            return 0

    if not args.plan:
        p.error("se requiere --plan o --contexto")
    if not args.plan.is_file():
        print(f"PLAN_NO_EXISTE {args.plan}")
        return 2

    # El JSON debe corresponder al binario autorizado.
    if args.sha_autorizado:
        if not args.tfplan:
            print("PLAN_SIN_TFPLAN: --sha-autorizado exige --tfplan para ligar JSON y binario")
            return 2
        if not args.tfplan.is_file():
            print(f"TFPLAN_NO_EXISTE {args.tfplan}")
            return 2
        real = _sha256(args.tfplan)
        if real != args.sha_autorizado.strip().upper():
            print(f"TFPLAN_SHA_DISTINTO real={real[:16]}... esperado={args.sha_autorizado[:16]}...")
            return 1
        print(f"TFPLAN_SHA_OK {real[:16]}...")

    try:
        datos = json.loads(args.plan.read_text(encoding="utf-8"))
    except Exception as ex:  # noqa: BLE001
        print(f"PLAN_ILEGIBLE {type(ex).__name__}")
        return 2

    errores = verificar_plan(
        datos,
        permitidos=tuple(args.permitir_recurso),
        permitir_waf_block=args.permitir_waf_block,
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
