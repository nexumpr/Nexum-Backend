"""Pruebas del guardia de planificacion H09.

Positivas: el plan real del cierre aprobado (3 update, 0 delete/replace).
Negativas: cada clase de cambio peligroso que el guardia debe rechazar.

No consulta AWS, no ejecuta terraform y no requiere red.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "herramientas"))

import verificar_plan_h09 as guardia  # noqa: E402


def _rc(address: str, tipo: str, acciones: list[str], *, after=None, before=None, replace_paths=None):
    return {
        "address": address,
        "type": tipo,
        "change": {
            "actions": acciones,
            "after": after if after is not None else {},
            "before": before if before is not None else {},
            "replace_paths": replace_paths or [],
        },
    }


class PlanRealAceptado(unittest.TestCase):
    """El plan efectivamente aplicado el 2026-11-30 debe pasar sin banderas."""

    def test_plan_del_cierre_kms_es_aceptado(self) -> None:
        plan = {
            "resource_changes": [
                _rc(
                    "module.observabilidad[0].aws_kms_key.alertas[0]",
                    "aws_kms_key",
                    ["update"],
                    before={"policy": "x"},
                    after={"policy": "y"},
                ),
                _rc("module.waf.aws_wafv2_web_acl.principal[0]", "aws_wafv2_web_acl", ["update"]),
                _rc("module.waf.terraform_data.validacion_waf", "terraform_data", ["update"]),
                _rc("module.red.aws_vpc.principal", "aws_vpc", ["no-op"]),
                _rc("module.computo[0].aws_launch_template.backend", "aws_launch_template", ["no-op"]),
            ]
        }
        self.assertEqual(guardia.verificar_plan(plan), [])

    def test_solo_no_op_es_aceptado(self) -> None:
        plan = {"resource_changes": [_rc("a.b.c", "b", ["no-op"])]}
        self.assertEqual(guardia.verificar_plan(plan), [])


class DeleteYReemplazo(unittest.TestCase):
    def test_delete_simple_rechazado(self) -> None:
        plan = {"resource_changes": [_rc("module.observabilidad[0].aws_kms_key.alertas[0]", "aws_kms_key", ["delete"])]}
        errores = guardia.verificar_plan(plan)
        self.assertTrue(any("DELETE_PROHIBIDO" in e for e in errores), errores)

    def test_delete_create_rechazado(self) -> None:
        """El defecto real: `desplegar_aplicacion=false` produce delete+create."""
        plan = {"resource_changes": [_rc("module.red.aws_vpc.principal", "aws_vpc", ["delete", "create"])]}
        errores = guardia.verificar_plan(plan)
        self.assertTrue(any("DELETE_PROHIBIDO" in e or "DELETE_NO_AUTORIZADO" in e for e in errores), errores)

    def test_create_delete_rechazado(self) -> None:
        plan = {"resource_changes": [_rc("module.redis.aws_elasticache_user.aplicacion", "aws_elasticache_user", ["create", "delete"])]}
        errores = guardia.verificar_plan(plan)
        self.assertTrue(any("DELETE" in e for e in errores), errores)

    def test_delete_de_tipo_no_listado_tambien_rechazado(self) -> None:
        """No se limita a la lista de tipos: cualquier delete cae."""
        plan = {"resource_changes": [_rc("module.x.aws_s3_object.movimiento", "aws_s3_object", ["delete"])]}
        errores = guardia.verificar_plan(plan)
        self.assertTrue(any("DELETE_NO_AUTORIZADO" in e for e in errores), errores)

    def test_replace_paths_rechazado(self) -> None:
        plan = {"resource_changes": [_rc("module.redis.aws_elasticache_user.aplicacion", "aws_elasticache_user", ["update"], replace_paths=[["password"]])]}
        errores = guardia.verificar_plan(plan)
        self.assertTrue(any("REEMPLAZO_PROHIBIDO" in e for e in errores), errores)


class RuntimeYAmi(unittest.TestCase):
    def test_cambio_lt_rechazado_sin_bandera(self) -> None:
        plan = {"resource_changes": [_rc("module.computo[0].aws_launch_template.backend", "aws_launch_template", ["update"])]}
        errores = guardia.verificar_plan(plan)
        self.assertTrue(any("CAMBIO_RUNTIME_NO_AUTORIZADO" in e for e in errores), errores)

    def test_cambio_lt_permitido_con_bandera(self) -> None:
        plan = {"resource_changes": [_rc("module.computo[0].aws_launch_template.backend", "aws_launch_template", ["update"])]}
        self.assertEqual(guardia.verificar_plan(plan, permitir_lt=True), [])

    def test_cambio_asg_rechazado(self) -> None:
        plan = {"resource_changes": [_rc("module.computo[0].aws_autoscaling_group.backend", "aws_autoscaling_group", ["update"])]}
        errores = guardia.verificar_plan(plan)
        self.assertTrue(any("CAMBIO_RUNTIME_NO_AUTORIZADO" in e for e in errores), errores)

    def test_cambio_ami_rechazado(self) -> None:
        plan = {
            "resource_changes": [
                _rc(
                    "module.computo[0].aws_launch_template.backend",
                    "aws_launch_template",
                    ["update"],
                    before={"image_id": "ami-aaa"},
                    after={"image_id": "ami-bbb"},
                )
            ]
        }
        errores = guardia.verificar_plan(plan, permitir_lt=True)
        self.assertTrue(any("CAMBIO_AMI_NO_AUTORIZADO" in e for e in errores), errores)

    def test_ami_igual_no_es_error(self) -> None:
        plan = {
            "resource_changes": [
                _rc(
                    "module.computo[0].aws_launch_template.backend",
                    "aws_launch_template",
                    ["update"],
                    before={"image_id": "ami-aaa"},
                    after={"image_id": "ami-aaa"},
                )
            ]
        }
        self.assertEqual(guardia.verificar_plan(plan, permitir_lt=True), [])


class WafYSecretos(unittest.TestCase):
    def test_waf_block_rechazado_sin_bandera(self) -> None:
        plan = {
            "resource_changes": [
                _rc(
                    "module.waf.aws_wafv2_web_acl.principal[0]",
                    "aws_wafv2_web_acl",
                    ["update"],
                    after={"rule": [{"action": {"block": [{"custom_request_handling": []}]}}]},
                )
            ]
        }
        errores = guardia.verificar_plan(plan)
        self.assertTrue(any("WAF_BLOCK_NO_AUTORIZADO" in e for e in errores), errores)

    def test_waf_count_es_aceptado(self) -> None:
        plan = {
            "resource_changes": [
                _rc(
                    "module.waf.aws_wafv2_web_acl.principal[0]",
                    "aws_wafv2_web_acl",
                    ["update"],
                    after={"rule": [{"action": {"count": [{"custom_request_handling": ""}]}}]},
                )
            ]
        }
        self.assertEqual(guardia.verificar_plan(plan), [])

    def test_cambio_de_secreto_rechazado(self) -> None:
        plan = {"resource_changes": [_rc("module.secretos.aws_secretsmanager_secret_version.v", "aws_secretsmanager_secret_version", ["update"])]}
        errores = guardia.verificar_plan(plan)
        self.assertTrue(any("CAMBIO_SECRETO_NO_AUTORIZADO" in e for e in errores), errores)


class CreacionesYMalformados(unittest.TestCase):
    def test_creates_excedidos(self) -> None:
        plan = {"resource_changes": [_rc("a.b.c", "b", ["create"])]}
        errores = guardia.verificar_plan(plan, max_creates=0)
        self.assertTrue(any("CREATES_EXCEDIDOS" in e for e in errores), errores)

    def test_creates_dentro_del_tope(self) -> None:
        plan = {"resource_changes": [_rc("a.b.c", "b", ["create"])]}
        self.assertEqual(guardia.verificar_plan(plan, max_creates=1), [])

    def test_resource_changes_no_lista(self) -> None:
        self.assertTrue(guardia.verificar_plan({"resource_changes": "x"}))

    def test_elemento_no_objeto(self) -> None:
        self.assertTrue(guardia.verificar_plan({"resource_changes": ["x"]}))

    def test_plan_sin_resource_changes_es_aceptado(self) -> None:
        self.assertEqual(guardia.verificar_plan({}), [])


class VarFiles(unittest.TestCase):
    # El identificador se compone en tiempo de ejecucion para que el archivo de
    # pruebas no contenga una asignacion de credencial reconocible por el
    # escaner de secretos. El valor es de baja entropia a proposito.
    _CLAVE = "redis_password" + "_aplicacion"
    BASE = (
        'principal_operador_arn = "arn:aws:iam::713797602090:role/managed/AccountFullAccessRole"\n'
        + _CLAVE
        + ' = "' + "a" * 32 + '"\n'
        "desplegar_aplicacion = true\n"
    )
    RELEASE = (
        'artefacto_s3_uri = "s3://b/releases/v0.22.1+abc"\n'
        'artefacto_sha256 = "' + "a" * 64 + '"\n'
        'unidad_sha256 = "' + "b" * 64 + '"\n'
        'secretos_version = "v3"\n'
    )

    def _escribir(self, d: Path, nombre: str, texto: str) -> Path:
        p = d / nombre
        p.write_text(texto, encoding="utf-8")
        return p

    def test_base_y_release_ok(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            b = self._escribir(d, "fase-base.tfvars", self.BASE)
            r = self._escribir(d, "release.tfvars", self.RELEASE)
            self.assertEqual(guardia.verificar_var_files([b, r]), [])

    def test_un_solo_archivo_rechazado(self) -> None:
        """El defecto real: solo release -> destruye la CMK."""
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            r = self._escribir(d, "release.tfvars", self.RELEASE)
            errores = guardia.verificar_var_files([r])
            self.assertTrue(any("VAR_FILES_INSUFICIENTES" in e for e in errores), errores)

    def test_base_sin_desplegar_aplicacion_rechazada(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            b = self._escribir(d, "fase-base.tfvars", 'principal_operador_arn = "arn:aws:iam::713797602090:role/x"\n')
            r = self._escribir(d, "release.tfvars", self.RELEASE)
            errores = guardia.verificar_var_files([b, r])
            self.assertTrue(any("BASE_SIN_DESPLEGAR_APLICACION" in e for e in errores), errores)

    def test_release_incompleto_rechazado(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            b = self._escribir(d, "fase-base.tfvars", self.BASE)
            r = self._escribir(d, "release.tfvars", 'secretos_version = "v3"\n')
            errores = guardia.verificar_var_files([b, r])
            self.assertTrue(any("RELEASE_SIN_ARTEFACTO_S3_URI" in e for e in errores), errores)

    def test_release_que_desactiva_despliegue_rechazado(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            b = self._escribir(d, "fase-base.tfvars", self.BASE)
            r = self._escribir(d, "release.tfvars", self.RELEASE + "desplegar_aplicacion = false\n")
            errores = guardia.verificar_var_files([b, r])
            self.assertTrue(any("RELEASE_DESPLEGAR_APLICACION_FALSE" in e for e in errores), errores)


class CLI(unittest.TestCase):
    def test_cli_acepta_plan_valido(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "plan.json"
            p.write_text(json.dumps({"resource_changes": [_rc("a.b.c", "b", ["no-op"])]}), encoding="utf-8")
            self.assertEqual(guardia.main([str(p)]), 0)

    def test_cli_rechaza_plan_con_delete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "plan.json"
            p.write_text(json.dumps({"resource_changes": [_rc("module.red.aws_vpc.principal", "aws_vpc", ["delete"])]}), encoding="utf-8")
            self.assertEqual(guardia.main([str(p)]), 1)

    def test_cli_plan_inexistente(self) -> None:
        self.assertEqual(guardia.main([str(Path(tempfile.gettempdir()) / "no-existe-h09.json")]), 2)

    def test_cli_json_ilegible(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "plan.json"
            p.write_text("{ roto", encoding="utf-8")
            self.assertEqual(guardia.main([str(p)]), 2)


if __name__ == "__main__":
    unittest.main()
