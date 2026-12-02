"""Q31-E3 (frente A): rol OIDC de prueba de SOLO LECTURA en el modulo IAM.

Pruebas locales del codigo declarativo y de la guardia de plan con un plan SINTETICO. No consultan AWS ni
generan un plan real: la aceptacion del plan real queda `NOT_RUN` hasta el Gate de plan/apply.
"""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

from test_balanceo_contrato import _leer, _sin_comentarios, recursos

RAIZ = Path(__file__).resolve().parents[3]
MODULO = RAIZ / "infra" / "terraform" / "modules" / "iam"
ENV = RAIZ / "infra" / "terraform" / "envs" / "h08i"
WORKFLOW = RAIZ / ".github" / "workflows" / "cd-oidc-prueba.yml"
sys.path.insert(0, str(RAIZ / "herramientas"))

import verificar_plan_h09 as guardia  # noqa: E402

SUB_ESPERADO = 'repo:nexumpr@${local.github_owner_id}/Nexum-Backend@${local.github_repo_id}:environment:aws-oidc-prueba'


class RolPruebaSoloLectura(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.crudo = _leer(MODULO / "oidc_prueba.tf")
        cls.tf = _sin_comentarios(cls.crudo)
        cls.r = recursos(cls.crudo)
        cls.rol = cls.r[("aws_iam_role", "oidc_prueba_ro")]
        cls.politica = cls.r[("aws_iam_role_policy", "oidc_prueba_ro")]
        cls.main = _leer(MODULO / "main.tf")

    def test_solo_dos_recursos_y_ambos_con_count_condicionado(self) -> None:
        self.assertEqual(set(self.r), {("aws_iam_role", "oidc_prueba_ro"), ("aws_iam_role_policy", "oidc_prueba_ro")})
        for cuerpo in (self.rol, self.politica):
            self.assertRegex(cuerpo, r"count\s*=\s*var\.enable_oidc_prueba_ro_role \? 1 : 0")

    def test_desactivado_por_defecto_en_modulo_y_en_env(self) -> None:
        for ruta, nombre in ((MODULO / "variables.tf", "enable_oidc_prueba_ro_role"),
                             (ENV / "variables.tf", "iam_enable_oidc_prueba_ro_role")):
            bloque = _leer(ruta).split(f'variable "{nombre}"', 1)[1].split("\n}", 1)[0]
            self.assertIn("type        = bool", bloque)
            self.assertIn("default     = false", bloque)
        self.assertIn("enable_oidc_prueba_ro_role  = var.iam_enable_oidc_prueba_ro_role", _leer(ENV / "main.tf"))

    def test_exige_proveedor_oidc_existente(self) -> None:
        self.assertIn('condition     = var.oidc_prueba_provider_arn != ""', self.rol)
        self.assertIn("oidc_prueba_provider_arn", self.rol)
        # el proveedor no se crea ni se consulta en el modulo
        self.assertNotIn("aws_iam_openid_connect_provider", self.tf)
        self.assertNotIn("data.aws_iam_openid_connect_provider", self.tf)

    def test_proveedor_propio_no_activa_los_roles_oidc_heredados(self) -> None:
        # Regresion del plan real: con el ARN compartido, informar el proveedor activaba terraform_plan[0] (count por
        # local.oidc_enabled) y cambiaba iam_preconditions. El rol de prueba usa su propia variable.
        self.assertNotIn("github_oidc_provider_arn", self.tf)
        self.assertNotIn("local.oidc_enabled", self.tf)
        self.assertIn('variable "oidc_prueba_provider_arn"', _leer(MODULO / "variables.tf"))
        self.assertIn("oidc_prueba_provider_arn    = var.iam_oidc_prueba_provider_arn", _leer(ENV / "main.tf"))
        pre = self.main.split('resource "terraform_data" "iam_preconditions"', 1)[1].split("lifecycle", 1)[0]
        self.assertNotIn("oidc_prueba_provider_arn", pre)
        self.assertIn("oidc_enabled = var.github_oidc_provider_arn", self.main)

    def test_nombre_resultante_exacto(self) -> None:
        self.assertIn('name                 = "${local.nombre}-github-oidc-prueba-ro"', self.rol)
        self.assertIn('nombre = "${var.proyecto}-${var.entorno}"', self.main)
        for ruta, var in ((MODULO / "variables.tf", "proyecto"), (MODULO / "variables.tf", "entorno")):
            self.assertIn('default     = "nexum"' if var == "proyecto" else 'default     = "h08i"',
                          _leer(ruta).split(f'variable "{var}"', 1)[1].split("\n}", 1)[0])
        self.assertIn("nexum-h08i-github-oidc-prueba-ro", WORKFLOW.read_text(encoding="utf-8"))

    def test_trust_exacto_un_unico_sub_sin_comodines(self) -> None:
        trust = self.tf.split("trust_policy_oidc_prueba_ro = {", 1)[1].split("resource ", 1)[0]
        self.assertIn('Action = "sts:AssumeRoleWithWebIdentity"', trust)
        self.assertIn("Federated = var.oidc_prueba_provider_arn", trust)
        self.assertIn('"${local.github_issuer}:aud" = local.github_audience', trust)
        self.assertIn('"${local.github_issuer}:sub" = local.github_subject_oidc_prueba', trust)
        self.assertEqual(trust.count(":sub"), 1)
        self.assertEqual(trust.count(":aud"), 1)
        self.assertIn("StringEquals", trust)
        for prohibido in ("StringLike", "ForAnyValue", "ForAllValues", "*", "NotPrincipal", "Deny"):
            self.assertNotIn(prohibido, trust, prohibido)
        self.assertEqual(len(re.findall(r"Statement = \[\{", trust)), 1)
        self.assertEqual(trust.count("Effect = "), 1)

    def test_subject_inmutable_del_environment_de_prueba(self) -> None:
        self.assertIn(f'github_subject_oidc_prueba = "{SUB_ESPERADO}"', self.tf)
        self.assertIn('github_owner_id = "349666511"', self.main)
        self.assertIn('github_repo_id  = "1447636433"', self.main)
        self.assertNotIn("aws-deploy", self.tf)
        self.assertNotIn("ci-validation", self.tf)
        self.assertNotIn("refs/heads", self.tf)

    def test_sesion_maxima_y_sin_attachments(self) -> None:
        self.assertIn("max_session_duration = 3600", self.rol)
        for prohibido in ("aws_iam_role_policy_attachment", "managed_policy_arns", "permissions_boundary", "inline_policy"):
            self.assertNotIn(prohibido, self.tf)

    def test_politica_una_accion_con_region_y_sin_otras_cosas(self) -> None:
        self.assertEqual(re.findall(r'"((?!aws:)[a-z0-9-]+:[A-Za-z*]+)"', self.politica), ["autoscaling:DescribeAutoScalingGroups"])
        self.assertIn('Action   = ["autoscaling:DescribeAutoScalingGroups"]', self.politica)
        self.assertIn('Resource = ["*"]', self.politica)
        self.assertIn('"aws:RequestedRegion" = "us-east-2"', self.politica)
        self.assertIn("StringEquals", self.politica)
        self.assertEqual(self.politica.count("Effect"), 1)
        self.assertIn('Effect   = "Allow"', self.politica)
        for prohibido in ("NotAction", "NotResource", "Deny", "s3:", "dynamodb:", "secretsmanager:", "ssm:", "kms:",
                          "elasticache:", "iam:", "sts:", "ec2:", "autoscaling:*", "*:*", "Principal"):
            self.assertNotIn(prohibido, self.politica, prohibido)

    def test_la_politica_cuelga_solo_del_rol_de_prueba(self) -> None:
        self.assertIn("role = aws_iam_role.oidc_prueba_ro[0].id", self.politica)
        self.assertEqual(len(re.findall(r"aws_iam_role\.", self.politica)), 1)

    def test_excepcion_resource_comodin_no_se_filtra_a_main(self) -> None:
        # La limitacion real de DescribeAutoScalingGroups solo vive en este archivo.
        self.assertNotRegex(_sin_comentarios(self.main), r"autoscaling:")
        self.assertEqual(len(re.findall(r'Resource\s*=\s*\["\*"\]', self.tf)), 1)

    def test_roles_existentes_sin_cambios(self) -> None:
        main = _sin_comentarios(self.main)
        r = recursos(self.main)
        for nombre in ("ci_validation", "terraform_plan", "terraform_apply"):
            self.assertIn(("aws_iam_role", nombre), r)
        self.assertEqual(len(re.findall(r"github_subject_ci\s+=", self.main)), 1)
        self.assertEqual(len(re.findall(r"github_subject_main\s+=", self.main)), 1)
        self.assertEqual(len(re.findall(r"github_subject_apply\s+=", self.main)), 1)
        self.assertNotIn("oidc_prueba", main)
        # el rol de prueba no comparte subject con los existentes
        self.assertNotEqual(
            SUB_ESPERADO, 'repo:nexumpr@${local.github_owner_id}/Nexum-Backend@${local.github_repo_id}:environment:aws-deploy'
        )

    def test_workflow_referenciado_usa_el_mismo_rol_y_environment(self) -> None:
        wf = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("environment: aws-oidc-prueba", wf)
        self.assertIn("ROL_ESPERADO: nexum-h08i-github-oidc-prueba-ro", wf)
        self.assertIn("autoscaling describe-auto-scaling-groups", wf)

    def test_sin_cuentas_literales_en_el_modulo(self) -> None:
        self.assertNotRegex(self.crudo, r"\b\d{12}\b")


# --------------------------------------------------------------- guardia de plan (plan SINTETICO)
ROL = "module.iam.aws_iam_role.oidc_prueba_ro[0]"
POLITICA = "module.iam.aws_iam_role_policy.oidc_prueba_ro[0]"
ATRIBUTOS_ROL = "assume_role_policy,description,force_detach_policies,max_session_duration,name,path,tags,tags_all"
ATRIBUTOS_POLITICA = "name,policy,role"


def _plan_sintetico(*cambios: dict) -> dict:
    return {"format_version": "1.2", "terraform_version": "1.16.6", "applyable": True, "complete": True,
            "errored": False, "resource_changes": list(cambios)}


def _create(address: str, tipo: str, after: dict, unknown: dict) -> dict:
    return {"address": address, "type": tipo, "mode": "managed",
            "change": {"actions": ["create"], "before": None, "after": after, "replace_paths": [],
                       "after_unknown": unknown}}


def _plan_rol_ro() -> dict:
    trust = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "sts:AssumeRoleWithWebIdentity"}]}
    politica = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": ["autoscaling:DescribeAutoScalingGroups"]}]}
    return _plan_sintetico(
        _create(ROL, "aws_iam_role", {
            "assume_role_policy": json.dumps(trust), "description": "x", "force_detach_policies": False,
            "max_session_duration": 3600, "name": "nexum-h08i-github-oidc-prueba-ro", "path": "/",
            "tags": {"Name": "n"}, "tags_all": {"Name": "n"}, "name_prefix": None, "permissions_boundary": None,
        }, {"arn": True, "id": True, "unique_id": True, "create_date": True}),
        _create(POLITICA, "aws_iam_role_policy", {
            "name": "nexum-h08i-oidc-prueba-ro-asg-lectura", "policy": json.dumps(politica), "name_prefix": None,
        }, {"id": True, "role": True}),
    )


def _permisos(*entradas: str):
    return guardia._parsear_permisos(list(entradas))


class GuardiaAceptaElPlanDelRolDePrueba(unittest.TestCase):
    AUTORIZACIONES = (f"{ROL}|create|{ATRIBUTOS_ROL}", f"{POLITICA}|create|{ATRIBUTOS_POLITICA}")

    def _verificar(self, plan: dict, autorizaciones=AUTORIZACIONES, max_creates: int = 2) -> list[str]:
        acciones, atributos = _permisos(*autorizaciones)
        return guardia.verificar_plan(plan, permisos_acciones=acciones, permisos_atributos=atributos,
                                      max_creates=max_creates)

    def test_plan_sintetico_aceptado_con_allowlist_exacta_y_max_creates_2(self) -> None:
        self.assertEqual(self._verificar(_plan_rol_ro()), [])

    def test_rechazado_sin_autorizacion_o_con_max_creates_insuficiente(self) -> None:
        self.assertTrue(any("MUTACION_NO_AUTORIZADA" in e for e in self._verificar(_plan_rol_ro(), ())))
        self.assertTrue(any("CREATES_EXCEDIDOS" in e for e in self._verificar(_plan_rol_ro(), max_creates=1)))
        self.assertTrue(any("CREATES_EXCEDIDOS" in e for e in self._verificar(_plan_rol_ro(), max_creates=0)))

    def test_rechazado_si_falta_la_autorizacion_de_uno_de_los_recursos(self) -> None:
        errores = self._verificar(_plan_rol_ro(), (self.AUTORIZACIONES[0],))
        self.assertTrue(any(POLITICA in e and "MUTACION_NO_AUTORIZADA" in e for e in errores))

    def test_rechazado_un_atributo_fuera_de_la_allowlist(self) -> None:
        plan = _plan_rol_ro()
        plan["resource_changes"][0]["change"]["after"]["permissions_boundary"] = "arn:aws:iam::000000000000:policy/x"
        errores = self._verificar(plan)
        self.assertTrue(any("ATRIBUTOS_NO_AUTORIZADOS" in e and "permissions_boundary" in e for e in errores))

    def test_rechazado_cualquier_cambio_adicional_o_destructivo(self) -> None:
        plan = _plan_rol_ro()
        plan["resource_changes"].append({
            "address": "module.iam.aws_iam_role.terraform_plan[0]", "type": "aws_iam_role", "mode": "managed",
            "change": {"actions": ["update"], "before": {"assume_role_policy": "a"}, "after": {"assume_role_policy": "b"},
                       "replace_paths": [], "after_unknown": {}},
        })
        self.assertTrue(any("MUTACION_NO_AUTORIZADA module.iam.aws_iam_role.terraform_plan[0]" in e for e in self._verificar(plan)))
        plan = _plan_rol_ro()
        plan["resource_changes"][0]["change"]["actions"] = ["delete", "create"]
        self.assertTrue(any("DELETE_NO_AUTORIZADO" in e for e in self._verificar(plan)))

    def test_rechazado_si_la_politica_quedara_desconocida(self) -> None:
        plan = _plan_rol_ro()
        plan["resource_changes"][1]["change"]["after_unknown"]["policy"] = True
        self.assertTrue(any("PLAN_VALOR_DESCONOCIDO" in e and "policy" in e for e in self._verificar(plan)))

    def test_autorizacion_de_create_sin_atributos_no_acota_y_el_documento_exige_atributos(self) -> None:
        # Sin atributos la guardia solo valida direccion+accion: por eso el Gate declara siempre los atributos.
        self.assertEqual(self._verificar(_plan_rol_ro(), (f"{ROL}|create", f"{POLITICA}|create")), [])
        doc = (RAIZ / "sdd" / "_control" / "H09" / "CD_E3_OIDC_PRUEBA.md").read_text(encoding="utf-8")
        self.assertIn(f"{ROL}|create|{ATRIBUTOS_ROL}", doc)
        self.assertIn(f"{POLITICA}|create|{ATRIBUTOS_POLITICA}", doc)
        self.assertIn("MaxCreates", doc)


if __name__ == "__main__":
    unittest.main()
