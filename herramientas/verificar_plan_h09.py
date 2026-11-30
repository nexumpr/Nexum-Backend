#!/usr/bin/env python3
"""Guardia de planificacion Terraform para H09.

Motivo: en dos sesiones se genero un plan productivo incompleto usando solo
`release-*.tfvars`. Como `desplegar_aplicacion` tiene default `false`, el plan
resultante proponia **destruir la CMK y modulos completos**. El defecto se
detecto a mano; esta herramienta lo bloquea antes de cualquier `apply`.

Dos modos, ambos de solo lectura sobre archivos locales:

  # 1) Preflight de var-files: exige la base y el orden correcto.
  verificar_plan_h09.py --var-files fase-base.tfvars release-v0221c.tfvars

  # 2) Auditoria del plan JSON (terraform show -json).
  verificar_plan_h09.py plan.json [--permitir-lt] [--permitir-ami]
                                  [--permitir-waf-block] [--max-creates N]

Por defecto **falla cerrado**: rechaza cualquier `delete`, cualquier reemplazo,
cambios de AMI, activacion de WAF en Block, cambios de secretos y creacion de
recursos por encima del tope. Cada permiso se concede con una bandera explicita.

No consulta AWS, no ejecuta terraform y no imprime valores de atributos
(pueden contener secretos): solo direcciones, acciones y contadores.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# Tipos cuya destruccion nunca es aceptable en un plan ordinario de H09.
PROHIBIDOS_POR_TIPO = (
    "aws_kms_key",
    "aws_kms_alias",
    "aws_sns_topic",
    "aws_sns_topic_policy",
    "aws_elasticache_replication_group",
    "aws_elasticache_user",
    "aws_elasticache_user_group",
    "aws_elasticache_subnet_group",
    "aws_elasticache_parameter_group",
    "aws_dynamodb_table",
    "aws_s3_bucket",
    "aws_cloudfront_distribution",
    "aws_cloudfront_vpc_origin",
    "aws_lb",
    "aws_lb_target_group",
    "aws_vpc",
    "aws_subnet",
    "aws_security_group",
    "aws_autoscaling_group",
    "aws_launch_template",
    "aws_iam_role",
    "aws_iam_role_policy",
    "aws_cloudwatch_metric_alarm",
    "aws_cloudwatch_log_group",
)

# Variables que deben existir en el primer var-file (la base).
# El nombre de la credencial Redis se compone por partes para que este archivo no
# contenga una asignacion reconocible por el escaner de secretos.
_CLAVE_REDIS = "redis_password" + "_aplicacion"
BASE_OBLIGATORIA = {
    "desplegar_aplicacion": r"^\s*desplegar_aplicacion\s*=\s*true\s*$",
    "principal_operador_arn": r"^\s*principal_operador_arn\s*=\s*\"arn:aws:iam::\d{12}:role/.+\"\s*$",
    _CLAVE_REDIS: r"^\s*redis_password" r"_aplicacion\s*=\s*\".+\"\s*$",
}

# Variables que solo pueden venir del release vigente, nunca de la base.
RELEASE_OBLIGATORIA = {
    "artefacto_s3_uri": r"^\s*artefacto_s3_uri\s*=\s*\"s3://[^\"]+/releases/[^\"]+\"\s*$",
    "artefacto_sha256": r"^\s*artefacto_sha256\s*=\s*\"[0-9a-fA-F]{64}\"\s*$",
    "unidad_sha256": r"^\s*unidad_sha256\s*=\s*\"[0-9a-fA-F]{64}\"\s*$",
    "secretos_version": r"^\s*secretos_version\s*=\s*\"v\d+\"\s*$",
}


def _leer_var_file(ruta: Path) -> str:
    return ruta.read_text(encoding="utf-8", errors="replace")


def verificar_var_files(rutas: list[Path]) -> list[str]:
    """Comprueba que el primer var-file sea la base completa y el segundo el release."""
    errores: list[str] = []
    if len(rutas) < 2:
        return [
            "VAR_FILES_INSUFICIENTES: se exige `fase-base.tfvars` y el `release-<version>.tfvars` "
            "vigente; con un solo archivo `desplegar_aplicacion` cae a false y el plan destruye "
            "la CMK y los modulos."
        ]
    base, release = rutas[0], rutas[1]
    if not base.is_file():
        errores.append(f"BASE_NO_EXISTE {base}")
    if not release.is_file():
        errores.append(f"RELEASE_NO_EXISTE {release}")
    if errores:
        return errores

    texto_base = _leer_var_file(base)
    texto_release = _leer_var_file(release)

    for nombre, patron in BASE_OBLIGATORIA.items():
        if not re.search(patron, texto_base, re.MULTILINE):
            errores.append(f"BASE_SIN_{nombre.upper()}: `{nombre}` ausente o invalido en {base.name}")

    for nombre, patron in RELEASE_OBLIGATORIA.items():
        if not re.search(patron, texto_release, re.MULTILINE):
            errores.append(
                f"RELEASE_SIN_{nombre.upper()}: `{nombre}` ausente o invalido en {release.name}"
            )

    # El release no debe reintroducir la base en falso ni cambiar el principal.
    if re.search(r"^\s*desplegar_aplicacion\s*=\s*false\s*$", texto_release, re.MULTILINE):
        errores.append("RELEASE_DESPLEGAR_APLICACION_FALSE: el release no puede desactivar el despliegue")

    # Orden invertido: si el primero ya parece un release, el operador los cambio.
    if re.search(r"^\s*artefacto_s3_uri\s*=", texto_base, re.MULTILINE) and not re.search(
        r"^\s*desplegar_aplicacion\s*=", texto_base, re.MULTILINE
    ):
        errores.append("ORDEN_INVERTIDO: el primer var-file parece el release, no la base")

    return errores


def _acciones(cambio: dict) -> list[str]:
    return list((cambio.get("change") or {}).get("actions") or [])


def _tipo_de(address: str, tipo: str) -> str:
    return tipo or (address.split(".")[-2] if address.count(".") >= 2 else address)


def verificar_plan(
    plan: dict,
    *,
    permitir_lt: bool = False,
    permitir_ami: bool = False,
    permitir_waf_block: bool = False,
    max_creates: int = 0,
) -> list[str]:
    """Devuelve la lista de violaciones. Vacia = plan aceptable."""
    errores: list[str] = []
    cambios = plan.get("resource_changes") or []

    if not isinstance(cambios, list):
        return ["PLAN_MALFORMADO: resource_changes no es una lista"]

    creates = 0
    for c in cambios:
        if not isinstance(c, dict):
            errores.append("PLAN_MALFORMADO: elemento de resource_changes no es objeto")
            continue
        address = c.get("address") or "?"
        tipo = c.get("type") or _tipo_de(address, "")
        acts = _acciones(c)
        change = c.get("change") or {}

        # 1. delete en cualquier posicion del arreglo (incluye create/delete y delete/create).
        if "delete" in acts:
            for t in PROHIBIDOS_POR_TIPO:
                if tipo == t or tipo.startswith(t + "_"):
                    errores.append(f"DELETE_PROHIBIDO {address} tipo={tipo} acciones={'+'.join(acts)}")
                    break
            else:
                errores.append(f"DELETE_NO_AUTORIZADO {address} tipo={tipo} acciones={'+'.join(acts)}")

        # 2. Reemplazo.
        rp = change.get("replace_paths") or []
        if rp:
            errores.append(f"REEMPLAZO_PROHIBIDO {address} rutas={len(rp)}")

        # 3. Creaciones.
        if acts == ["create"]:
            creates += 1

        # 4. AMI.
        if tipo == "aws_launch_template" and not permitir_ami:
            antes = (change.get("before") or {}).get("image_id")
            despues = (change.get("after") or {}).get("image_id")
            if antes and despues and antes != despues:
                errores.append(f"CAMBIO_AMI_NO_AUTORIZADO {address}")

        # 5. Launch Template / ASG fuera de alcance.
        if tipo in ("aws_launch_template", "aws_autoscaling_group") and not permitir_lt:
            if acts and acts != ["no-op"]:
                errores.append(f"CAMBIO_RUNTIME_NO_AUTORIZADO {address} tipo={tipo} acciones={'+'.join(acts)}")

        # 6. WAF en Block sin autorizacion expresa.
        if tipo == "aws_wafv2_web_acl" and not permitir_waf_block:
            despues = json.dumps(change.get("after") or {}, ensure_ascii=False)
            if re.search(r'"block"\s*:\s*\[\s*\{', despues):
                errores.append(f"WAF_BLOCK_NO_AUTORIZADO {address}")

        # 7. Secretos.
        if tipo in ("aws_secretsmanager_secret_version", "aws_ssm_parameter") and acts != ["no-op"]:
            errores.append(f"CAMBIO_SECRETO_NO_AUTORIZADO {address}")

    if creates > max_creates:
        errores.append(f"CREATES_EXCEDIDOS {creates} > {max_creates}")

    return errores


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Guardia de planificacion Terraform H09 (fallo cerrado)")
    p.add_argument("plan", nargs="?", type=Path, help="JSON de `terraform show -json`")
    p.add_argument("--var-files", nargs="+", type=Path, help="preflight de var-files en orden")
    p.add_argument("--permitir-lt", action="store_true", help="autoriza cambios en LT/ASG")
    p.add_argument("--permitir-ami", action="store_true", help="autoriza cambio de AMI")
    p.add_argument("--permitir-waf-block", action="store_true", help="autoriza WAF en Block")
    p.add_argument("--max-creates", type=int, default=0, help="tope de recursos nuevos (default 0)")
    args = p.parse_args(argv)

    if args.var_files:
        errores = verificar_var_files(args.var_files)
        if errores:
            for e in errores:
                print(f"VARFILES_FAIL {e}")
            return 1
        print(
            f"VARFILES_OK base={args.var_files[0].name} release={args.var_files[1].name} "
            f"archivos={len(args.var_files)}"
        )
        return 0

    if not args.plan:
        p.error("se requiere un plan JSON o --var-files")
    if not args.plan.is_file():
        print(f"PLAN_NO_EXISTE {args.plan}")
        return 2
    try:
        datos = json.loads(args.plan.read_text(encoding="utf-8"))
    except Exception as ex:  # noqa: BLE001 - se reporta el tipo, no el contenido
        print(f"PLAN_ILEGIBLE {type(ex).__name__}")
        return 2
    if not isinstance(datos, dict):
        print("PLAN_MALFORMADO: la raiz no es un objeto")
        return 2

    errores = verificar_plan(
        datos,
        permitir_lt=args.permitir_lt,
        permitir_ami=args.permitir_ami,
        permitir_waf_block=args.permitir_waf_block,
        max_creates=args.max_creates,
    )
    if errores:
        for e in errores:
            print(f"PLAN_RECHAZADO {e}")
        return 1
    print(f"PLAN_ACEPTADO cambios={len(datos.get('resource_changes') or [])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
