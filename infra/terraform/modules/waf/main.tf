# H09-2 — AWS WAF para la API pública de Nexum.
#
# Motivo: el escáner IaC reporta AWS-0011 HIGH («CloudFront sin WAF») y RFC-006
# aceptaba ese riesgo de forma temporal hasta 2026-12-02. Este módulo declara el
# control en código; NO lo aplica: `terraform apply` sigue denegado y la WebACL
# no existe en AWS. Estado: WAF_DECLARADO_NO_APLICADO.
#
# Decisiones (ver sdd/_control/H08/WAF_TLS_H09_DECISION.md):
#
#  - scope CLOUDFRONT por defecto. Verificado por simulación IAM+SCP el
#    2026-11-28: `wafv2:CreateWebACL`, `AssociateWebACL`, `GetWebACL`,
#    `UpdateWebACL` y `TagResource` = allowed con
#    `aws:RequestedRegion=us-east-1` y `OrganizationsDecisionDetail=true`.
#    CloudFront termina TLS y el WAF ve la IP real del visor, sin XFF.
#  - scope REGIONAL soportado como alternativa (ALB interno). El ALB sólo ve
#    direcciones de CloudFront, así que el rate limit usa `forwarded_ip_config`
#    sobre X-Forwarded-For. Limitación declarada: AWS WAF usa la PRIMERA
#    dirección del encabezado y CloudFront añade la IP del visor al XFF que ya
#    envíe el cliente; una petición con XFF propio puede desplazar ese valor y
#    evadir la cuota por IP. Por eso CLOUDFRONT es el modo recomendado.
#  - Arranque en modo `count`: observa y mide, no bloquea. La transición a
#    `block` exige Gate, revisión de falsos positivos y un plan autorizado.
#    Desde H09-90+ el pase de `rate-limit-ip` a Block se controla con el
#    booleano reversible `waf_rate_limit_bloquea` (default `false`); el resto de
#    reglas conserva su modo independiente.
#  - Sin logging por defecto: la ingesta en CloudWatch Logs no está presupuestada
#    en I-000 ni en H09-90 (variable incremental, `NOT_VERIFIED`). Si se activa,
#    el grupo se llama `aws-waf-logs-*` (requisito de WAF) y se redacta la
#    cabecera Authorization.

terraform {
  required_version = ">= 1.10.0, < 2.0.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.72.0, < 6.0.0"
      # CloudFront exige crear la WebACL global en us-east-1; el alias lo pasa
      # la raíz (`providers = { aws.global = aws.us_east_1 }`).
      configuration_aliases = [aws.global]
    }
  }
}

locals {
  nombre        = "${var.proyecto}-${var.entorno}"
  metric_prefix = "${local.nombre}-waf"
  es_global     = var.scope == "CLOUDFRONT"
  activo        = var.habilitar

  # H09-90 §5: modo efectivo POR REGLA. `null` hereda `var.modo`, de modo que
  # el comportamiento previo se conserva cuando no se especifica nada. Así la
  # transición a Block es gradual (p.ej. rate-limit Block y gestionadas Count)
  # sin activar simultáneamente las tres reglas.
  #
  # `waf_rate_limit_bloquea` es el interruptor reversible de ESTA regla: en
  # `true` fuerza Block y prevalece sobre `var.modo_rate_limit`; en `false`
  # (por defecto) no altera nada y se hereda el modo como antes. Las reglas
  # gestionadas NO lo consultan.
  modo_rate_limit = var.waf_rate_limit_bloquea ? "block" : coalesce(var.modo_rate_limit, var.modo)
  modo_common     = coalesce(var.modo_common, var.modo)
  modo_bad_inputs = coalesce(var.modo_bad_inputs, var.modo)

  # Fuente única de verdad de los modos efectivos: alimenta las guardas, los
  # outputs y (por tanto) la evidencia de que no se declara Block global cuando
  # sólo una regla lo está.
  modo_efectivo = {
    rate_limit = local.modo_rate_limit
    common     = local.modo_common
    bad_inputs = local.modo_bad_inputs
  }

  # Reglas administradas de AWS. `vendor_name` es siempre AWS. `modo` fija el
  # override_action de cada regla de forma independiente.
  reglas_gestionadas = [
    { nombre = "AWSManagedRulesCommonRuleSet", clave = "common", prioridad = 10, metrica = "common", modo = local.modo_common },
    { nombre = "AWSManagedRulesKnownBadInputsRuleSet", clave = "bad-inputs", prioridad = 20, metrica = "badinputs", modo = local.modo_bad_inputs },
  ]

  # Etiquetas de WAF: nombre y trazabilidad de la spec. Admiten tags reales.
  etiquetas = merge(
    {
      Name = "${local.nombre}-waf"
      Spec = "H09-2-waf"
    },
    var.etiquetas
  )
}

# Guardas evaluadas por Terraform (no por `validate`, que no ejecuta preconditions).
resource "terraform_data" "validacion_waf" {
  input = {
    scope         = var.scope
    modo          = var.modo
    modo_efectivo = local.modo_efectivo
    # `waf_rate_limit_bloquea` NO forma parte del input a proposito: el
    # interruptor ya se valida en la precondition y en `local.modo_rate_limit`.
    # Incluirlo aqui generaba un update local de `terraform_data` en el primer
    # plan tras fusionar el soporte (ruido ajeno a la release y al WAF real).
    rate_limit    = var.rate_limit
    region_global = var.region_global
    logging       = var.habilitar_logging
    forwarded     = var.forwarded_ip_header
    fallback      = var.fallback_behavior
    habilitar     = var.habilitar
  }

  lifecycle {
    precondition {
      condition     = contains(["CLOUDFRONT", "REGIONAL"], var.scope)
      error_message = "scope debe ser CLOUDFRONT (WebACL global) o REGIONAL (ALB interno)."
    }

    precondition {
      condition     = var.scope != "CLOUDFRONT" || var.region_global == "us-east-1"
      error_message = "Una WebACL CLOUDFRONT debe crearse con el provider global de us-east-1 (region_global = us-east-1)."
    }

    precondition {
      condition     = contains(["count", "block"], var.modo)
      error_message = "modo debe ser 'count' (observación) o 'block' (mitigación). Empezar en count."
    }

    precondition {
      # Defensa en profundidad: los modos efectivos (tras heredar var.modo)
      # deben ser válidos, aunque las validaciones de variable ya lo imponen con
      # valores explícitos. `null` nunca llega aquí porque coalesce lo resuelve.
      condition = alltrue([
        for m in values(local.modo_efectivo) : contains(["count", "block"], m)
      ])
      error_message = "Cada modo efectivo (rate-limit, common, bad-inputs) debe ser count o block."
    }

    precondition {
      condition     = var.rate_limit >= 100 && var.rate_limit <= 2000000
      error_message = "rate_limit debe estar entre 100 y 2 000 000 de peticiones por ventana de 5 minutos."
    }

    precondition {
      condition     = var.scope == "CLOUDFRONT" || (var.forwarded_ip_header != "" && contains(["MATCH", "NO_MATCH"], var.fallback_behavior))
      error_message = "REGIONAL exige forwarded_ip_header (IP real detrás de CloudFront) y fallback MATCH/NO_MATCH."
    }

    precondition {
      condition     = !var.habilitar_logging || var.habilitar
      error_message = "No se puede habilitar logging con el WAF deshabilitado."
    }

    precondition {
      condition     = var.retencion_logging_dias >= 1 && var.retencion_logging_dias <= 30
      error_message = "retencion_logging_dias debe estar entre 1 y 30 (coste de CloudWatch Logs)."
    }
  }
}

# --- WebACL -----------------------------------------------------------------

resource "aws_wafv2_web_acl" "principal" {
  count    = local.activo ? 1 : 0
  provider = aws.global

  name = "${local.nombre}-api"
  # Caracteres permitidos por AWS WAF para `description` (sin (), $ ni llaves
  # literales): el valor renderizado solo usa letras, digitos, espacios, '=' y '-'.
  description = "Nexum API WAF H09-90 modos rate-limit=${local.modo_rate_limit} common=${local.modo_common} bad-inputs=${local.modo_bad_inputs}"
  scope       = var.scope

  default_action {
    allow {}
  }

  # Rate limiting por IP. En CLOUDFRONT se agrega por IP del visor. En REGIONAL
  # se agrega por la primera IP de X-Forwarded-For, porque el ALB sólo ve al
  # borde de CloudFront.
  rule {
    name     = "rate-limit-ip"
    priority = 0

    dynamic "action" {
      for_each = local.modo_rate_limit == "block" ? [] : [1]
      content {
        count {}
      }
    }

    dynamic "action" {
      for_each = local.modo_rate_limit == "block" ? [1] : []
      content {
        block {}
      }
    }

    statement {
      rate_based_statement {
        limit              = var.rate_limit
        aggregate_key_type = local.es_global ? "IP" : "FORWARDED_IP"

        dynamic "forwarded_ip_config" {
          for_each = local.es_global ? [] : [1]
          content {
            header_name       = var.forwarded_ip_header
            fallback_behavior = var.fallback_behavior
          }
        }
      }
    }

    visibility_config {
      cloudwatch_metrics_enabled = true
      metric_name                = "${local.metric_prefix}-rate-limit"
      sampled_requests_enabled   = var.muestrear_solicitudes
    }
  }

  # Reglas administradas de AWS. En count no bloquean; en block sí.
  dynamic "rule" {
    for_each = local.reglas_gestionadas
    content {
      name     = rule.value.clave
      priority = rule.value.prioridad

      override_action {
        dynamic "count" {
          for_each = rule.value.modo == "block" ? [] : [1]
          content {}
        }

        dynamic "none" {
          for_each = rule.value.modo == "block" ? [1] : []
          content {}
        }
      }

      statement {
        managed_rule_group_statement {
          name        = rule.value.nombre
          vendor_name = "AWS"
        }
      }

      visibility_config {
        cloudwatch_metrics_enabled = true
        metric_name                = "${local.metric_prefix}-${rule.value.metrica}"
        sampled_requests_enabled   = var.muestrear_solicitudes
      }
    }
  }

  visibility_config {
    cloudwatch_metrics_enabled = true
    metric_name                = "${local.metric_prefix}-acl"
    sampled_requests_enabled   = var.muestrear_solicitudes
  }

  tags = local.etiquetas
}

# --- Logging (opt-in, coste no presupuestado) --------------------------------

# WAF exige que el log group se llame `aws-waf-logs-*` y viva en la misma región
# que la WebACL. Por eso hay una variante global (us-east-1) y otra regional.
resource "aws_cloudwatch_log_group" "waf_global" {
  count    = local.activo && var.habilitar_logging && local.es_global ? 1 : 0
  provider = aws.global

  name              = "aws-waf-logs-${local.nombre}"
  retention_in_days = var.retencion_logging_dias
  tags              = local.etiquetas
}

resource "aws_cloudwatch_log_group" "waf_regional" {
  count = local.activo && var.habilitar_logging && !local.es_global ? 1 : 0

  name              = "aws-waf-logs-${local.nombre}"
  retention_in_days = var.retencion_logging_dias
  tags              = local.etiquetas
}

resource "aws_wafv2_web_acl_logging_configuration" "global" {
  count    = local.activo && var.habilitar_logging && local.es_global ? 1 : 0
  provider = aws.global

  resource_arn            = aws_wafv2_web_acl.principal[0].arn
  log_destination_configs = [aws_cloudwatch_log_group.waf_global[0].arn]

  # La cabecera Authorization nunca debe llegar a CloudWatch Logs.
  redacted_fields {
    single_header {
      name = "authorization"
    }
  }
}

resource "aws_wafv2_web_acl_logging_configuration" "regional" {
  count = local.activo && var.habilitar_logging && !local.es_global ? 1 : 0

  resource_arn            = aws_wafv2_web_acl.principal[0].arn
  log_destination_configs = [aws_cloudwatch_log_group.waf_regional[0].arn]

  redacted_fields {
    single_header {
      name = "authorization"
    }
  }
}
