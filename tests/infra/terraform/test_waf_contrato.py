"""Contrato H09-2: WAF, TLS condicionado, HSTS y protección de borrado.

Análisis **estructural** por bloques con conteo de llaves (no búsqueda de cadenas
sueltas): un atributo en el bloque equivocado no pasa la prueba. `terraform
validate` no evalúa preconditions ni relaciones entre módulos; esto cubre lo que
el validador no ve. La verificación real en AWS es `NOT_RUN`.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
MODULO_WAF = RAIZ / "infra" / "terraform" / "modules" / "waf"
MODULO_BAL = RAIZ / "infra" / "terraform" / "modules" / "balanceo"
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
    """Todos los bloques que empiezan por `cabecera {` (admite `dynamic "x"`)."""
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


class ModuloWaf(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.main = _leer(MODULO_WAF / "main.tf")
        cls.vars = _leer(MODULO_WAF / "variables.tf")
        cls.outs = _leer(MODULO_WAF / "outputs.tf")
        cls.recursos = recursos(cls.main)
        cls.variables = variables(cls.vars)

    def test_provider_alias_global_declarado(self) -> None:
        bloque_terraform = bloque(self.main, "terraform")
        self.assertIn("configuration_aliases", bloque_terraform)
        self.assertIn("aws.global", bloque_terraform)

    def test_webacl_scope_y_default_allow(self) -> None:
        cuerpo = self.recursos[("aws_wafv2_web_acl", "principal")]
        attrs = atributos(cuerpo)
        self.assertEqual(attrs.get("provider"), "aws.global")
        self.assertEqual(attrs.get("scope"), "var.scope")
        self.assertEqual(attrs.get("name"), '"${local.nombre}-api"')
        self.assertIn("allow {}", bloque(cuerpo, "default_action"))

    def test_reglas_declaradas(self) -> None:
        cuerpo = self.recursos[("aws_wafv2_web_acl", "principal")]
        # Rate-based declarada en el recurso, con su nombre y su statement.
        self.assertRegex(cuerpo, r'name\s*=\s*"rate-limit-ip"')
        self.assertIn("rate_based_statement", cuerpo)
        # Las reglas administradas viven en `locals.reglas_gestionadas` y el
        # recurso las instancia con `rule.value.nombre`; no se acepta otro catálogo.
        nombres = sorted(set(re.findall(r'"(AWSManagedRules[A-Za-z]+)"', self.main)))
        self.assertEqual(
            nombres,
            ["AWSManagedRulesCommonRuleSet", "AWSManagedRulesKnownBadInputsRuleSet"],
        )
        self.assertIn("managed_rule_group_statement", cuerpo)
        self.assertRegex(cuerpo, r'name\s*=\s*rule\.value\.nombre')
        self.assertIn('vendor_name = "AWS"', cuerpo)

    def test_modo_count_por_defecto(self) -> None:
        self.assertRegex(self.variables["modo"], r'default\s*=\s*"count"')
        cuerpo = self.recursos[("aws_wafv2_web_acl", "principal")]
        self.assertIn("local.bloqueo", cuerpo)
        # Ambas acciones existen y están condicionadas por el modo
        self.assertGreaterEqual(len(bloques(cuerpo, 'dynamic "action"')), 2)
        self.assertIn("count {}", cuerpo)
        self.assertIn("block {}", cuerpo)

    def test_rate_limit_condicional_por_scope(self) -> None:
        cuerpo = self.recursos[("aws_wafv2_web_acl", "principal")]
        limite = bloque(cuerpo, "rate_based_statement")
        attrs = atributos(limite)
        self.assertEqual(attrs.get("limit"), "var.rate_limit")
        self.assertIn("FORWARDED_IP", attrs.get("aggregate_key_type", ""))
        # forwarded_ip_config sólo se emite fuera de CLOUDFRONT
        self.assertIn("local.es_global ? [] : [1]", limite)
        forwarded = bloque(limite, "content {")
        self.assertIn("var.forwarded_ip_header", forwarded)
        self.assertIn("var.fallback_behavior", forwarded)

    def test_metricas_y_muestreo(self) -> None:
        cuerpo = self.recursos[("aws_wafv2_web_acl", "principal")]
        visibilidades = bloques(cuerpo, "visibility_config")
        # ACL + rate (2) + reglas dinámicas (una plantilla)
        self.assertGreaterEqual(len(visibilidades), 3)
        for vis in visibilidades:
            self.assertIn("cloudwatch_metrics_enabled = true", vis)
            self.assertIn("var.muestrear_solicitudes", vis)

    def test_logging_deshabilitado_por_defecto_y_redactado(self) -> None:
        self.assertRegex(self.variables["habilitar_logging"], r"default\s*=\s*false")
        self.assertIn('name              = "aws-waf-logs-${local.nombre}"', self.main)
        for tipo, nombre in (("aws_wafv2_web_acl_logging_configuration", "global"), ("aws_wafv2_web_acl_logging_configuration", "regional")):
            cuerpo = self.recursos[(tipo, nombre)]
            self.assertIn('name = "authorization"', cuerpo)
            self.assertIn("var.habilitar_logging", cuerpo)

    def test_preconditions_de_seguridad(self) -> None:
        cuerpo = self.recursos[("terraform_data", "validacion_waf")]
        self.assertIn('contains(["CLOUDFRONT", "REGIONAL"], var.scope)', cuerpo)
        self.assertIn('var.region_global == "us-east-1"', cuerpo)
        self.assertIn('contains(["count", "block"], var.modo)', cuerpo)
        self.assertIn("var.rate_limit >= 100", cuerpo)
        self.assertIn("var.forwarded_ip_header", cuerpo)

    def test_estado_no_aplicado(self) -> None:
        self.assertIn("WAF_DECLARADO_NO_APLICADO", self.outs)
        self.assertIn("aws_wafv2_web_acl", self.main)


class BalanceoIntegracion(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.main = _leer(MODULO_BAL / "main.tf")
        cls.vars = _leer(MODULO_BAL / "variables.tf")
        cls.outs = _leer(MODULO_BAL / "outputs.tf")
        cls.recursos = recursos(cls.main)
        cls.variables = variables(cls.vars)
        cls.distribucion = cls.recursos[("aws_cloudfront_distribution", "api")]

    def test_distribucion_asocia_waf_sin_ciclo(self) -> None:
        attrs = atributos(self.distribucion)
        self.assertEqual(attrs.get("web_acl_id"), "var.web_acl_arn")
        # Sin valor por defecto: cada instanciación decide; no se puede omitir.
        self.assertNotIn("default", self.variables["web_acl_arn"])

    def test_aliases_y_certificado_condicionados(self) -> None:
        attrs = atributos(self.distribucion)
        self.assertEqual(attrs.get("aliases"), "var.dominios_alternativos")
        certs = bloques(self.distribucion, 'dynamic "viewer_certificate"')
        self.assertEqual(len(certs), 2)
        por_defecto = [c for c in certs if "cloudfront_default_certificate" in c]
        acm = [c for c in certs if "acm_certificate_arn" in c]
        self.assertEqual(len(por_defecto), 1)
        self.assertEqual(len(acm), 1)
        self.assertIn("var.certificado_acm_arn == \"\" ? [1] : []", por_defecto[0])
        self.assertIn("var.certificado_acm_arn == \"\" ? [] : [1]", acm[0])
        self.assertIn('ssl_support_method       = "sni-only"', acm[0])
        self.assertIn("minimum_protocol_version = var.minimum_protocol_version", acm[0])

    def test_tls_condicionado_preconditions(self) -> None:
        cuerpo = self.recursos[("terraform_data", "validacion_balanceo")]
        self.assertIn("length(var.dominios_alternativos) == 0", cuerpo)
        self.assertIn("arn:aws[a-z-]*:acm:us-east-1", cuerpo)
        self.assertIn("length(var.dominios_alternativos) > 0", cuerpo)
        self.assertIn('contains(["TLSv1.2_2021", "TLSv1.2_2019", "TLSv1.2_2018"], var.minimum_protocol_version)', cuerpo)

    def test_hsts_administrado(self) -> None:
        self.assertIn('name  = "Managed-SecurityHeadersPolicy"', self.main)
        attrs = atributos(bloque(self.distribucion, "default_cache_behavior"))
        self.assertEqual(attrs.get("response_headers_policy_id"), "var.habilitar_hsts ? data.aws_cloudfront_response_headers_policy.seguridad[0].id : null")
        self.assertRegex(self.variables["habilitar_hsts"], r"default\s*=\s*true")

    def test_deletion_protection_alb(self) -> None:
        attrs = atributos(self.recursos[("aws_lb", "principal")])
        self.assertEqual(attrs.get("enable_deletion_protection"), "var.proteccion_borrado_alb")
        self.assertRegex(self.variables["proteccion_borrado_alb"], r"default\s*=\s*true")

    def test_endurecimiento_alb_declarado(self) -> None:
        attrs = atributos(self.recursos[("aws_lb", "principal")])
        self.assertEqual(attrs.get("drop_invalid_header_fields"), "true")
        self.assertEqual(attrs.get("internal"), "true")
        self.assertEqual(attrs.get("desync_mitigation_mode"), '"defensive"')
        self.assertEqual(attrs.get("xff_header_processing_mode"), '"append"')

    def test_certificado_por_defecto_sin_alias(self) -> None:
        self.assertRegex(self.variables["certificado_acm_arn"], r'default\s*=\s*""')
        self.assertRegex(self.variables["dominios_alternativos"], r"default\s*=\s*\[\]")
        self.assertRegex(self.variables["minimum_protocol_version"], r'default\s*=\s*"TLSv1.2_2021"')


class EntornoH08I(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.main = _leer(ENV / "main.tf")
        cls.vars = _leer(ENV / "variables.tf")
        cls.variables = variables(cls.vars)

    def test_provider_us_east_1(self) -> None:
        coincidencias = re.findall(r'provider\s+"aws"\s*\{\s*\n\s*alias\s*=\s*"us_east_1"\s*\n\s*region\s*=\s*"us-east-1"', self.main)
        self.assertEqual(len(coincidencias), 1)

    def test_modulo_waf_con_providers(self) -> None:
        cuerpo = bloque(self.main, 'module "waf"')
        self.assertIn("aws.global = aws.us_east_1", cuerpo)
        self.assertIn("aws        = aws", cuerpo)
        self.assertIn("var.waf_modo", cuerpo)
        self.assertIn("var.waf_rate_limit", cuerpo)

    def test_asociacion_cloudfront_y_regional(self) -> None:
        modulo_balanceo = bloque(self.main, 'module "balanceo"')
        self.assertIn('var.waf_habilitado && var.waf_scope == "CLOUDFRONT" ? module.waf.arn : ""', modulo_balanceo)
        # terraform fmt alinea los `=`; se acepta cualquier espaciado.
        self.assertRegex(modulo_balanceo, r"proteccion_borrado_alb\s*=\s*var\.alb_proteccion_borrado")
        asociacion = recursos(self.main)[("aws_wafv2_web_acl_association", "alb")]
        attrs = atributos(asociacion)
        self.assertEqual(attrs.get("count"), 'var.waf_habilitado && var.waf_scope == "REGIONAL" && var.desplegar_aplicacion ? 1 : 0')
        self.assertEqual(attrs.get("resource_arn"), "module.balanceo[0].alb_arn")
        self.assertEqual(attrs.get("web_acl_arn"), "module.waf.arn")

    def test_waf_habilitado_en_count(self) -> None:
        self.assertRegex(self.variables["waf_habilitado"], r"default\s*=\s*true")
        self.assertRegex(self.variables["waf_scope"], r'default\s*=\s*"CLOUDFRONT"')
        self.assertRegex(self.variables["waf_modo"], r'default\s*=\s*"count"')
        self.assertRegex(self.variables["waf_logging_habilitado"], r"default\s*=\s*false")

    def test_proteccion_borrado_por_defecto(self) -> None:
        self.assertRegex(self.variables["alb_proteccion_borrado"], r"default\s*=\s*true")

    def test_tls_deshabilitado_por_defecto(self) -> None:
        self.assertRegex(self.variables["cloudfront_certificado_acm_arn"], r'default\s*=\s*""')
        self.assertRegex(self.variables["cloudfront_dominios_alternativos"], r"default\s*=\s*\[\]")
        self.assertRegex(self.variables["cloudfront_minimum_protocol_version"], r'default\s*=\s*"TLSv1.2_2021"')


if __name__ == "__main__":
    unittest.main()
