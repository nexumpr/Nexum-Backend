"""Contrato del logging de WAF opt-in con redacción (H09 final sprint, Q24).

Cubre lo que `terraform validate` no ve: que el logging esté **deshabilitado por
defecto**, que al activarse use el prefijo obligatorio `aws-waf-logs-`, que
redacte credenciales y query strings sensibles, y que **no** cambie el modo de
las reglas (siguen en `Count`). La verificación real en AWS es `NOT_RUN`: estas
pruebas son estáticas sobre el código Terraform.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
MODULO_WAF = RAIZ / "infra" / "terraform" / "modules" / "waf"
ENV = RAIZ / "infra" / "terraform" / "envs" / "h08i"


def _leer(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def _sin_comentarios(texto: str) -> str:
    salida, i, en_cadena = [], 0, False
    while i < len(texto):
        c = texto[i]
        if c == '"' and (i == 0 or texto[i - 1] != "\\"):
            en_cadena = not en_cadena
        if not en_cadena and c == "#":
            while i < len(texto) and texto[i] != "\n":
                i += 1
            continue
        if not en_cadena and texto.startswith("//", i):
            while i < len(texto) and texto[i] != "\n":
                i += 1
            continue
        salida.append(c)
        i += 1
    return "".join(salida)


def _cuerpo(limpio: str, apertura: int) -> str:
    nivel = 0
    for pos in range(apertura, len(limpio)):
        if limpio[pos] == "{":
            nivel += 1
        elif limpio[pos] == "}":
            nivel -= 1
            if nivel == 0:
                return limpio[apertura + 1 : pos]
    raise AssertionError("bloque sin cierre")


def bloques(texto: str, cabecera: str) -> list[str]:
    limpio = _sin_comentarios(texto)
    base = cabecera.rstrip().rstrip("{").rstrip()
    encontrados = []
    for m in re.finditer(re.escape(base) + r"\s*\{", limpio):
        apertura = limpio.index("{", m.start() + len(base))
        encontrados.append(_cuerpo(limpio, apertura))
    return encontrados


def bloque(texto: str, cabecera: str) -> str:
    encontrados = bloques(texto, cabecera)
    if not encontrados:
        raise AssertionError(f"no se encontró el bloque {cabecera!r}")
    return encontrados[0]


def atributos(cuerpo: str) -> dict[str, str]:
    resultado, nivel = {}, 0
    for linea in cuerpo.splitlines():
        limpia = linea.strip()
        if nivel == 0 and re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*\s*=", limpia):
            clave, valor = limpia.split("=", 1)
            resultado[clave.strip()] = valor.split("#")[0].strip()
            continue
        nivel += limpia.count("{") - limpia.count("}")
    return resultado


def recursos(texto: str) -> dict[tuple[str, str], str]:
    limpio = _sin_comentarios(texto)
    encontrados = {}
    for m in re.finditer(r'resource\s+"([a-z0-9_]+)"\s+"([a-zA-Z0-9_-]+)"\s*\{', limpio):
        encontrados[(m.group(1), m.group(2))] = _cuerpo(limpio, limpio.index("{", m.end() - 1))
    return encontrados


def variables(texto: str) -> dict[str, str]:
    limpio = _sin_comentarios(texto)
    encontrados = {}
    for m in re.finditer(r'variable\s+"([a-zA-Z0-9_-]+)"\s*\{', limpio):
        encontrados[m.group(1)] = _cuerpo(limpio, limpio.index("{", m.end() - 1))
    return encontrados


class WafLoggingOptIn(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.main = _leer(MODULO_WAF / "main.tf")
        cls.vars = _leer(MODULO_WAF / "variables.tf")
        cls.outs = _leer(MODULO_WAF / "outputs.tf")
        cls.env_main = _leer(ENV / "main.tf")
        cls.env_vars = _leer(ENV / "variables.tf")
        cls.recursos = recursos(cls.main)
        cls.variables = variables(cls.vars)
        cls.env_variables = variables(cls.env_vars)

    # 1 ------------------------------------------------------------------
    def test_default_false_no_crea_recursos_de_logging(self) -> None:
        self.assertRegex(self.variables["habilitar_logging_waf"], r"default\s*=\s*false")
        for nombre in ("waf_global", "waf_regional"):
            log_group = self.recursos[("aws_cloudwatch_log_group", nombre)]
            self.assertIn("var.habilitar_logging_waf", log_group)
            self.assertIn("? 1 : 0", log_group)
        for nombre in ("global", "regional"):
            config = self.recursos[("aws_wafv2_web_acl_logging_configuration", nombre)]
            self.assertIn("var.habilitar_logging_waf", config)
        # El entorno tampoco lo activa por defecto.
        self.assertRegex(self.env_variables["waf_logging_habilitado"], r"default\s*=\s*false")
        self.assertRegex(self.env_main, r"habilitar_logging_waf\s*=\s*var\.waf_logging_habilitado")

    # 2 ------------------------------------------------------------------
    def test_log_group_prefijo_obligatorio_retencion_y_skip_destroy(self) -> None:
        for nombre in ("waf_global", "waf_regional"):
            attrs = atributos(self.recursos[("aws_cloudwatch_log_group", nombre)])
            self.assertEqual(attrs.get("name"), '"aws-waf-logs-${local.nombre}"')
            self.assertEqual(attrs.get("retention_in_days"), "var.retencion_logging_dias")
            self.assertEqual(attrs.get("skip_destroy"), "var.logging_waf_skip_destroy")
        self.assertRegex(self.variables["retencion_logging_dias"], r"default\s*=\s*7")
        self.assertRegex(self.variables["logging_waf_skip_destroy"], r"default\s*=\s*false")

    # 3 ------------------------------------------------------------------
    def test_redaccion_de_credenciales_siempre(self) -> None:
        coincidencia = re.search(r"cabeceras_redactadas\s*=\s*\[(.*?)\]", self.main, re.S)
        self.assertIsNotNone(coincidencia)
        cabeceras = coincidencia.group(1)
        for cabecera in ("authorization", "cookie", "x-api-key"):
            self.assertIn(f'"{cabecera}"', cabeceras)
        for nombre in ("global", "regional"):
            config = self.recursos[("aws_wafv2_web_acl_logging_configuration", nombre)]
            redacted = bloque(config, 'dynamic "redacted_fields"')
            self.assertIn("local.cabeceras_redactadas", redacted)
            # Un bloque `redacted_fields` por cabecera: aws 5.100.0 admite como
            # maximo un `single_header` por bloque, asi que no puede ser dinamico
            # dentro de un unico bloque.
            self.assertIn("single_header {", redacted)

    # 4 ------------------------------------------------------------------
    def test_query_strings_no_son_redactables_por_nombre(self) -> None:
        """aws 5.100.0 no expone `single_query_argument`: se declara el limite.

        Redactar la query completa ocultaria diagnostico no sensible, asi que no
        se usa `query_string {}`. La proteccion real es no transportar secretos
        en la query, que el contrato ya prohibe.
        """
        self.assertIn("single_query_argument", self.main)  # limite documentado
        for nombre in ("global", "regional"):
            config = self.recursos[("aws_wafv2_web_acl_logging_configuration", nombre)]
            redacted = bloque(config, 'dynamic "redacted_fields"')
            self.assertNotIn("single_query_argument", redacted)
            self.assertNotIn("query_string {", redacted)

    # 5 ------------------------------------------------------------------
    def test_destino_cloudwatch_y_provider_global(self) -> None:
        global_cfg = self.recursos[("aws_wafv2_web_acl_logging_configuration", "global")]
        self.assertEqual(atributos(global_cfg).get("provider"), "aws.global")
        self.assertIn("aws_cloudwatch_log_group.waf_global[0].arn", global_cfg)
        regional_cfg = self.recursos[("aws_wafv2_web_acl_logging_configuration", "regional")]
        self.assertIn("aws_cloudwatch_log_group.waf_regional[0].arn", regional_cfg)
        for config in (global_cfg, regional_cfg):
            self.assertNotIn("s3", config.lower())
            self.assertNotIn("firehose", config.lower())

    # 6 ------------------------------------------------------------------
    def test_reglas_siguen_en_count(self) -> None:
        self.assertRegex(self.variables["modo"], r"default\s*=\s*\"count\"")
        self.assertRegex(self.variables["waf_rate_limit_bloquea"], r"default\s*=\s*false")
        self.assertRegex(self.env_variables["waf_rate_limit_bloquea"], r"default\s*=\s*false")
        acl = self.recursos[("aws_wafv2_web_acl", "principal")]
        self.assertIn('local.modo_rate_limit == "block" ? [] : [1]', acl)
        self.assertIn("for_each = local.reglas_gestionadas", acl)
        for regla in ("common", "bad-inputs"):
            self.assertIn(f'clave = "{regla}"', self.main)
        # Ninguna regla declara `block` como modo literal: el default es Count y
        # el logging no toca acciones.
        self.assertNotIn('modo     = "block"', acl)
        # Las reglas gestionadas se resuelven en `locals`, no en el recurso.
        self.assertIn('coalesce(var.modo_common, var.modo)', self.main)
        self.assertIn('coalesce(var.modo_bad_inputs, var.modo)', self.main)

    # 7 ------------------------------------------------------------------
    def test_skip_destroy_coherente_con_logging(self) -> None:
        guardas = self.recursos[("terraform_data", "validacion_waf")]
        self.assertIn("!var.logging_waf_skip_destroy || var.habilitar_logging_waf", guardas)
        self.assertIn("logging_waf_skip_destroy=true exige habilitar_logging_waf=true", guardas)
        self.assertRegex(self.env_variables["waf_logging_skip_destroy"], r"default\s*=\s*false")
        self.assertIn("!var.waf_logging_skip_destroy || var.waf_logging_habilitado", self.env_variables["waf_logging_skip_destroy"])

    # 8 ------------------------------------------------------------------
    def test_sin_resource_policy_duplicada(self) -> None:
        """AWS WAF crea la resource policy del log group; no se duplica."""
        tipos = {tipo for tipo, _ in self.recursos}
        self.assertNotIn("aws_cloudwatch_log_resource_policy", tipos)
        self.assertIn("PutLoggingConfiguration", self.main)

    # 9 ------------------------------------------------------------------
    def test_salida_expone_redaccion_y_coste(self) -> None:
        logging_out = bloque(self.outs, 'output "logging"')
        self.assertIn("local.cabeceras_redactadas", logging_out)
        self.assertIn("var.redactar_query_strings_waf", logging_out)
        self.assertIn("VARIABLE_NO_PRESUPUESTADO", logging_out)


if __name__ == "__main__":
    unittest.main()
