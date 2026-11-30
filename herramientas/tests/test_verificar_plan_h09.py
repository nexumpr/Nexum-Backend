"""Pruebas del guardia de planificacion H09 — defectos A a F.

A. Planes vacios o malformados se rechazan.
B. Acciones desconocidas y secuencias invalidas se rechazan.
C. WAF se compara estructuralmente (default_action, override, rate, prioridades).
D. Contexto efectivo: var-files, TF_VAR, auto.tfvars, backend y region.
E. Recursos sensibles solo con autorizacion explicita por direccion.
F. El JSON se liga al binario autorizado por SHA-256.

No consulta AWS ni ejecuta terraform.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "herramientas"))

import verificar_plan_h09 as guardia  # noqa: E402

RAIZ_PLAN = {
    "format_version": "1.2",
    "terraform_version": "1.16.6",
    "resource_changes": [],
}


def plan(*cambios: dict) -> dict:
    p = dict(RAIZ_PLAN)
    p["resource_changes"] = list(cambios)
    return p


def rc(address: str, tipo: str, acciones: list[str], *, after=None, before=None,
       replace_paths=None, mode="managed", after_unknown=None) -> dict:
    return {
        "address": address,
        "type": tipo,
        "mode": mode,
        "change": {
            "actions": acciones,
            "before": before if before is not None else {},
            "after": after if after is not None else {},
            "replace_paths": replace_paths or [],
            "after_unknown": after_unknown or {},
        },
    }


# ---------------------------------------------------------------- A. estructura
class DefectoA_Estructura(unittest.TestCase):
    def test_dict_vacio_rechazado(self) -> None:
        errores = guardia.verificar_plan({})
        self.assertTrue(any("PLAN_SIN_RESOURCE_CHANGES" in e for e in errores), errores)

    def test_raiz_no_objeto_rechazada(self) -> None:
        self.assertIn("PLAN_RAIZ_NO_OBJETO", guardia.verificar_plan([]))

    def test_sin_format_version(self) -> None:
        p = {"terraform_version": "1", "resource_changes": []}
        self.assertTrue(any("PLAN_SIN_FORMAT_VERSION" in e for e in guardia.verificar_plan(p)))

    def test_sin_terraform_version(self) -> None:
        p = {"format_version": "1.2", "resource_changes": []}
        self.assertTrue(any("PLAN_SIN_TERRAFORM_VERSION" in e for e in guardia.verificar_plan(p)))

    def test_resource_changes_no_lista(self) -> None:
        p = dict(RAIZ_PLAN)
        p["resource_changes"] = "x"
        self.assertTrue(any("NO_LISTA" in e for e in guardia.verificar_plan(p)))

    def test_cambio_no_objeto(self) -> None:
        self.assertTrue(any("PLAN_CAMBIO_NO_OBJETO" in e for e in guardia.verificar_plan(plan("x"))))

    def test_recurso_sin_address(self) -> None:
        c = rc("a.b.c", "b", ["no-op"])
        c["address"] = "  "
        self.assertTrue(any("SIN_ADDRESS" in e for e in guardia.verificar_plan(plan(c))))

    def test_address_duplicado(self) -> None:
        c = rc("a.b.c", "b", ["no-op"])
        self.assertTrue(any("DUPLICADO" in e for e in guardia.verificar_plan(plan(c, dict(c)))))

    def test_no_op_legitimo_aceptado(self) -> None:
        self.assertEqual(guardia.verificar_plan(plan(rc("a.b.c", "b", ["no-op"]))), [])

    def test_lista_vacia_con_estructura_aceptada(self) -> None:
        self.assertEqual(guardia.verificar_plan(plan()), [])


# ---------------------------------------------------------------- B. acciones
class DefectoB_Acciones(unittest.TestCase):
    def test_accion_desconocida(self) -> None:
        errores = guardia.verificar_plan(plan(rc("a.b.c", "b", ["frobnicate"])))
        self.assertTrue(any("ACCION_DESCONOCIDA" in e for e in errores), errores)

    def test_acciones_ausentes(self) -> None:
        c = rc("a.b.c", "b", [])
        self.assertTrue(any("ACCIONES_AUSENTES" in e for e in guardia.verificar_plan(plan(c))))

    def test_accion_no_string(self) -> None:
        c = rc("a.b.c", "b", ["no-op"])
        c["change"]["actions"] = [1]
        self.assertTrue(any("ACCION_NO_STRING" in e for e in guardia.verificar_plan(plan(c))))

    def test_delete_simple_rechazado(self) -> None:
        errores = guardia.verificar_plan(plan(rc("m.red.aws_vpc.principal", "aws_vpc", ["delete"])))
        self.assertTrue(any("DELETE_NO_AUTORIZADO" in e for e in errores), errores)

    def test_delete_create_rechazado(self) -> None:
        """El defecto real: desplegar_aplicacion=false produce delete+create."""
        errores = guardia.verificar_plan(plan(rc("m.red.aws_vpc.principal", "aws_vpc", ["delete", "create"])))
        self.assertTrue(any("DELETE_NO_AUTORIZADO" in e for e in errores), errores)

    def test_create_delete_rechazado(self) -> None:
        errores = guardia.verificar_plan(plan(rc("m.redis.aws_elasticache_user.a", "aws_elasticache_user", ["create", "delete"])))
        self.assertTrue(any("DELETE_NO_AUTORIZADO" in e for e in errores), errores)

    def test_delete_aunque_este_autorizado_sigue_rechazado(self) -> None:
        c = rc("m.observabilidad[0].aws_kms_key.alertas[0]", "aws_kms_key", ["delete"])
        errores = guardia.verificar_plan(plan(c), permitidos=("aws_kms_key",))
        self.assertTrue(any("DELETE_NO_AUTORIZADO" in e for e in errores), errores)

    def test_replace_paths_rechazado(self) -> None:
        c = rc("m.redis.aws_elasticache_user.a", "aws_elasticache_user", ["update"], replace_paths=[["password"]])
        errores = guardia.verificar_plan(plan(c), permitidos=("aws_elasticache_user",))
        self.assertTrue(any("REEMPLAZO_PROHIBIDO" in e for e in errores), errores)

    def test_data_source_read_permitido(self) -> None:
        c = rc("data.aws_caller_identity.actual", "aws_caller_identity", ["read"], mode="data")
        self.assertEqual(guardia.verificar_plan(plan(c)), [])

    def test_after_unknown_critico_rechazado(self) -> None:
        c = rc("m.iam.aws_iam_role_policy.runtime", "aws_iam_role_policy", ["update"],
               after_unknown={"policy": True})
        errores = guardia.verificar_plan(plan(c), permitidos=("aws_iam_role_policy",))
        self.assertTrue(any("PLAN_VALOR_DESCONOCIDO" in e for e in errores), errores)


# ---------------------------------------------------------------- C. WAF
class DefectoC_Waf(unittest.TestCase):
    DIR = "m.waf.aws_wafv2_web_acl.principal[0]"

    def _acl(self, *, default_action=None, reglas=None) -> dict:
        return {
            "default_action": default_action or {"allow": [{"custom_request_handling": []}], "block": []},
            "rule": reglas if reglas is not None else [],
        }

    def _regla(self, nombre="rate-limit-ip", *, override=None, accion=None, prioridad=0, limite=2000, ventana=300):
        r = {"name": nombre, "priority": prioridad}
        if override is not None:
            r["override_action"] = [{override: [{}]}]
        if accion is not None:
            r["action"] = [{accion: [{}]}]
        r["statement"] = {"rate_based_statement": {"limit": limite, "evaluation_window_sec": ventana,
                                                   "aggregate_key_type": "IP"}}
        return r

    def _plan(self, antes: dict, despues: dict) -> dict:
        return plan(rc(self.DIR, "aws_wafv2_web_acl", ["update"], before=antes, after=despues))

    def test_sin_cambios_aceptado(self) -> None:
        a = self._acl(reglas=[self._regla()])
        self.assertEqual(guardia.verificar_plan(self._plan(a, a), permitidos=(self.DIR,)), [])

    def test_count_a_none_rechazado(self) -> None:
        a = self._acl(reglas=[self._regla("common", override="count", prioridad=10)])
        d = self._acl(reglas=[self._regla("common", override="none", prioridad=10)])
        errores = guardia.verificar_plan(self._plan(a, d), permitidos=(self.DIR,))
        self.assertTrue(any("WAF_OVERRIDE_COUNT_A_NONE" in e for e in errores), errores)

    def test_regla_a_block_rechazada(self) -> None:
        a = self._acl(reglas=[self._regla("common", override="count", prioridad=10)])
        d = self._acl(reglas=[self._regla("common", accion="block", prioridad=10)])
        errores = guardia.verificar_plan(self._plan(a, d), permitidos=(self.DIR,))
        self.assertTrue(any("WAF" in e for e in errores), errores)

    def test_regla_eliminada_rechazada(self) -> None:
        a = self._acl(reglas=[self._regla("common", override="count", prioridad=10)])
        d = self._acl(reglas=[])
        errores = guardia.verificar_plan(self._plan(a, d), permitidos=(self.DIR,))
        self.assertTrue(any("WAF_REGLAS_ELIMINADAS" in e for e in errores), errores)

    def test_rate_limit_cambiado_rechazado(self) -> None:
        a = self._acl(reglas=[self._regla()])
        d = self._acl(reglas=[self._regla(limite=5000)])
        errores = guardia.verificar_plan(self._plan(a, d), permitidos=(self.DIR,))
        self.assertTrue(any("WAF_RATE_LIMIT_CAMBIADO" in e for e in errores), errores)

    def test_ventana_cambiada_rechazada(self) -> None:
        a = self._acl(reglas=[self._regla()])
        d = self._acl(reglas=[self._regla(ventana=600)])
        errores = guardia.verificar_plan(self._plan(a, d), permitidos=(self.DIR,))
        self.assertTrue(any("WAF_RATE_LIMIT_CAMBIADO" in e for e in errores), errores)

    def test_prioridad_cambiada_rechazada(self) -> None:
        a = self._acl(reglas=[self._regla("common", override="count", prioridad=10)])
        d = self._acl(reglas=[self._regla("common", override="count", prioridad=99)])
        errores = guardia.verificar_plan(self._plan(a, d), permitidos=(self.DIR,))
        self.assertTrue(any("WAF_PRIORIDAD_CAMBIADA" in e for e in errores), errores)

    def test_default_action_block_rechazada(self) -> None:
        a = self._acl()
        d = self._acl(default_action={"allow": [], "block": [{"custom_request_handling": []}]})
        errores = guardia.verificar_plan(self._plan(a, d), permitidos=(self.DIR,))
        self.assertTrue(any("WAF_DEFAULT_ACTION" in e for e in errores), errores)

    def test_solo_description_cambiada_aceptada(self) -> None:
        a = self._acl(reglas=[self._regla("common", override="count", prioridad=10)])
        d = json.loads(json.dumps(a))
        d["description"] = "otra"
        self.assertEqual(guardia.verificar_plan(self._plan(a, d), permitidos=(self.DIR,)), [])


# ---------------------------------------------------------------- D. contexto
class DefectoD_Contexto(unittest.TestCase):
    BASE = (
        'principal_operador_arn = "arn:aws:iam::713797602090:role/managed/AccountFullAccessRole"\n'
        'redis_password_aplicacion = "0123456789abcdefghijklmnopqrstuv"\n'
        "desplegar_aplicacion = true\n"
    )
    RELEASE = (
        'artefacto_s3_uri = "s3://b/releases/v0.22.1+abc"\n'
        'artefacto_sha256 = "' + "a" * 64 + '"\n'
        'unidad_s3_uri = "s3://b/releases/units/x"\n'
        'unidad_sha256 = "' + "b" * 64 + '"\n'
        'secretos_version = "v3"\n'
    )
    BACKEND = 'terraform {\n  backend "s3" {\n    bucket = "nexum-h08i-tfstate-713797602090"\n    key = "envs/h08i/terraform.tfstate"\n    region = "us-east-2"\n  }\n}\n'

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)
        self.env = self.d / "env"
        self.env.mkdir()
        (self.env / "backend.tf").write_text(self.BACKEND, encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _f(self, nombre: str, texto: str) -> Path:
        p = self.d / nombre
        p.write_text(texto, encoding="utf-8")
        return p

    def test_par_correcto(self) -> None:
        b = self._f("fase-base.tfvars", self.BASE)
        r = self._f("release.tfvars", self.RELEASE)
        self.assertEqual(guardia.verificar_contexto([b, r], env_dir=self.env, region_esperada="us-east-2"), [])

    def test_un_solo_archivo_rechazado(self) -> None:
        """El defecto real: solo release destruye la CMK."""
        r = self._f("release.tfvars", self.RELEASE)
        errores = guardia.verificar_contexto([r], env_dir=self.env)
        self.assertTrue(any("VAR_FILES_INSUFICIENTES" in e for e in errores), errores)

    def test_tercer_var_file_rechazado(self) -> None:
        b = self._f("fase-base.tfvars", self.BASE)
        r = self._f("release.tfvars", self.RELEASE)
        x = self._f("extra.tfvars", "desplegar_aplicacion = false\n")
        errores = guardia.verificar_contexto([b, r, x], env_dir=self.env)
        self.assertTrue(any("VAR_FILES_EXTRAS" in e for e in errores), errores)

    def test_tercer_var_file_con_credencial_rechazado(self) -> None:
        b = self._f("fase-base.tfvars", self.BASE)
        r = self._f("release.tfvars", self.RELEASE)
        x = self._f("extra.tfvars", 'redis_password_aplicacion = "otra"\n')
        errores = guardia.verificar_contexto([b, r, x], env_dir=self.env, permitir_extras=True)
        self.assertTrue(any("VAR_FILE_EXTRA_CON_CREDENCIAL" in e for e in errores), errores)

    def test_base_sin_desplegar_aplicacion(self) -> None:
        b = self._f("fase-base.tfvars", 'principal_operador_arn = "arn:aws:iam::713797602090:role/x"\n')
        r = self._f("release.tfvars", self.RELEASE)
        errores = guardia.verificar_contexto([b, r], env_dir=self.env)
        self.assertTrue(any("BASE_SIN_DESPLEGAR_APLICACION" in e for e in errores), errores)

    def test_release_incompleto(self) -> None:
        b = self._f("fase-base.tfvars", self.BASE)
        r = self._f("release.tfvars", 'secretos_version = "v3"\n')
        errores = guardia.verificar_contexto([b, r], env_dir=self.env)
        self.assertTrue(any("RELEASE_SIN_ARTEFACTO_S3_URI" in e for e in errores), errores)

    def test_release_desactiva_despliegue(self) -> None:
        b = self._f("fase-base.tfvars", self.BASE)
        r = self._f("release.tfvars", self.RELEASE + "desplegar_aplicacion = false\n")
        errores = guardia.verificar_contexto([b, r], env_dir=self.env)
        self.assertTrue(any("RELEASE_DESPLEGAR_APLICACION_FALSE" in e for e in errores), errores)

    def test_auto_tfvars_rechazado(self) -> None:
        b = self._f("fase-base.tfvars", self.BASE)
        r = self._f("release.tfvars", self.RELEASE)
        (self.env / "override.auto.tfvars").write_text("desplegar_aplicacion = false\n", encoding="utf-8")
        errores = guardia.verificar_contexto([b, r], env_dir=self.env)
        self.assertTrue(any("AUTO_TFVARS_PRESENTES" in e for e in errores), errores)

    def test_tf_var_en_entorno_rechazado(self) -> None:
        b = self._f("fase-base.tfvars", self.BASE)
        r = self._f("release.tfvars", self.RELEASE)
        os.environ["TF_VAR_desplegar_aplicacion"] = "false"
        try:
            errores = guardia.verificar_contexto([b, r], env_dir=self.env)
        finally:
            del os.environ["TF_VAR_desplegar_aplicacion"]
        self.assertTrue(any("TF_VAR_PRESENTES" in e for e in errores), errores)

    def test_backend_region_distinta(self) -> None:
        b = self._f("fase-base.tfvars", self.BASE)
        r = self._f("release.tfvars", self.RELEASE)
        errores = guardia.verificar_contexto([b, r], env_dir=self.env, region_esperada="us-east-1")
        self.assertTrue(any("BACKEND_REGION_DISTINTA" in e for e in errores), errores)

    def test_backend_ausente(self) -> None:
        b = self._f("fase-base.tfvars", self.BASE)
        r = self._f("release.tfvars", self.RELEASE)
        (self.env / "backend.tf").unlink()
        errores = guardia.verificar_contexto([b, r], env_dir=self.env)
        self.assertTrue(any("BACKEND_TF_AUSENTE" in e for e in errores), errores)


# ---------------------------------------------------------------- E. sensibles
class DefectoE_Sensibles(unittest.TestCase):
    CASOS = [
        ("m.redis.aws_elasticache_user.aplicacion", "aws_elasticache_user"),
        ("m.redis.aws_elasticache_user_group.aplicacion", "aws_elasticache_user_group"),
        ("m.secretos.aws_s3_object.bundle", "aws_s3_object"),
        ("m.iam.aws_iam_role_policy.runtime", "aws_iam_role_policy"),
        ("m.observabilidad[0].aws_kms_key.alertas[0]", "aws_kms_key"),
        ("m.red.aws_vpc_security_group_ingress_rule.backend", "aws_vpc_security_group_ingress_rule"),
        ("m.dynamodb.aws_dynamodb_table.core", "aws_dynamodb_table"),
        ("m.balanceo.aws_lb.principal", "aws_lb"),
    ]

    def test_mutacion_sin_autorizacion_rechazada(self) -> None:
        for address, tipo in self.CASOS:
            with self.subTest(address=address):
                errores = guardia.verificar_plan(plan(rc(address, tipo, ["update"])))
                self.assertTrue(any("MUTACION_NO_AUTORIZADA" in e for e in errores), errores)

    def test_mutacion_autorizada_por_direccion_aceptada(self) -> None:
        for address, tipo in self.CASOS:
            with self.subTest(address=address):
                self.assertEqual(
                    guardia.verificar_plan(plan(rc(address, tipo, ["update"])), permitidos=(address,)),
                    [],
                )

    def test_otra_direccion_no_autoriza(self) -> None:
        c = rc("m.redis.aws_elasticache_user.OTRO", "aws_elasticache_user", ["update"])
        errores = guardia.verificar_plan(plan(c), permitidos=("m.redis.aws_elasticache_user.aplicacion",))
        self.assertTrue(any("MUTACION_NO_AUTORIZADA" in e for e in errores), errores)

    def test_cambio_ami_rechazado_aunque_lt_autorizado(self) -> None:
        c = rc("m.computo[0].aws_launch_template.backend", "aws_launch_template", ["update"],
               before={"image_id": "ami-aaa"}, after={"image_id": "ami-bbb"})
        errores = guardia.verificar_plan(plan(c), permitidos=("aws_launch_template",))
        self.assertTrue(any("CAMBIO_AMI_NO_AUTORIZADO" in e for e in errores), errores)


class Creaciones(unittest.TestCase):
    def test_creates_por_encima_del_tope(self) -> None:
        c = rc("m.nuevo.aws_s3_bucket.x", "aws_s3_bucket", ["create"])
        errores = guardia.verificar_plan(plan(c), permitidos=("aws_s3_bucket",))
        self.assertTrue(any("CREATES_EXCEDIDOS" in e for e in errores), errores)

    def test_creates_dentro_del_tope(self) -> None:
        c = rc("m.nuevo.aws_s3_bucket.x", "aws_s3_bucket", ["create"])
        self.assertEqual(guardia.verificar_plan(plan(c), permitidos=("aws_s3_bucket",), max_creates=1), [])


# ---------------------------------------------------------------- F. CLI
class DefectoF_Cli(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _plan_json(self, datos: dict | str) -> Path:
        p = self.d / "plan.json"
        p.write_text(datos if isinstance(datos, str) else json.dumps(datos), encoding="utf-8")
        return p

    def test_cli_acepta_no_op(self) -> None:
        p = self._plan_json(plan(rc("a.b.c", "b", ["no-op"])))
        self.assertEqual(guardia.main(["--plan", str(p)]), 0)

    def test_cli_rechaza_json_vacio(self) -> None:
        p = self._plan_json({})
        self.assertEqual(guardia.main(["--plan", str(p)]), 1)

    def test_cli_rechaza_delete(self) -> None:
        p = self._plan_json(plan(rc("m.red.aws_vpc.principal", "aws_vpc", ["delete"])))
        self.assertEqual(guardia.main(["--plan", str(p)]), 1)

    def test_cli_plan_inexistente(self) -> None:
        self.assertEqual(guardia.main(["--plan", str(self.d / "no.json")]), 2)

    def test_cli_json_ilegible(self) -> None:
        p = self._plan_json("{ roto")
        self.assertEqual(guardia.main(["--plan", str(p)]), 2)

    def test_sha_autorizado_exige_tfplan(self) -> None:
        p = self._plan_json(plan())
        self.assertEqual(guardia.main(["--plan", str(p), "--sha-autorizado", "AB" * 32]), 2)

    def test_sha_distinto_rechazado(self) -> None:
        p = self._plan_json(plan())
        binario = self.d / "plan.tfplan"
        binario.write_bytes(b"contenido")
        self.assertEqual(
            guardia.main(["--plan", str(p), "--tfplan", str(binario), "--sha-autorizado", "AB" * 32]),
            1,
        )

    def test_sha_correcto_aceptado(self) -> None:
        import hashlib
        binario = self.d / "plan.tfplan"
        binario.write_bytes(b"contenido")
        sha = hashlib.sha256(b"contenido").hexdigest().upper()
        p = self._plan_json(plan(rc("a.b.c", "b", ["no-op"])))
        self.assertEqual(
            guardia.main(["--plan", str(p), "--tfplan", str(binario), "--sha-autorizado", sha]),
            0,
        )

    def test_mutacion_sin_permitir_recurso_rechazada(self) -> None:
        p = self._plan_json(plan(rc("m.observabilidad[0].aws_kms_key.alertas[0]", "aws_kms_key", ["update"])))
        self.assertEqual(guardia.main(["--plan", str(p)]), 1)

    def test_mutacion_con_permitir_recurso_aceptada(self) -> None:
        dir_kms = "m.observabilidad[0].aws_kms_key.alertas[0]"
        p = self._plan_json(plan(rc(dir_kms, "aws_kms_key", ["update"])))
        self.assertEqual(guardia.main(["--plan", str(p), "--permitir-recurso", dir_kms]), 0)


# ---------------------------------------------------------------- regresion real
class RegresionPlanDestructivo(unittest.TestCase):
    """Reproduce con fixture sanitizado el plan que se rechazo el 2026-11-30."""

    def test_plan_con_modulos_destruidos_es_rechazado(self) -> None:
        cambios = [
            rc("module.observabilidad[0].aws_kms_key.alertas[0]", "aws_kms_key", ["delete"]),
            rc("module.red.aws_vpc.principal", "aws_vpc", ["delete"]),
            rc("module.redis.aws_elasticache_replication_group.redis", "aws_elasticache_replication_group", ["delete"]),
            rc("module.secretos.aws_s3_bucket.secretos", "aws_s3_bucket", ["delete"]),
            rc("module.computo[0].aws_launch_template.backend", "aws_launch_template", ["delete"]),
        ]
        errores = guardia.verificar_plan(plan(*cambios))
        self.assertGreaterEqual(len(errores), 5)
        self.assertTrue(all("DELETE_NO_AUTORIZADO" in e for e in errores), errores)

    def test_plan_aprobado_del_cierre_es_aceptado(self) -> None:
        kms = "module.observabilidad[0].aws_kms_key.alertas[0]"
        waf = "module.waf.aws_wafv2_web_acl.principal[0]"
        td = "module.waf.terraform_data.validacion_waf"
        cambios = [
            rc(kms, "aws_kms_key", ["update"]),
            rc(waf, "aws_wafv2_web_acl", ["update"],
               before={"default_action": {"allow": [{}]}, "rule": []},
               after={"default_action": {"allow": [{}]}, "rule": []}),
            rc(td, "terraform_data", ["update"]),
            rc("module.red.aws_vpc.principal", "aws_vpc", ["no-op"]),
        ]
        self.assertEqual(
            guardia.verificar_plan(plan(*cambios), permitidos=(kms, waf, td)),
            [],
        )


if __name__ == "__main__":
    unittest.main()
