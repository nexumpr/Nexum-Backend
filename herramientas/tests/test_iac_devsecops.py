"""Pruebas del escaneo IaC DevSecOps (I-100)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "herramientas" / "verificar_iac_devsecops.py"


def _raiz(archivos: dict[str, str]) -> Path:
    raiz = Path(tempfile.mkdtemp(prefix="iac-ds-"))
    for nombre, contenido in archivos.items():
        ruta = raiz / nombre
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_text(contenido, encoding="utf-8")
    return raiz


def _ejecutar(raiz: Path, sin_git: bool = True, json_salida: Path | None = None) -> subprocess.CompletedProcess:
    argumentos = [sys.executable, str(SCRIPT), "--raiz", str(raiz)]
    if sin_git:
        argumentos.append("--sin-git")
    if json_salida is not None:
        argumentos += ["--json", str(json_salida)]
    return subprocess.run(argumentos, capture_output=True, text=True, timeout=60)


def _reglas(salida: Path) -> list[str]:
    return [h["regla"] for h in json.loads(salida.read_text(encoding="utf-8"))["hallazgos"]]


LIMPIO = """
resource "aws_s3_bucket" "state" { bucket = "nexum-state" }
resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule { apply_server_side_encryption_by_default { sse_algorithm = "AES256" } }
}
resource "aws_security_group_rule" "interno" {
  type = "ingress"
  cidr_blocks = ["10.0.0.0/16"]
}
"""


class EscaneoIaC(unittest.TestCase):
    def test_configuracion_limpia_pasa(self) -> None:
        r = _ejecutar(_raiz({"main.tf": LIMPIO}))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("IAC_DEVSECOPS_PASS", r.stdout)

    def test_bucket_sin_cifrado_no_se_oculta_por_referencia_ajena(self) -> None:
        contenido = """
resource "aws_s3_bucket" "secure" { bucket = "secure" }
resource "aws_s3_bucket" "exposed" { bucket = "exposed" }
resource "aws_s3_bucket_server_side_encryption_configuration" "secure" {
  bucket = aws_s3_bucket.secure.id
  rule { apply_server_side_encryption_by_default { sse_algorithm = "AES256" } }
}
resource "aws_s3_bucket_policy" "ajena" {
  bucket = aws_s3_bucket.exposed.id
  policy = jsonencode({ Version = "2012-10-17" })
}
"""
        salida = Path(tempfile.mkdtemp(prefix="iac-json-")) / "h.json"
        r = _ejecutar(_raiz({"main.tf": contenido}), json_salida=salida)
        self.assertEqual(r.returncode, 1)
        reglas = _reglas(salida)
        # Sólo `exposed` es un hallazgo; `secure` no aparece como bucket sin cifrado.
        self.assertIn("S3_SIN_CIFRADO", reglas)
        self.assertEqual(reglas.count("S3_SIN_CIFRADO"), 1)

    def test_ambos_buckets_cifrados_pasan(self) -> None:
        contenido = """
resource "aws_s3_bucket" "a" { bucket = "a" }
resource "aws_s3_bucket" "b" { bucket = "b" }
resource "aws_s3_bucket_server_side_encryption_configuration" "a" {
  bucket = aws_s3_bucket.a.id
  rule { apply_server_side_encryption_by_default { sse_algorithm = "AES256" } }
}
resource "aws_s3_bucket_server_side_encryption_configuration" "b" {
  bucket = aws_s3_bucket.b.id
  rule { apply_server_side_encryption_by_default { sse_algorithm = "aws:kms" } }
}
"""
        r = _ejecutar(_raiz({"main.tf": contenido}))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_cifrado_sin_sse_no_protege(self) -> None:
        contenido = """
resource "aws_s3_bucket" "state" { bucket = "state" }
resource "aws_s3_bucket_server_side_encryption_configuration" "vacio" {
  bucket = aws_s3_bucket.state.id
}
"""
        r = _ejecutar(_raiz({"main.tf": contenido}))
        self.assertEqual(r.returncode, 1)
        self.assertIn("S3_SIN_CIFRADO", r.stdout)

    def test_cifrado_dinamico_no_se_asume_seguro(self) -> None:
        contenido = """
resource "aws_s3_bucket" "state" { bucket = "state" }
resource "aws_s3_bucket_server_side_encryption_configuration" "c" {
  bucket = var.bucket_dinamico
  rule { apply_server_side_encryption_by_default { sse_algorithm = "AES256" } }
}
"""
        r = _ejecutar(_raiz({"main.tf": contenido}))
        self.assertEqual(r.returncode, 1)
        self.assertIn("S3_CIFRADO_NO_VERIFICABLE", r.stdout)

    def test_egress_publico_no_es_ingreso_publico(self) -> None:
        contenido = """
resource "aws_security_group" "sg" {
  ingress {
    cidr_blocks = ["10.0.0.0/16"]
  }
  egress {
    cidr_blocks = ["0.0.0.0/0"]
  }
}
"""
        r = _ejecutar(_raiz({"main.tf": contenido}))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_ingress_publico_en_security_group_falla(self) -> None:
        contenido = """
resource "aws_security_group" "sg" {
  ingress {
    cidr_blocks = ["0.0.0.0/0"]
  }
  egress {
    cidr_blocks = ["10.0.0.0/16"]
  }
}
"""
        r = _ejecutar(_raiz({"main.tf": contenido}))
        self.assertEqual(r.returncode, 1)
        self.assertIn("SG_PUBLICO", r.stdout)

    def test_ingress_privado_y_egress_publico_en_archivo_no_confunde(self) -> None:
        contenido = """
resource "aws_security_group_rule" "entrada" {
  type = "ingress"
  cidr_blocks = ["10.0.0.0/16"]
}
resource "aws_security_group_rule" "salida" {
  type = "egress"
  cidr_blocks = ["0.0.0.0/0"]
}
"""
        r = _ejecutar(_raiz({"main.tf": contenido}))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_ingress_publico_en_rule_falla(self) -> None:
        contenido = """
resource "aws_security_group_rule" "entrada" {
  type = "ingress"
  cidr_blocks = ["0.0.0.0/0"]
}
"""
        r = _ejecutar(_raiz({"main.tf": contenido}))
        self.assertEqual(r.returncode, 1)
        self.assertIn("SG_PUBLICO", r.stdout)

    def test_vpc_ingress_rule_ipv6_falla(self) -> None:
        contenido = """
resource "aws_vpc_security_group_ingress_rule" "v6" {
  cidr_ipv6 = "::/0"
}
"""
        r = _ejecutar(_raiz({"main.tf": contenido}))
        self.assertEqual(r.returncode, 1)
        self.assertIn("SG_PUBLICO", r.stdout)

    def test_comentario_con_cidr_publico_no_falla(self) -> None:
        contenido = LIMPIO + "\n# cidr_blocks = [\"0.0.0.0/0\"]\n// cidr_ipv4 = \"0.0.0.0/0\"\n"
        r = _ejecutar(_raiz({"main.tf": contenido}))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_iam_wildcard_en_lista_y_escalar_falla(self) -> None:
        lista = LIMPIO + '\nresource "aws_iam_policy" "m" {\n  policy = jsonencode({ Statement = [{ Action = ["*"], Resource = ["*"] }] })\n}\n'
        escalar = LIMPIO + '\nresource "aws_iam_policy" "m" {\n  policy = jsonencode({ Statement = [{ Action = "*", Resource = "*" }] })\n}\n'
        for contenido in (lista, escalar):
            r = _ejecutar(_raiz({"iam.tf": contenido}))
            self.assertEqual(r.returncode, 1)
            self.assertIn("IAM_WILDCARD", r.stdout)

    def test_key_policy_de_kms_con_resource_asterisco_no_falla(self) -> None:
        contenido = LIMPIO + (
            '\ndata "aws_iam_policy_document" "kms_alertas" {\n'
            '  statement {\n    actions   = ["kms:*"]\n    resources = ["*"]\n  }\n}\n'
            'resource "aws_kms_key" "alertas" {\n'
            '  policy = data.aws_iam_policy_document.kms_alertas[0].json\n}\n'
        )
        r = _ejecutar(_raiz({"kms.tf": contenido}))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("IAM_WILDCARD", r.stdout)

    def test_key_policy_de_kms_con_action_asterisco_sigue_fallando(self) -> None:
        contenido = LIMPIO + (
            '\ndata "aws_iam_policy_document" "kms_alertas" {\n'
            '  statement {\n    actions   = ["*"]\n    resources = ["*"]\n  }\n}\n'
            'resource "aws_kms_key" "alertas" {\n'
            '  policy = data.aws_iam_policy_document.kms_alertas[0].json\n}\n'
        )
        r = _ejecutar(_raiz({"kms.tf": contenido}))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("IAM_WILDCARD", r.stdout)

    def test_policy_document_normal_con_resource_asterisco_falla(self) -> None:
        contenido = LIMPIO + (
            '\ndata "aws_iam_policy_document" "rol" {\n'
            '  statement {\n    actions   = ["s3:GetObject"]\n    resources = ["*"]\n  }\n}\n'
        )
        r = _ejecutar(_raiz({"rol.tf": contenido}))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("IAM_WILDCARD", r.stdout)

    def test_force_destroy_y_acl_publica(self) -> None:
        contenido = LIMPIO + (
            '\nresource "aws_s3_bucket" "p" { bucket = "p"\n  force_destroy = true\n}\n'
            'resource "aws_s3_bucket_acl" "a" { acl = "public-read" }\n'
        )
        r = _ejecutar(_raiz({"main.tf": contenido}))
        self.assertEqual(r.returncode, 1)
        self.assertIn("FORCE_DESTROY", r.stdout)
        self.assertIn("ACL_PUBLICA", r.stdout)

    def test_fallo_de_git_falla_cerrado(self) -> None:
        r = _ejecutar(_raiz({"main.tf": LIMPIO}), sin_git=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("GIT_CHECK_FAILED", r.stdout)

    def test_salida_json_contiene_error_git_nulo(self) -> None:
        raiz = _raiz({"main.tf": LIMPIO + '\nresource "aws_security_group_rule" "a" {\n  type = "ingress"\n  cidr_blocks = ["::/0"]\n}\n'})
        salida = Path(tempfile.mkdtemp(prefix="iac-json-")) / "h.json"
        r = _ejecutar(raiz, json_salida=salida)
        self.assertEqual(r.returncode, 1)
        datos = json.loads(salida.read_text(encoding="utf-8"))
        self.assertIsNone(datos["git_error"])
        self.assertIn("SG_PUBLICO", [h["regla"] for h in datos["hallazgos"]])


ARCHIVO_EXC = "modules/iam/oidc_prueba.tf"


def _statement(accion='"autoscaling:DescribeAutoScalingGroups"', resource='"*"', efecto="Allow", extra="",
               condicion='StringEquals = { "aws:RequestedRegion" = "us-east-2" }'):
    cond = f"Condition = {{ {condicion} }}" if condicion else ""
    return f"""
resource "aws_iam_role_policy" "oidc_prueba_ro" {{
  policy = jsonencode({{
    Version = "2012-10-17"
    Statement = [{{
      Sid      = "LeerSoloAutoScalingGroups"
      Effect   = "{efecto}"
      Action   = [{accion}]
      Resource = [{resource}]
      {cond}
      {extra}
    }}]
  }})
}}
"""


class ExcepcionResourceComodin(unittest.TestCase):
    """Excepcion estricta de IAM_WILDCARD de Resource para el statement exacto del rol de prueba OIDC."""

    def _hallazgos(self, archivos: dict[str, str]) -> list[str]:
        raiz = _raiz(archivos)
        salida = raiz / "salida.json"
        _ejecutar(raiz, json_salida=salida)
        return _reglas(salida)

    def test_statement_exacto_autorizado_pasa(self) -> None:
        self.assertEqual(self._hallazgos({ARCHIVO_EXC: _statement()}), [])

    def test_accion_adicional_rechazada(self) -> None:
        accion = '"autoscaling:DescribeAutoScalingGroups", "autoscaling:DescribeInstanceRefreshes"'
        self.assertIn("IAM_WILDCARD", self._hallazgos({ARCHIVO_EXC: _statement(accion=accion)}))

    def test_action_comodin_rechazado(self) -> None:
        self.assertIn("IAM_WILDCARD", self._hallazgos({ARCHIVO_EXC: _statement(accion='"*"')}))

    def test_autoscaling_comodin_no_queda_exento(self) -> None:
        self.assertIn("IAM_WILDCARD", self._hallazgos({ARCHIVO_EXC: _statement(accion='"autoscaling:*"')}))

    def test_escrituras_de_autoscaling_rechazadas(self) -> None:
        for accion in ('"autoscaling:UpdateAutoScalingGroup"', '"autoscaling:StartInstanceRefresh"',
                       '"autoscaling:SetDesiredCapacity"'):
            self.assertIn("IAM_WILDCARD", self._hallazgos({ARCHIVO_EXC: _statement(accion=accion)}), accion)

    def test_region_ausente_o_distinta_rechazada(self) -> None:
        self.assertIn("IAM_WILDCARD", self._hallazgos({ARCHIVO_EXC: _statement(condicion="")}))
        distinta = 'StringEquals = { "aws:RequestedRegion" = "eu-west-1" }'
        self.assertIn("IAM_WILDCARD", self._hallazgos({ARCHIVO_EXC: _statement(condicion=distinta)}))
        otra_clave = 'StringEquals = { "aws:SourceVpc" = "vpc-1" }'
        self.assertIn("IAM_WILDCARD", self._hallazgos({ARCHIVO_EXC: _statement(condicion=otra_clave)}))
        extra = 'StringEquals = { "aws:RequestedRegion" = "us-east-2", "aws:SourceVpc" = "vpc-1" }'
        self.assertIn("IAM_WILDCARD", self._hallazgos({ARCHIVO_EXC: _statement(condicion=extra)}))

    def test_effect_deny_o_clave_extra_rechazados(self) -> None:
        self.assertIn("IAM_WILDCARD", self._hallazgos({ARCHIVO_EXC: _statement(efecto="Deny")}))
        self.assertIn("IAM_WILDCARD", self._hallazgos({ARCHIVO_EXC: _statement(extra='NotAction = ["s3:*"]')}))

    def test_excepcion_copiada_a_otro_archivo_rechazada(self) -> None:
        for ruta in ("modules/iam/otro.tf", "modules/otro/oidc_prueba.tf", "oidc_prueba.tf"):
            self.assertIn("IAM_WILDCARD", self._hallazgos({ruta: _statement()}), ruta)

    def test_otro_statement_con_resource_comodin_en_el_mismo_archivo_rechazado(self) -> None:
        otro = _statement(accion='"s3:GetObject"')
        self.assertIn("IAM_WILDCARD", self._hallazgos({ARCHIVO_EXC: _statement() + otro}))

    def test_el_mismo_statement_repetido_solo_se_admite_una_vez(self) -> None:
        self.assertIn("IAM_WILDCARD", self._hallazgos({ARCHIVO_EXC: _statement() + _statement()}))

    def test_resource_comodin_escalar_o_interpolado_falla_cerrado(self) -> None:
        escalar = _statement().replace('Resource = ["*"]', 'Resource = "*"')
        self.assertEqual(self._hallazgos({ARCHIVO_EXC: escalar}), [])
        interpolado = _statement(extra='Description = "${local.nombre}"')
        self.assertIn("IAM_WILDCARD", self._hallazgos({ARCHIVO_EXC: interpolado}))

    def test_mismo_statement_en_otro_recurso_del_mismo_archivo_rechazado(self) -> None:
        otro_nombre = _statement().replace('"oidc_prueba_ro"', '"otro"')
        self.assertIn("IAM_WILDCARD", self._hallazgos({ARCHIVO_EXC: otro_nombre}))
        otro_tipo = _statement().replace('"aws_iam_role_policy"', '"aws_iam_policy"')
        self.assertIn("IAM_WILDCARD", self._hallazgos({ARCHIVO_EXC: otro_tipo}))
        autorizado_y_copia = _statement() + _statement().replace('"oidc_prueba_ro"', '"copia"')
        self.assertIn("IAM_WILDCARD", self._hallazgos({ARCHIVO_EXC: autorizado_y_copia}))

    def test_clave_duplicada_en_el_statement_rechazada(self) -> None:
        for dup in ('Effect = "Allow"', 'Resource = ["*"]', 'Action = ["autoscaling:DescribeAutoScalingGroups"]'):
            self.assertIn("IAM_WILDCARD", self._hallazgos({ARCHIVO_EXC: _statement(extra=dup)}), dup)

    def test_condicion_duplicada_rechazada(self) -> None:
        extra = 'Condition = { StringEquals = { "aws:RequestedRegion" = "eu-west-1" } }'
        self.assertIn("IAM_WILDCARD", self._hallazgos({ARCHIVO_EXC: _statement(extra=extra)}))

    def test_dos_statements_en_la_misma_policy_rechazado(self) -> None:
        dos = _statement().replace("    }]\n  })", "    }, {\n      Effect = \"Allow\"\n      Action = [\"s3:GetObject\"]\n      Resource = [\"arn:aws:s3:::x/*\"]\n    }]\n  })")
        self.assertIn("{\n      Effect", dos)
        self.assertIn("IAM_WILDCARD", self._hallazgos({ARCHIVO_EXC: dos}))

    def test_claves_extra_en_el_documento_o_en_el_recurso_rechazadas(self) -> None:
        extra_doc = _statement().replace('Version = "2012-10-17"', 'Version = "2012-10-17"\n    Id = "x"')
        self.assertIn("IAM_WILDCARD", self._hallazgos({ARCHIVO_EXC: extra_doc}))
        extra_recurso = _statement().replace("  policy = jsonencode", "  tags = {}\n  policy = jsonencode")
        self.assertIn("IAM_WILDCARD", self._hallazgos({ARCHIVO_EXC: extra_recurso}))

    def test_policy_que_no_es_jsonencode_directo_rechazada(self) -> None:
        indirecto = _statement().replace("policy = jsonencode(", "policy = format(\"%s\", jsonencode(").replace("  })\n}", "  }))\n}")
        self.assertIn("IAM_WILDCARD", self._hallazgos({ARCHIVO_EXC: indirecto}))

    def test_el_archivo_real_del_repositorio_pasa_el_escaner(self) -> None:
        raiz = Path(__file__).resolve().parents[2] / "infra" / "terraform"
        salida = Path(tempfile.mkdtemp(prefix="iac-real-")) / "s.json"
        _ejecutar(raiz, json_salida=salida)
        self.assertNotIn("IAM_WILDCARD", _reglas(salida))

    def test_regresion_kms_key_policy_sigue_exenta_y_action_comodin_sigue_fallando(self) -> None:
        kms = """
data "aws_iam_policy_document" "k" {
  statement {
    actions   = ["kms:Decrypt"]
    resources = ["*"]
  }
}
resource "aws_kms_key" "k" { policy = data.aws_iam_policy_document.k.json }
"""
        self.assertNotIn("IAM_WILDCARD", self._hallazgos({"modules/kms/main.tf": kms}))
        self.assertIn("IAM_WILDCARD", self._hallazgos({"modules/kms/main.tf": kms.replace('"kms:Decrypt"', '"*"')}))


if __name__ == "__main__":
    unittest.main()
