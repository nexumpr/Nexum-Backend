output "alb_arn" {
  description = "ARN del ALB interno (no publicable como URL de servicio)"
  value       = aws_lb.principal.arn
}

output "alb_dns_name" {
  description = "DNS interno del ALB; sólo alcanzable desde la VPC"
  value       = aws_lb.principal.dns_name
}

output "alb_es_interno" {
  description = "Debe ser siempre true (ALB nunca internet-facing)"
  value       = aws_lb.principal.internal
}

output "target_group_arn" {
  description = "ARN del target group HTTP:8080"
  value       = aws_lb_target_group.backend.arn
}

output "listener_http_privado" {
  description = "Puerto del listener interno (80) y su protocolo (HTTP)"
  value = {
    puerto     = aws_lb_listener.http_privado.port
    protocolo  = aws_lb_listener.http_privado.protocol
    target_arn = aws_lb_listener.http_privado.default_action[0].target_group_arn
  }
}

output "health_check" {
  description = "Contrato de health check aplicado al target group"
  value = {
    ruta                 = var.health_check_path
    intervalo            = var.health_check_interval
    timeout              = var.health_check_timeout
    healthy              = var.healthy_threshold
    unhealthy            = var.unhealthy_threshold
    matcher              = "200"
    deregistration_delay = var.deregistration_delay
  }
}

output "vpc_origin_id" {
  description = "ID del VPC origin de CloudFront"
  value       = aws_cloudfront_vpc_origin.alb.id
}

output "cloudfront_distribution_id" {
  description = "ID de la distribución CloudFront"
  value       = aws_cloudfront_distribution.api.id
}

output "cloudfront_domain_name" {
  description = "Dominio HTTPS público (*.cloudfront.net) del Backend"
  value       = aws_cloudfront_distribution.api.domain_name
}

output "cloudfront_certificado" {
  description = "Certificado en uso y security policy efectiva (H09-2: ACM condicionado)"
  value = {
    certificado_por_defecto = var.certificado_acm_arn == ""
    certificado_acm_arn     = var.certificado_acm_arn == "" ? null : var.certificado_acm_arn
    dominios_alternativos   = var.dominios_alternativos
    minimum_protocol_version = (
      var.certificado_acm_arn == "" ? "TLSv1 (fijada por AWS con certificado por defecto, no configurable)" : var.minimum_protocol_version
    )
    hsts              = var.habilitar_hsts
    tls_app_hasta_alb = false
  }
}

output "waf" {
  description = "WebACL asociada a la distribución (vacío si no se informó)"
  value = {
    web_acl_arn = var.web_acl_arn
    asociado    = var.web_acl_arn != ""
  }
}

output "proteccion_borrado" {
  description = "Deletion protection del ALB y su efecto en el teardown"
  value = {
    alb_habilitada = var.proteccion_borrado_alb
    efecto_destroy = var.proteccion_borrado_alb ? "requiere desactivar con apply autorizado antes de destroy" : "destroy directo permitido"
  }
}

output "sin_cache" {
  description = "Política de caché aplicada: AWS Managed-CachingDisabled (TTL 0)"
  value       = data.aws_cloudfront_cache_policy.sin_cache.id
}

output "estado_despliegue" {
  description = "I-030 se implementa localmente; ningún recurso AWS ha sido creado"
  value       = "NOT_RUN_AWS"
}
