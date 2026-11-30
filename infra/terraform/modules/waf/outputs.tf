output "arn" {
  description = "ARN de la WebACL, o cadena vacía si el WAF está deshabilitado"
  value       = local.activo ? aws_wafv2_web_acl.principal[0].arn : ""
}

output "id" {
  description = "ID de la WebACL"
  value       = local.activo ? aws_wafv2_web_acl.principal[0].id : ""
}

output "name" {
  description = "Nombre de la WebACL"
  value       = local.activo ? aws_wafv2_web_acl.principal[0].name : ""
}

output "scope" {
  description = "Ámbito declarado (CLOUDFRONT o REGIONAL)"
  value       = var.scope
}

output "modo" {
  description = "Modo declarado: count (observación) o block (mitigación)"
  value       = var.modo
}

output "modos_efectivos" {
  description = "Modo EFECTIVO por regla tras heredar var.modo; fuente de verdad de Block parcial"
  value       = local.modo_efectivo
}

output "rate_limit" {
  description = "Umbral de peticiones por IP y ventana de 5 minutos"
  value = {
    limite              = var.rate_limit
    ventana             = "300 s"
    agregacion          = var.scope == "CLOUDFRONT" ? "IP" : "FORWARDED_IP"
    forwarded_ip_header = var.scope == "CLOUDFRONT" ? null : var.forwarded_ip_header
    fallback_behavior   = var.scope == "CLOUDFRONT" ? null : var.fallback_behavior
  }
}

output "reglas" {
  description = "Reglas declaradas: rate limit + grupos administrados de AWS"
  value = concat(
    ["rate-limit-ip"],
    [for regla in local.reglas_gestionadas : regla.nombre]
  )
}

output "logging" {
  description = "Estado del logging de WAF y su coste declarado"
  value = {
    habilitado   = var.habilitar_logging_waf
    destino      = var.habilitar_logging_waf ? "CloudWatch Logs (aws-waf-logs-*)" : null
    retencion    = var.habilitar_logging_waf ? var.retencion_logging_dias : null
    skip_destroy = var.habilitar_logging_waf ? var.logging_waf_skip_destroy : null
    coste        = var.habilitar_logging_waf ? "VARIABLE_NO_PRESUPUESTADO" : "0 (deshabilitado)"
    redaccion = var.habilitar_logging_waf ? {
      cabeceras     = local.cabeceras_redactadas
      query_strings = var.redactar_query_strings_waf
    } : null
  }
}

output "estado" {
  description = "El WAF está declarado en código; no existe en AWS hasta un apply autorizado"
  value       = "WAF_DECLARADO_NO_APLICADO"
}
