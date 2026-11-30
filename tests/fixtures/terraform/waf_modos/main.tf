# Banco de pruebas H09-90 §5: modos WAF por regla.
#
# Instancia el MÓDULO REAL (`infra/terraform/modules/waf`) con providers AWS
# simulados (`mock_provider`). No consulta AWS, no requiere credenciales y no
# crea nada: demuestra con Terraform real que
#   - `null` hereda `var.modo` (comportamiento previo a H09-90),
#   - las validaciones aceptan null/count/block y rechazan valores inválidos,
#   - Block es independiente por regla.
#
# Uso: terraform init -backend=false && terraform test

terraform {
  required_version = ">= 1.10.0, < 2.0.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.72.0, < 6.0.0"
    }
  }
}

variable "modo" {
  type    = string
  default = "count"

  validation {
    condition     = contains(["count", "block"], var.modo)
    error_message = "modo debe ser count o block."
  }
}

variable "modo_rate_limit" {
  type    = string
  default = null

  validation {
    condition     = var.modo_rate_limit == null ? true : contains(["count", "block"], var.modo_rate_limit)
    error_message = "modo_rate_limit debe ser count, block o null."
  }
}

variable "modo_common" {
  type    = string
  default = null

  validation {
    condition     = var.modo_common == null ? true : contains(["count", "block"], var.modo_common)
    error_message = "modo_common debe ser count, block o null."
  }
}

variable "modo_bad_inputs" {
  type    = string
  default = null

  validation {
    condition     = var.modo_bad_inputs == null ? true : contains(["count", "block"], var.modo_bad_inputs)
    error_message = "modo_bad_inputs debe ser count, block o null."
  }
}

variable "habilitar" {
  type    = bool
  default = true
}

module "waf" {
  source = "../../../../infra/terraform/modules/waf"

  providers = {
    aws        = aws
    aws.global = aws.global
  }

  proyecto            = "nexum"
  entorno             = "banco"
  habilitar           = var.habilitar
  scope               = "CLOUDFRONT"
  region_global       = "us-east-1"
  modo                = var.modo
  modo_rate_limit     = var.modo_rate_limit
  modo_common         = var.modo_common
  modo_bad_inputs     = var.modo_bad_inputs
  rate_limit          = 2000
  forwarded_ip_header = "X-Forwarded-For"
  fallback_behavior   = "MATCH"
  habilitar_logging   = false
}

output "modos_efectivos" {
  value = module.waf.modos_efectivos
}

output "webacl_nombre" {
  value = module.waf.name
}
