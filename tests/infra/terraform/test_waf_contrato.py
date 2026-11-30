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
        # H09-90: el modo se decide POR REGLA, no por un único `local.bloqueo`.
        self.assertIn("local.modo_rate_limit", cuerpo)
        self.assertIn("rule.value.modo", cuerpo)
        self.assertNotIn("local.bloqueo", cuerpo)
        # Ambas acciones existen y están condicionadas por el modo
        self.assertGreaterEqual(len(bloques(cuerpo, 'dynamic "action"')), 2)
        self.assertIn("count {}", cuerpo)
        self.assertIn("block {}", cuerpo)

    def test_modo_independiente_por_regla(self) -> None:
        """H09-90 §5: Block gradual, una regla a la vez."""
        # Las tres variables existen, son nullables y validan count/block.
        for nombre in ("modo_rate_limit", "modo_common", "modo_bad_inputs"):
            texto = self.variables[nombre]
            self.assertIn("default     = null", texto, nombre)
            self.assertIn('contains(["count", "block"]', texto, nombre)
            # Validación null-safe: condicional (evalúa sólo la rama elegida),
            # no `||`, que depende del cortocircuito de HCL con null.
            self.assertIn("== null ? true :", texto, nombre)
            self.assertNotIn("== null ||", texto, nombre)

        cuerpo = self.recursos[("aws_wafv2_web_acl", "principal")]
        # rate-limit-ip usa su propio modo
        self.assertIn('local.modo_rate_limit == "block"', cuerpo)
        # las gestionadas usan el modo de cada elemento de la lista
        self.assertIn('rule.value.modo == "block"', cuerpo)

        modulo = self.variables["modo_rate_limit"]
        self.assertIn("hereda", modulo, "herencia documentada de var.modo")

    def test_modos_efectivos_en_invariantes_y_outputs(self) -> None:
        """La evidencia no puede depender de una única cadena global."""
        cuerpo = self.recursos[("terraform_data", "validacion_waf")]
        self.assertIn("local.modo_efectivo", cuerpo)
        self.assertIn("alltrue", cuerpo)  # precondition de defensa en profundidad
        self.assertIn('output "modos_efectivos"', self.outs)
        self.assertIn("local.modo_efectivo", self.outs)
        # La descripción de la WebACL refleja los tres modos efectivos, no var.modo.
        acl = self.recursos[("aws_wafv2_web_acl", "principal")]
        self.assertIn("local.modo_rate_limit", atributos(acl).get("description", ""))
        self.assertIn("local.modo_common", atributos(acl).get("description", ""))
        self.assertIn("local.modo_bad_inputs", atributos(acl).get("description", ""))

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
        self.assertRegex(self.variables["habilitar_logging_waf"], r"default\s*=\s*false")
        self.assertIn('name              = "aws-waf-logs-${local.nombre}"', self.main)
        for tipo, nombre in (("aws_wafv2_web_acl_logging_configuration", "global"), ("aws_wafv2_web_acl_logging_configuration", "regional")):
            cuerpo = self.recursos[(tipo, nombre)]
            self.assertIn("local.cabeceras_redactadas", cuerpo)
            # aws 5.100.0 no expone `single_query_argument`: la query no se
            # redacta por nombre y la limitacion queda declarada.
            self.assertIn("single_query_argument", self.main)
            self.assertIn("var.habilitar_logging_waf", cuerpo)

    def test_input_no_incluye_interruptor_para_no_generar_diff_local(self) -> None:
        """El interruptor no debe entrar en el input de terraform_data.

        Si entra, el primer plan tras fusionar el soporte propone un update
        local ajeno a la release (observado en Fase D). La variable sigue
        validada por la precondition y por `local.modo_rate_limit`.
        """
        cuerpo = self.recursos[("terraform_data", "validacion_waf")]
        self.assertNotIn("rate_limit_bloquea =", cuerpo)
        self.assertIn(
            'var.waf_rate_limit_bloquea ? "block" : coalesce(var.modo_rate_limit, var.modo)',
            self.main,
        )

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


class OverridesWafEnElEntorno(unittest.TestCase):
    """H09-90 §5: defaults seguros para las gestionadas; rate-limit con interruptor explicito."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.vars = variables(_leer(ENV / "variables.tf"))
        cls.main = _leer(ENV / "main.tf")

    def test_defaults_nulos_heredan_el_modo_vigente(self) -> None:
        """Las tres siguen null; el pase de rate-limit se controla con su booleano."""
        self.assertRegex(self.vars["waf_modo"], r'default\s*=\s*"count"')
        for nombre in ("waf_modo_rate_limit", "waf_modo_common", "waf_modo_bad_inputs"):
            texto = self.vars[nombre]
            self.assertIn("default     = null", texto, nombre)
            self.assertNotIn('default     = "block"', texto, nombre)
            self.assertIn("== null ? true :", texto, nombre)

    def test_entorno_pasa_los_tres_overrides_al_modulo(self) -> None:
        modulo = self.main.split('module "waf"', 1)[1].split("\n}", 1)[0]
        # `terraform fmt` realinea el bloque al anadir claves mas largas, asi que
        # la asercion tolera cualquier separacion antes del `=`.
        for atributo in (
            "modo_rate_limit",
            "modo_common",
            "modo_bad_inputs",
            "modo",
        ):
            self.assertRegex(
                modulo, rf"(?m)^\s*{atributo}\s*=\s*var\.waf_{atributo}\s*$"
            )

    def test_output_del_entorno_expone_modos_efectivos(self) -> None:
        self.assertIn("modos_efectivos = module.waf.modos_efectivos", self.main)

    def test_banco_terraform_cubre_la_matriz_de_modos(self) -> None:
        banco = RAIZ / "tests" / "fixtures" / "terraform" / "waf_modos"
        self.assertTrue((banco / "main.tf").is_file())
        self.assertTrue((banco / "waf_modos.tftest.hcl").is_file())
        texto = _leer(banco / "waf_modos.tftest.hcl")
        for caso in (
            "omitidas_heredan_count",
            "null_explicito_hereda",
            "count_explicito",
            "rate_limit_block_gestionadas_count",
            "block_global",
            "global_block_con_override_count",
            "invalido_rechazado",
            "invalido_gestionada_rechazado",
        ):
            self.assertIn(caso, texto)
        # Instancia el módulo real, no una copia de las expresiones.
        self.assertIn('source = "../../../../infra/terraform/modules/waf"', _leer(banco / "main.tf"))

    def test_ci_ejecuta_el_banco_de_modos(self) -> None:
        workflow = _leer(RAIZ / ".github" / "workflows" / "go-backend.yml")
        self.assertIn("Matriz de modos WAF (terraform test)", workflow)
        self.assertIn("working-directory: tests/fixtures/terraform/waf_modos", workflow)
        self.assertIn("terraform test", workflow)


class RateLimitBlockReversible(unittest.TestCase):
    """Pase reversible de `rate-limit-ip` a Block: una variable, cero efectos colaterales.

    El bloque `action` se emite con `dynamic` complementarios sobre
    `local.modo_rate_limit`, de modo que `waf_rate_limit_bloquea = true` produce
    exactamente `block {}` y `false` deja `count {}`. Las gestionadas y el
    `default_action` no consultan el interruptor.
    """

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
        cls.acl = cls.recursos[("aws_wafv2_web_acl", "principal")]

    def test_interruptor_con_defecto_count(self) -> None:
        texto = self.variables["waf_rate_limit_bloquea"]
        self.assertIn("type        = bool", texto)
        self.assertIn("default     = false", texto)

    def test_entorno_no_activa_el_bloqueo_por_defecto(self) -> None:
        # Fusionar el soporte no debe activar WAF Block: el siguiente plan (por
        # ejemplo la revocacion de Redis) heredaria el default y cambiaria el
        # modo efectivo sin Gate propio. La activacion exige tfvars de custodia.
        texto = self.env_variables["waf_rate_limit_bloquea"]
        self.assertIn("type        = bool", texto)
        self.assertIn("default     = false", texto)
        modulo = bloque(self.env_main, 'module "waf"')
        self.assertRegex(
            modulo, r"(?m)^\s*waf_rate_limit_bloquea\s*=\s*var\.waf_rate_limit_bloquea\s*$"
        )

    def test_precedencia_del_interruptor(self) -> None:
        self.assertIn(
            'var.waf_rate_limit_bloquea ? "block" : coalesce(var.modo_rate_limit, var.modo)',
            self.main,
        )

    def test_true_emite_block_y_false_emite_count(self) -> None:
        acciones = bloques(self.acl, 'dynamic "action"')
        self.assertEqual(len(acciones), 2)
        con_count = [a for a in acciones if "count {}" in a]
        con_block = [a for a in acciones if "block {}" in a]
        self.assertEqual(len(con_count), 1)
        self.assertEqual(len(con_block), 1)
        # Complementarios sobre el mismo modo efectivo: exactamente uno se emite.
        self.assertIn('local.modo_rate_limit == "block" ? [] : [1]', con_count[0])
        self.assertIn('local.modo_rate_limit == "block" ? [1] : []', con_block[0])
        for accion in acciones:
            self.assertNotIn("waf_rate_limit_bloquea", accion)
            self.assertNotIn("modo_common", accion)
            self.assertNotIn("modo_bad_inputs", accion)

    def test_default_action_sigue_allow(self) -> None:
        cuerpo = bloque(self.acl, "default_action")
        self.assertIn("allow {}", cuerpo)
        self.assertNotIn("block {}", cuerpo)
        self.assertNotIn("count {}", cuerpo)
        self.assertNotIn("waf_rate_limit_bloquea", cuerpo)

    def test_gestionadas_siguen_en_count_en_ambos_casos(self) -> None:
        # Sus modos efectivos solo dependen de sus overrides, nunca del interruptor.
        self.assertIn("modo_common     = coalesce(var.modo_common, var.modo)", self.main)
        self.assertIn("modo_bad_inputs = coalesce(var.modo_bad_inputs, var.modo)", self.main)
        for linea in self.main.splitlines():
            if "modo_common" in linea or "modo_bad_inputs" in linea:
                self.assertNotIn("waf_rate_limit_bloquea", linea)
        self.assertIn("modo = local.modo_common", self.main)
        self.assertIn("modo = local.modo_bad_inputs", self.main)
        overrides = bloques(self.acl, "override_action")
        self.assertEqual(len(overrides), 1)  # plantilla dinámica de las gestionadas
        self.assertIn('rule.value.modo == "block" ? [] : [1]', overrides[0])
        self.assertIn('rule.value.modo == "block" ? [1] : []', overrides[0])

    def test_limite_y_ventana_sin_cambios(self) -> None:
        rate = bloque(self.acl, "rate_based_statement")
        attrs = atributos(rate)
        self.assertEqual(attrs.get("limit"), "var.rate_limit")
        self.assertNotIn("waf_rate_limit_bloquea", rate)
        self.assertIn("aggregate_key_type", rate)
        self.assertIn("default     = 2000", self.variables["rate_limit"])
        self.assertIn("default     = 2000", self.env_variables["waf_rate_limit"])
        self.assertIn('ventana             = "300 s"', self.outs)

    def test_identidad_de_la_regla_sin_cambios(self) -> None:
        attrs = atributos(self.acl)
        self.assertEqual(attrs.get("name"), '"${local.nombre}-api"')
        self.assertEqual(attrs.get("scope"), "var.scope")
        self.assertRegex(self.acl, r'name\s*=\s*"rate-limit-ip"')
        self.assertRegex(self.acl, r"priority\s*=\s*0")

    def test_banco_terraform_cubre_el_interruptor(self) -> None:
        banco = RAIZ / "tests" / "fixtures" / "terraform" / "waf_modos" / "waf_modos.tftest.hcl"
        texto = _leer(banco)
        for caso in (
            "interruptor_rate_limit_block",
            "interruptor_apagado_rollback",
            "interruptor_prevalece_sobre_override",
        ):
            self.assertIn(caso, texto)

    def test_banco_declara_y_cablea_el_interruptor(self) -> None:
        """El fixture raíz debe declarar la variable y pasarla al módulo.

        Sin esto, `variables { waf_rate_limit_bloquea = true }` en el .tftest
        se ignora ("Value for undeclared variable") y el módulo recibe el
        default `false`: los casos 10 y 12 fallarían en `terraform test`.
        """
        fixture = RAIZ / "tests" / "fixtures" / "terraform" / "waf_modos" / "main.tf"
        texto = _leer(fixture)
        declarada = variables(texto)
        self.assertIn("waf_rate_limit_bloquea", declarada)
        self.assertIn("type    = bool", declarada["waf_rate_limit_bloquea"])
        self.assertIn("default = false", declarada["waf_rate_limit_bloquea"])
        modulo = bloque(texto, 'module "waf"')
        self.assertIn("waf_rate_limit_bloquea = var.waf_rate_limit_bloquea", modulo)


if __name__ == "__main__":
    unittest.main()
