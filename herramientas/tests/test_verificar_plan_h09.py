"""Pruebas del guardia de planificacion H09 — correcciones definitivas A-F.

A. Binding real: el JSON productivo lo genera el propio guardia desde el plan binario.
B. Autorizacion exacta por direccion + accion + atributos (sin coincidencias parciales).
C. Validacion de estructura, modo, acciones, versiones y flags del plan.
D. WAF por categoria explicita (sin bandera generica).
E. Contexto efectivo sin banderas que desactiven protecciones.
F. Rechazos demostrados: plan destructivo, JSON sustituido, SHA alterado, direccion parcial.

No consulta AWS. El unico `terraform` invocado seria el de `mostrar_plan_json`, que estas
pruebas no ejercitan (se prueba la puerta de validacion previa).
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

BASE_PLAN = {
    "format_version": "1.2",
    "terraform_version": "1.16.6",
    "applyable": True,
    "complete": True,
    "errored": False,
    "resource_changes": [],
}


def plan(*cambios: dict, **extra) -> dict:
    p = dict(BASE_PLAN)
    p.update(extra)
    p["resource_changes"] = list(cambios)
    return p


def rc(address, tipo, acciones, *, before=None, after=None, mode="managed",
       replace_paths=None, after_unknown=None) -> dict:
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


def perm(address: str, acciones: str, attrs: str = "") -> tuple:
    return {address: set(acciones.split("+"))}, ({address: set(attrs.split(","))} if attrs else {})


# ------------------------------------------------------------------ A. binding
class DefectoA_Binding(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _bin(self, contenido: bytes = b"plan") -> Path:
        p = self.d / "h09.tfplan"
        p.write_bytes(contenido)
        return p

    def _json(self) -> Path:
        p = self.d / "fixture.json"
        p.write_text(json.dumps(plan()), encoding="utf-8")
        return p

    def test_productivo_rechaza_plan_externo(self) -> None:
        self.assertEqual(
            guardia.main(["--productivo", "--plan", str(self._json()),
                          "--tfplan", str(self._bin()), "--sha-autorizado", "AB" * 32]),
            2,
        )

    def test_productivo_sin_sha_rechazado(self) -> None:
        self.assertEqual(guardia.main(["--productivo", "--tfplan", str(self._bin())]), 2)

    def test_productivo_sin_tfplan_rechazado(self) -> None:
        self.assertEqual(guardia.main(["--productivo", "--sha-autorizado", "AB" * 32]), 2)

    def test_productivo_sha_distinto_rechazado(self) -> None:
        self.assertEqual(
            guardia.main(["--productivo", "--tfplan", str(self._bin()), "--sha-autorizado", "AB" * 32]),
            1,
        )

    def test_tfplan_inexistente(self) -> None:
        self.assertEqual(
            guardia.main(["--productivo", "--tfplan", str(self.d / "no.tfplan"),
                          "--sha-autorizado", "AB" * 32]),
            2,
        )

    def test_sha_de_fichero_correcto_se_calcula(self) -> None:
        import hashlib
        b = self._bin(b"contenido-real")
        self.assertEqual(guardia._sha256(b), hashlib.sha256(b"contenido-real").hexdigest().upper())


# ------------------------------------------------------- B. autorizacion exacta
class DefectoB_Exacta(unittest.TestCase):
    KMS = "module.observabilidad[0].aws_kms_key.alertas[0]"

    def test_direccion_parcial_rechazada(self) -> None:
        acciones, _ = perm(self.KMS, "update")
        c = rc("module.observabilidad[0].aws_kms_key.OTRA[0]", "aws_kms_key", ["update"])
        errores = guardia.verificar_plan(plan(c), permisos_acciones=acciones)
        self.assertTrue(any("MUTACION_NO_AUTORIZADA" in e for e in errores), errores)

    def test_subcadena_no_autoriza(self) -> None:
        acciones, _ = perm("aws_kms_key", "update")
        c = rc(self.KMS, "aws_kms_key", ["update"])
        errores = guardia.verificar_plan(plan(c), permisos_acciones=acciones)
        self.assertTrue(any("MUTACION_NO_AUTORIZADA" in e for e in errores), errores)

    def test_accion_no_autorizada_rechazada(self) -> None:
        acciones, _ = perm(self.KMS, "update")
        c = rc(self.KMS, "aws_kms_key", ["create"])
        errores = guardia.verificar_plan(plan(c), permisos_acciones=acciones)
        self.assertTrue(any("ACCION_NO_AUTORIZADA" in e for e in errores), errores)

    def test_atributos_no_autorizados_rechazados(self) -> None:
        acciones, atributos = perm(self.KMS, "update", "policy")
        c = rc(self.KMS, "aws_kms_key", ["update"],
               before={"policy": "a", "description": "x"},
               after={"policy": "b", "description": "y"})
        errores = guardia.verificar_plan(plan(c), permisos_acciones=acciones, permisos_atributos=atributos)
        self.assertTrue(any("ATRIBUTOS_NO_AUTORIZADOS" in e for e in errores), errores)

    def test_atributos_autorizados_aceptados(self) -> None:
        acciones, atributos = perm(self.KMS, "update", "policy,description")
        c = rc(self.KMS, "aws_kms_key", ["update"],
               before={"policy": "a", "description": "x"},
               after={"policy": "b", "description": "y"})
        self.assertEqual(
            guardia.verificar_plan(plan(c), permisos_acciones=acciones, permisos_atributos=atributos), []
        )

    def test_permiso_malformado_rechazado_por_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "f.json"
            p.write_text(json.dumps(plan()), encoding="utf-8")
            self.assertEqual(guardia.main(["--plan", str(p), "--permitir", "sin-barras"]), 2)


# ------------------------------------------------------------ C. estructura
class DefectoC_Estructura(unittest.TestCase):
    def test_dict_vacio_rechazado(self) -> None:
        self.assertTrue(any("FORMAT_VERSION" in e for e in guardia.verificar_plan({})))

    def test_format_version_invalida(self) -> None:
        p = plan()
        p["format_version"] = "uno"
        self.assertTrue(any("FORMAT_VERSION_INVALIDO" in e for e in guardia.verificar_plan(p)))

    def test_terraform_version_invalida(self) -> None:
        p = plan()
        p["terraform_version"] = "1.16"
        self.assertTrue(any("TERRAFORM_VERSION_INVALIDA" in e for e in guardia.verificar_plan(p)))

    def test_terraform_version_antigua(self) -> None:
        p = plan()
        p["terraform_version"] = "1.4.0"
        self.assertTrue(any("ANTIGUA" in e for e in guardia.verificar_plan(p)))

    def test_plan_no_aplicable_con_cambios(self) -> None:
        c = rc("a.b.c", "b", ["create"])
        self.assertTrue(any("NO_APLICABLE" in e for e in guardia.verificar_plan(plan(c, applyable=False))))

    def test_plan_no_aplicable_sin_cambios_es_noop_legitimo(self) -> None:
        """Terraform marca `applyable=false` cuando no hay nada que aplicar."""
        self.assertEqual(guardia.verificar_plan(plan(applyable=False)), [])

    def test_plan_incompleto(self) -> None:
        self.assertTrue(any("INCOMPLETO" in e for e in guardia.verificar_plan(plan(complete=False))))

    def test_plan_con_errores(self) -> None:
        self.assertTrue(any("CON_ERRORES" in e for e in guardia.verificar_plan(plan(errored=True))))

    def test_mode_desconocido(self) -> None:
        c = rc("a.b.c", "b", ["no-op"], mode="otro")
        self.assertTrue(any("MODE_DESCONOCIDO" in e for e in guardia.verificar_plan(plan(c))))

    def test_data_con_mutacion_rechazado(self) -> None:
        c = rc("data.aws_caller_identity.x", "aws_caller_identity", ["update"], mode="data")
        self.assertTrue(any("DATA_CON_MUTACION" in e for e in guardia.verificar_plan(plan(c))))

    def test_managed_como_lectura_rechazado(self) -> None:
        c = rc("a.b.c", "b", ["read"], mode="managed")
        self.assertTrue(any("MANAGED_COMO_LECTURA" in e for e in guardia.verificar_plan(plan(c))))

    def test_data_read_permitido(self) -> None:
        c = rc("data.aws_caller_identity.x", "aws_caller_identity", ["read"], mode="data")
        self.assertEqual(guardia.verificar_plan(plan(c)), [])

    def test_delete_create_rechazado(self) -> None:
        c = rc("module.red.aws_vpc.principal", "aws_vpc", ["delete", "create"])
        self.assertTrue(any("DELETE_NO_AUTORIZADO" in e for e in guardia.verificar_plan(plan(c))))

    def test_after_unknown_anidado_rechazado(self) -> None:
        acciones, _ = perm("m.iam.aws_iam_role_policy.runtime", "update")
        c = rc("m.iam.aws_iam_role_policy.runtime", "aws_iam_role_policy", ["update"],
               after_unknown={"inline_policy": [{"policy": True}]})
        errores = guardia.verificar_plan(plan(c), permisos_acciones=acciones)
        self.assertTrue(any("PLAN_VALOR_DESCONOCIDO" in e for e in errores), errores)

    def test_no_op_aceptado(self) -> None:
        self.assertEqual(guardia.verificar_plan(plan(rc("a.b.c", "b", ["no-op"]))), [])

    def test_lista_vacia_aceptada(self) -> None:
        self.assertEqual(guardia.verificar_plan(plan()), [])


# ------------------------------------------------------------------- D. WAF
class DefectoD_Waf(unittest.TestCase):
    DIR = "module.waf.aws_wafv2_web_acl.principal[0]"

    def _acl(self, *, default_action=None, reglas=None):
        return {
            "default_action": default_action or {"allow": [{"custom_request_handling": []}], "block": []},
            "rule": reglas if reglas is not None else [],
        }

    def _regla(self, nombre="rate-limit-ip", *, override=None, accion=None,
               prioridad=0, limite=2000, ventana=300, rao=None):
        r = {"name": nombre, "priority": prioridad}
        if override is not None:
            r["override_action"] = [{override: [{}]}]
        if accion is not None:
            r["action"] = [{accion: [{}]}]
        if rao is not None:
            r["rule_action_override"] = rao
        r["statement"] = {"rate_based_statement": {"limit": limite, "evaluation_window_sec": ventana,
                                                   "aggregate_key_type": "IP"}}
        return r

    def _eval(self, antes, despues, categorias=()):
        acciones = {self.DIR: {"update"}}
        return guardia.verificar_plan(
            plan(rc(self.DIR, "aws_wafv2_web_acl", ["update"], before=antes, after=despues)),
            permisos_acciones=acciones,
            waf_categorias=set(categorias),
        )

    def test_override_count_a_none_rechazado(self) -> None:
        a = self._acl(reglas=[self._regla("common", override="count", prioridad=10)])
        d = self._acl(reglas=[self._regla("common", override="none", prioridad=10)])
        self.assertTrue(any("WAF_OVERRIDE_CAMBIADO" in e for e in self._eval(a, d)))

    def test_override_autorizado_por_categoria(self) -> None:
        a = self._acl(reglas=[self._regla("common", override="count", prioridad=10)])
        d = self._acl(reglas=[self._regla("common", override="none", prioridad=10)])
        self.assertEqual(self._eval(a, d, ["override"]), [])

    def test_rate_limit_requiere_su_categoria(self) -> None:
        a = self._acl(reglas=[self._regla()])
        d = self._acl(reglas=[self._regla(limite=5000)])
        self.assertTrue(any("WAF_RATE_LIMIT_CAMBIADO" in e for e in self._eval(a, d)))
        self.assertEqual(self._eval(a, d, ["rate_limit"]), [])

    def test_ventana_requiere_su_categoria(self) -> None:
        a = self._acl(reglas=[self._regla()])
        d = self._acl(reglas=[self._regla(ventana=600)])
        self.assertTrue(any("WAF_VENTANA_CAMBIADA" in e for e in self._eval(a, d)))
        self.assertEqual(self._eval(a, d, ["ventana"]), [])

    def test_regla_eliminada_requiere_categoria_reglas(self) -> None:
        a = self._acl(reglas=[self._regla("common", override="count", prioridad=10)])
        d = self._acl(reglas=[])
        self.assertTrue(any("WAF_REGLAS_ELIMINADAS" in e for e in self._eval(a, d)))
        self.assertEqual(self._eval(a, d, ["reglas"]), [])

    def test_prioridad_requiere_categoria(self) -> None:
        a = self._acl(reglas=[self._regla("common", override="count", prioridad=10)])
        d = self._acl(reglas=[self._regla("common", override="count", prioridad=99)])
        self.assertTrue(any("WAF_PRIORIDAD_CAMBIADA" in e for e in self._eval(a, d)))
        self.assertEqual(self._eval(a, d, ["prioridad"]), [])

    def test_default_action_block_requiere_categoria(self) -> None:
        a = self._acl()
        d = self._acl(default_action={"allow": [], "block": [{"custom_request_handling": []}]})
        self.assertTrue(any("WAF_DEFAULT_ACTION" in e for e in self._eval(a, d)))
        self.assertEqual(self._eval(a, d, ["default_action"]), [])

    def test_estable_sin_cambios_aceptado(self) -> None:
        a = self._acl(reglas=[self._regla("common", override="count", prioridad=10)])
        self.assertEqual(self._eval(a, a), [])

    def test_categoria_invalida_rechazada_por_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "f.json"
            p.write_text(json.dumps(plan()), encoding="utf-8")
            with self.assertRaises(SystemExit):
                guardia.main(["--plan", str(p), "--permitir-waf-cambio", "todo"])


# --------------------------------------------------------------- E. contexto
class DefectoE_Contexto(unittest.TestCase):
    BASE = (
        'principal_operador_arn = "arn:aws:iam::713797602090:role/managed/AccountFullAccessRole"\n'
        'redis_password_aplicacion = "0123456789abcdefghijklmnopqrstuv"\n'
        "desplegar_aplicacion = true\n"
    )
    BASE_SIN_SINGULAR = (
        'principal_operador_arn = "arn:aws:iam::713797602090:role/managed/AccountFullAccessRole"\n'
        'redis_password_aplicacion = ""\n'
        "desplegar_aplicacion = true\n"
    )
    RELEASE = (
        'artefacto_s3_uri = "s3://b/releases/v0.22.1+abc"\n'
        'artefacto_sha256 = "' + "a" * 64 + '"\n'
        'unidad_s3_uri = "s3://b/releases/units/x"\n'
        'unidad_sha256 = "' + "b" * 64 + '"\n'
        'secretos_version = "v3"\n'
    )
    RELEASE_CON_LISTA = RELEASE + 'redis_passwords_aplicacion = ["Nueva#2"]\n'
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
        r = self._f("release-v0221c.tfvars", self.RELEASE)
        self.assertEqual(guardia.verificar_contexto([b, r], env_dir=self.env, region_esperada="us-east-2"), [])

    def test_un_solo_archivo_rechazado(self) -> None:
        r = self._f("release-v0221c.tfvars", self.RELEASE)
        self.assertTrue(any("VAR_FILES_INVALIDOS" in e for e in guardia.verificar_contexto([r], env_dir=self.env)))

    def test_tercer_archivo_rechazado(self) -> None:
        b = self._f("fase-base.tfvars", self.BASE)
        r = self._f("release-v0221c.tfvars", self.RELEASE)
        x = self._f("extra.tfvars", "desplegar_aplicacion = false\n")
        self.assertTrue(any("VAR_FILES_INVALIDOS" in e for e in guardia.verificar_contexto([b, r, x])))

    def test_orden_invertido_rechazado(self) -> None:
        b = self._f("fase-base.tfvars", self.BASE)
        r = self._f("release-v0221c.tfvars", self.RELEASE)
        self.assertTrue(any("BASE_NOMBRE_INESPERADO" in e for e in guardia.verificar_contexto([r, b])))

    def test_base_sin_desplegar_aplicacion(self) -> None:
        b = self._f("fase-base.tfvars", 'principal_operador_arn = "arn:aws:iam::713797602090:role/x"\n')
        r = self._f("release-v0221c.tfvars", self.RELEASE)
        self.assertTrue(any("BASE_SIN_DESPLEGAR_APLICACION" in e for e in guardia.verificar_contexto([b, r])))

    def test_release_redefine_variable_de_base(self) -> None:
        b = self._f("fase-base.tfvars", self.BASE)
        r = self._f("release-v0221c.tfvars", self.RELEASE + 'principal_operador_arn = "arn:aws:iam::1:role/x"\n')
        self.assertTrue(any("RELEASE_REDEFINE" in e for e in guardia.verificar_contexto([b, r])))

    def test_base_singular_vacio_con_lista_unica_ok(self) -> None:
        b = self._f("fase-base.tfvars", self.BASE_SIN_SINGULAR)
        r = self._f("release-v0221c.tfvars", self.RELEASE_CON_LISTA)
        self.assertEqual(
            guardia.verificar_contexto([b, r], env_dir=self.env, region_esperada="us-east-2"), []
        )

    def test_base_singular_vacio_con_lista_doble_ok(self) -> None:
        b = self._f("fase-base.tfvars", self.BASE_SIN_SINGULAR)
        r = self._f(
            "release-v0221c.tfvars",
            self.RELEASE + 'redis_passwords_aplicacion = ["Antigua#1", "Nueva#2"]\n',
        )
        self.assertEqual(
            guardia.verificar_contexto([b, r], env_dir=self.env, region_esperada="us-east-2"), []
        )

    def test_base_singular_vacio_sin_lista_falla(self) -> None:
        b = self._f("fase-base.tfvars", self.BASE_SIN_SINGULAR)
        r = self._f("release-v0221c.tfvars", self.RELEASE)
        self.assertTrue(
            any("BASE_SINGULAR_VACIO_SIN_LISTA" in e for e in guardia.verificar_contexto([b, r]))
        )

    def test_base_singular_vacio_lista_tres_falla(self) -> None:
        b = self._f("fase-base.tfvars", self.BASE_SIN_SINGULAR)
        r = self._f(
            "release-v0221c.tfvars",
            self.RELEASE + 'redis_passwords_aplicacion = ["a", "b", "c"]\n',
        )
        self.assertTrue(
            any("LISTA_INVALIDA" in e for e in guardia.verificar_contexto([b, r]))
        )

    def test_base_singular_vacio_release_redefine_falla(self) -> None:
        b = self._f("fase-base.tfvars", self.BASE_SIN_SINGULAR)
        r = self._f(
            "release-v0221c.tfvars",
            self.RELEASE_CON_LISTA + 'redis_password_aplicacion = ""\n',
        )
        self.assertTrue(
            any("RELEASE_REDEFINE" in e for e in guardia.verificar_contexto([b, r]))
        )

    def test_auto_tfvars_y_terraform_tfvars_rechazados(self) -> None:
        b = self._f("fase-base.tfvars", self.BASE)
        r = self._f("release-v0221c.tfvars", self.RELEASE)
        (self.env / "x.auto.tfvars").write_text("desplegar_aplicacion = false\n", encoding="utf-8")
        (self.env / "terraform.tfvars").write_text("desplegar_aplicacion = false\n", encoding="utf-8")
        errores = guardia.verificar_contexto([b, r], env_dir=self.env)
        self.assertGreaterEqual(len([e for e in errores if "TFVARS_AUTOMATICO" in e]), 2)

    def test_tf_var_y_tf_cli_args_rechazados(self) -> None:
        b = self._f("fase-base.tfvars", self.BASE)
        r = self._f("release-v0221c.tfvars", self.RELEASE)
        os.environ["TF_VAR_desplegar_aplicacion"] = "false"
        os.environ["TF_CLI_ARGS_plan"] = "-destroy"
        try:
            errores = guardia.verificar_contexto([b, r], env_dir=self.env)
        finally:
            del os.environ["TF_VAR_desplegar_aplicacion"]
            del os.environ["TF_CLI_ARGS_plan"]
        self.assertEqual(len([e for e in errores if "ENTORNO_PROHIBIDO" in e]), 2)

    def test_backend_region_distinta(self) -> None:
        b = self._f("fase-base.tfvars", self.BASE)
        r = self._f("release-v0221c.tfvars", self.RELEASE)
        self.assertTrue(any("BACKEND_REGION_DISTINTA" in e
                            for e in guardia.verificar_contexto([b, r], env_dir=self.env, region_esperada="us-east-1")))

    def test_backend_ausente(self) -> None:
        b = self._f("fase-base.tfvars", self.BASE)
        r = self._f("release-v0221c.tfvars", self.RELEASE)
        (self.env / "backend.tf").unlink()
        self.assertTrue(any("BACKEND_TF_AUSENTE" in e for e in guardia.verificar_contexto([b, r], env_dir=self.env)))


# ------------------------------------------------- F. demostraciones exigidas
class DefectoF_Demostraciones(unittest.TestCase):
    KMS = "module.observabilidad[0].aws_kms_key.alertas[0]"

    def test_apply_no_autorizado_rechazado(self) -> None:
        c = rc(self.KMS, "aws_kms_key", ["update"])
        self.assertTrue(any("MUTACION_NO_AUTORIZADA" in e for e in guardia.verificar_plan(plan(c))))

    def test_plan_destructivo_rechazado(self) -> None:
        cambios = [
            rc("module.observabilidad[0].aws_kms_key.alertas[0]", "aws_kms_key", ["delete"]),
            rc("module.red.aws_vpc.principal", "aws_vpc", ["delete"]),
            rc("module.redis.aws_elasticache_replication_group.redis", "aws_elasticache_replication_group", ["delete"]),
            rc("module.secretos.aws_s3_bucket.secretos", "aws_s3_bucket", ["delete"]),
            rc("module.computo[0].aws_launch_template.backend", "aws_launch_template", ["delete"]),
        ]
        errores = guardia.verificar_plan(plan(*cambios))
        self.assertEqual(len([e for e in errores if "DELETE_NO_AUTORIZADO" in e]), 5)

    def test_plan_valido_autorizado_aceptado(self) -> None:
        acciones, atributos = perm(self.KMS, "update", "policy")
        c = rc(self.KMS, "aws_kms_key", ["update"], before={"policy": "a"}, after={"policy": "b"})
        self.assertEqual(
            guardia.verificar_plan(plan(c), permisos_acciones=acciones, permisos_atributos=atributos), []
        )

    def test_cambios_adicionales_rechazados(self) -> None:
        acciones, atributos = perm(self.KMS, "update", "policy")
        c1 = rc(self.KMS, "aws_kms_key", ["update"], before={"policy": "a"}, after={"policy": "b"})
        c2 = rc("module.waf.aws_wafv2_web_acl.principal[0]", "aws_wafv2_web_acl", ["update"])
        errores = guardia.verificar_plan(plan(c1, c2), permisos_acciones=acciones, permisos_atributos=atributos)
        self.assertTrue(any("MUTACION_NO_AUTORIZADA" in e for e in errores), errores)

    def test_plan_con_sha_modificado_rechazado_por_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / "h09.tfplan"
            b.write_bytes(b"plan-autorizado")
            self.assertEqual(
                guardia.main(["--productivo", "--tfplan", str(b), "--sha-autorizado", "00" * 32]), 1
            )

    def test_json_sustituido_rechazado_por_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "otro.json"
            f.write_text(json.dumps(plan()), encoding="utf-8")
            b = Path(tmp) / "h09.tfplan"
            b.write_bytes(b"x")
            self.assertEqual(
                guardia.main(["--productivo", "--plan", str(f), "--tfplan", str(b),
                              "--sha-autorizado", "AB" * 32]),
                2,
            )


# --------------------------------- G. credenciales semanticas (H09-1, P1)
class DefectoG_CredencialesSemanticas(unittest.TestCase):
    ANTIGUA = "Antigua#0123456789abcdef0123456789"
    NUEVA = "Nueva#0123456789abcdef0123456789ab"
    BASE = (
        'principal_operador_arn = "arn:aws:iam::713797602090:role/managed/AccountFullAccessRole"\n'
        'redis_password_aplicacion = ""\n'
        "desplegar_aplicacion = true\n"
    )
    RELEASE = (
        'artefacto_s3_uri = "s3://b/releases/v0.22.1+abc"\n'
        'artefacto_sha256 = "' + "a" * 64 + '"\n'
        'unidad_s3_uri = "s3://b/releases/units/x"\n'
        'unidad_sha256 = "' + "b" * 64 + '"\n'
        'secretos_version = "v3"\n'
    )

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _f(self, nombre: str, texto: str) -> Path:
        p = self.d / nombre
        p.write_text(texto, encoding="utf-8")
        return p

    def _contexto(self, lista: str, base: str | None = None) -> list[str]:
        b = self._f("fase-base.tfvars", base if base is not None else self.BASE)
        r = self._f("release-v0221c.tfvars", self.RELEASE + lista)
        return guardia.verificar_contexto([b, r])

    def _plan_variables(self, variables: object) -> dict:
        p = plan()
        p["variables"] = variables
        return p

    # (a) contenido real comparado por huella, sin imprimir el valor
    def test_huella_coincide_con_la_autorizada(self) -> None:
        lista = f'redis_passwords_aplicacion = ["{self.ANTIGUA}", "{self.NUEVA}"]\n'
        b = self._f("fase-base.tfvars", self.BASE)
        r = self._f("release-v0221c.tfvars", self.RELEASE + lista)
        huella = guardia.huella_credenciales((self.ANTIGUA, self.NUEVA))
        self.assertEqual(
            guardia.verificar_contexto([b, r], credenciales_sha256_esperado=huella), []
        )

    def test_huella_distinta_rechazada_sin_revelar_valor(self) -> None:
        lista = f'redis_passwords_aplicacion = ["{self.ANTIGUA}", "{self.NUEVA}"]\n'
        b = self._f("fase-base.tfvars", self.BASE)
        r = self._f("release-v0221c.tfvars", self.RELEASE + lista)
        errores = guardia.verificar_contexto([b, r], credenciales_sha256_esperado="0" * 64)
        self.assertTrue(any("CREDENCIALES_SHA_DISTINTO" in e for e in errores))
        self.assertFalse(any(self.ANTIGUA in e or self.NUEVA in e for e in errores))

    def test_huella_malformada_rechazada(self) -> None:
        lista = f'redis_passwords_aplicacion = ["{self.ANTIGUA}"]\n'
        b = self._f("fase-base.tfvars", self.BASE)
        r = self._f("release-v0221c.tfvars", self.RELEASE + lista)
        errores = guardia.verificar_contexto([b, r], credenciales_sha256_esperado="XYZ")
        self.assertTrue(any("CREDENCIALES_SHA_INVALIDO" in e for e in errores))

    def test_huella_sin_credenciales_en_contexto(self) -> None:
        b = self._f("fase-base.tfvars", 'principal_operador_arn = "arn:aws:iam::713797602090:role/x"\n'
                                          "desplegar_aplicacion = true\n")
        r = self._f("release-v0221c.tfvars", self.RELEASE)
        errores = guardia.verificar_contexto([b, r], credenciales_sha256_esperado="0" * 64)
        self.assertTrue(any("CREDENCIALES_SHA_SIN_LISTA" in e for e in errores))

    # (b) elementos vacios, duplicados y sintaxis inesperada
    def test_elemento_vacio_rechazado(self) -> None:
        errores = self._contexto('redis_passwords_aplicacion = ["", "x"]\n')
        self.assertTrue(any("CREDENCIALES_VACIAS" in e for e in errores), errores)

    def test_duplicados_rechazados(self) -> None:
        errores = self._contexto(
            f'redis_passwords_aplicacion = ["{self.ANTIGUA}", "{self.ANTIGUA}"]\n'
        )
        self.assertTrue(any("CREDENCIALES_DUPLICADAS" in e for e in errores), errores)

    def test_lista_con_comentario_entrecomillado_cuenta_un_elemento(self) -> None:
        # La regex anterior contaba dos comillas y creia ver dos credenciales.
        lista = (
            "redis_passwords_aplicacion = [\n"
            f'  "{self.ANTIGUA}"  # no es una credencial: "{self.NUEVA}"\n'
            "]\n"
        )
        b = self._f("fase-base.tfvars", self.BASE)
        r = self._f("release-v0221c.tfvars", self.RELEASE + lista)
        self.assertEqual(guardia.verificar_contexto([b, r]), [])
        credenciales, problemas = guardia.credenciales_de_contexto([b, r])
        self.assertEqual(problemas, [])
        self.assertEqual(credenciales.cantidad, 1)

    def test_sintaxis_sin_corchetes_rechazada(self) -> None:
        errores = self._contexto(f'redis_passwords_aplicacion = "{self.ANTIGUA}"\n')
        self.assertTrue(any("CREDENCIALES_SINTAXIS" in e for e in errores), errores)

    def test_sintaxis_coma_doble_rechazada(self) -> None:
        errores = self._contexto(
            f'redis_passwords_aplicacion = ["{self.ANTIGUA}",, "{self.NUEVA}"]\n'
        )
        self.assertTrue(any("CREDENCIALES_SINTAXIS" in e for e in errores), errores)

    def test_sintaxis_interpolacion_rechazada(self) -> None:
        errores = self._contexto('redis_passwords_aplicacion = ["${var.antigua}"]\n')
        self.assertTrue(any("CREDENCIALES_SINTAXIS" in e for e in errores), errores)

    def test_sintaxis_lista_sin_cerrar_rechazada(self) -> None:
        errores = self._contexto(f'redis_passwords_aplicacion = ["{self.ANTIGUA}"\n')
        self.assertTrue(any("CREDENCIALES_SINTAXIS" in e for e in errores), errores)

    # (c) 1 vs 2 de forma estructural
    def test_una_y_dos_credenciales_son_distintas_estructuralmente(self) -> None:
        una = f'redis_passwords_aplicacion = ["{self.ANTIGUA}"]\n'
        dos = f'redis_passwords_aplicacion = ["{self.ANTIGUA}", "{self.NUEVA}"]\n'
        c1, p1 = guardia.credenciales_de_contexto(
            [self._f("fase-base.tfvars", self.BASE), self._f("release-v0221c.tfvars", self.RELEASE + una)]
        )
        c2, p2 = guardia.credenciales_de_contexto(
            [self._f("fase-base.tfvars", self.BASE), self._f("release-v0221c.tfvars", self.RELEASE + dos)]
        )
        self.assertEqual((p1, p2), ([], []))
        self.assertEqual((c1.cantidad, c2.cantidad), (1, 2))
        self.assertNotEqual(c1.sha256, c2.sha256)

    def test_singular_fuera_de_lista_rechazado(self) -> None:
        base = self.BASE.replace('redis_password_aplicacion = ""', f'redis_password_aplicacion = "{self.ANTIGUA}"')
        errores = self._contexto(f'redis_passwords_aplicacion = ["{self.NUEVA}"]\n', base=base)
        self.assertTrue(any("CREDENCIALES_SINGULAR_FUERA_DE_LISTA" in e for e in errores), errores)

    def test_singular_dentro_de_lista_aceptado(self) -> None:
        base = self.BASE.replace('redis_password_aplicacion = ""', f'redis_password_aplicacion = "{self.ANTIGUA}"')
        errores = self._contexto(
            f'redis_passwords_aplicacion = ["{self.ANTIGUA}", "{self.NUEVA}"]\n', base=base
        )
        self.assertEqual(errores, [])

    # Plan efectivo (`terraform show -json`), no solo el tfvars
    def test_plan_con_lista_valida(self) -> None:
        datos = self._plan_variables(
            {"redis_passwords_aplicacion": {"value": [self.ANTIGUA, self.NUEVA]}}
        )
        self.assertEqual(guardia.verificar_plan(datos), [])

    def test_plan_con_duplicados_rechazado(self) -> None:
        datos = self._plan_variables(
            {"redis_passwords_aplicacion": {"value": [self.ANTIGUA, self.ANTIGUA]}}
        )
        self.assertTrue(any("CREDENCIALES_DUPLICADAS" in e for e in guardia.verificar_plan(datos)))

    def test_plan_con_elemento_vacio_rechazado(self) -> None:
        datos = self._plan_variables({"redis_passwords_aplicacion": {"value": ["", self.NUEVA]}})
        self.assertTrue(any("CREDENCIALES_VACIAS" in e for e in guardia.verificar_plan(datos)))

    def test_plan_con_variables_malformadas_rechazado(self) -> None:
        datos = self._plan_variables(["no", "es", "objeto"])
        self.assertTrue(
            any("PLAN_VARIABLES_MALFORMADAS" in e for e in guardia.verificar_plan(datos))
        )

    def test_plan_con_lista_malformada_rechazado(self) -> None:
        datos = self._plan_variables({"redis_passwords_aplicacion": {"value": "no-es-lista"}})
        self.assertTrue(
            any("PLAN_CREDENCIALES_TIPO_INVALIDO" in e for e in guardia.verificar_plan(datos))
        )

    def test_plan_distinto_del_contexto_rechazado(self) -> None:
        contexto = guardia.Credenciales((self.ANTIGUA, self.NUEVA))
        datos = self._plan_variables(
            {"redis_passwords_aplicacion": {"value": [self.ANTIGUA]}}
        )
        errores = guardia.verificar_plan(datos, credenciales_contexto=contexto)
        self.assertTrue(any("CREDENCIALES_PLAN_DISTINTO_CONTEXTO" in e for e in errores), errores)

    def test_plan_mismo_contenido_en_otro_orden_aceptado(self) -> None:
        contexto = guardia.Credenciales((self.ANTIGUA, self.NUEVA))
        datos = self._plan_variables(
            {"redis_passwords_aplicacion": {"value": [self.NUEVA, self.ANTIGUA]}}
        )
        self.assertEqual(guardia.verificar_plan(datos, credenciales_contexto=contexto), [])

    def test_plan_ambiguo_singular_y_lista_rechazado(self) -> None:
        datos = self._plan_variables({
            "redis_password_aplicacion": {"value": self.ANTIGUA},
            "redis_passwords_aplicacion": {"value": [self.ANTIGUA, self.NUEVA]},
        })
        self.assertTrue(any("CREDENCIALES_AMBIGUAS" in e for e in guardia.verificar_plan(datos)))

    def test_plan_sin_credenciales_rechazado(self) -> None:
        datos = self._plan_variables({
            "redis_password_aplicacion": {"value": ""},
            "redis_passwords_aplicacion": {"value": []},
        })
        self.assertTrue(any("CREDENCIALES_AUSENTES" in e for e in guardia.verificar_plan(datos)))

    def test_plan_huella_autorizada_coincide(self) -> None:
        datos = self._plan_variables(
            {"redis_passwords_aplicacion": {"value": [self.ANTIGUA, self.NUEVA]}}
        )
        huella = guardia.huella_credenciales((self.ANTIGUA, self.NUEVA))
        self.assertEqual(
            guardia.verificar_plan(datos, credenciales_sha256_esperado=huella), []
        )

    def test_plan_huella_autorizada_distinta(self) -> None:
        datos = self._plan_variables({"redis_passwords_aplicacion": {"value": [self.ANTIGUA]}})
        errores = guardia.verificar_plan(datos, credenciales_sha256_esperado="0" * 64)
        self.assertTrue(any("CREDENCIALES_SHA_DISTINTO plan" in e for e in errores), errores)

    def test_cli_huella_imprime_solo_huella_y_cantidad(self) -> None:
        b = self._f("fase-base.tfvars", self.BASE)
        r = self._f("release-v0221c.tfvars", self.RELEASE + f'redis_passwords_aplicacion = ["{self.ANTIGUA}"]\n')
        self.assertEqual(
            guardia.main(["--contexto", str(b), str(r), "--huella-credenciales"]), 0
        )


if __name__ == "__main__":
    unittest.main()
