variable "proyecto" {
  description = "Prefijo de nombres de recursos"
  type        = string
  default     = "nexum"

  validation {
    condition     = can(regex("^[a-z0-9-]{2,20}$", var.proyecto))
    error_message = "proyecto debe ser minúsculas, dígitos o guiones."
  }
}

variable "entorno" {
  description = "Entorno lógico (h08i)"
  type        = string
  default     = "h08i"

  validation {
    condition     = can(regex("^[a-z0-9-]{2,12}$", var.entorno))
    error_message = "entorno debe ser minúsculas, dígitos o guiones (2-12)."
  }
}

variable "habilitar" {
  description = "Declara la WebACL. true por defecto: el control debe existir en código; el apply sigue bloqueado por Gate."
  type        = bool
  default     = true
}

variable "scope" {
  description = <<-EOT
    Ámbito de la WebACL. `CLOUDFRONT` (por defecto) protege el borde y ve la IP
    real del visor; `REGIONAL` protege el ALB interno y depende de
    X-Forwarded-For para el rate limit.
  EOT
  type        = string
  default     = "CLOUDFRONT"

  validation {
    condition     = contains(["CLOUDFRONT", "REGIONAL"], var.scope)
    error_message = "scope debe ser CLOUDFRONT o REGIONAL."
  }
}

variable "region_global" {
  description = "Región del provider alias `global`; CloudFront exige us-east-1"
  type        = string
  default     = "us-east-1"

  validation {
    condition     = var.region_global == "us-east-1"
    error_message = "AWS sólo admite WebACL de scope CLOUDFRONT en us-east-1."
  }
}

variable "modo" {
  description = <<-EOT
    `count` (por defecto) evalúa y publica métricas sin bloquear; `block` aplica
    la acción. La transición exige Gate y revisión de falsos positivos.
  EOT
  type        = string
  default     = "count"

  validation {
    condition     = contains(["count", "block"], var.modo)
    error_message = "modo debe ser count o block."
  }
}

variable "rate_limit" {
  description = "Peticiones por IP en una ventana de 5 minutos antes de contar/bloquear"
  type        = number
  default     = 2000

  validation {
    condition     = var.rate_limit >= 100 && var.rate_limit <= 2000000
    error_message = "rate_limit debe estar entre 100 y 2 000 000."
  }
}

variable "forwarded_ip_header" {
  description = "Cabecera con la IP del cliente para el rate limit REGIONAL"
  type        = string
  default     = "X-Forwarded-For"

  validation {
    condition     = can(regex("^[A-Za-z0-9-]{1,64}$", var.forwarded_ip_header))
    error_message = "forwarded_ip_header debe ser un nombre de cabecera válido."
  }
}

variable "fallback_behavior" {
  description = <<-EOT
    Comportamiento cuando la cabecera reenviada está malformada. `MATCH` evita
    que una cabecera inválida sirva para evadir la cuota (la petición cuenta).
  EOT
  type        = string
  default     = "MATCH"

  validation {
    condition     = contains(["MATCH", "NO_MATCH"], var.fallback_behavior)
    error_message = "fallback_behavior debe ser MATCH o NO_MATCH."
  }
}

variable "muestrear_solicitudes" {
  description = "Sampled requests del WAF (gratuito, útil para revisar falsos positivos en Count)"
  type        = bool
  default     = true
}

variable "habilitar_logging" {
  description = <<-EOT
    Logging de WAF a CloudWatch Logs. Deshabilitado por defecto: la ingesta no
    está presupuestada en I-000/H09-90 y su coste es variable (`NOT_VERIFIED`).
  EOT
  type        = bool
  default     = false
}

variable "retencion_logging_dias" {
  description = "Retención del log group de WAF cuando el logging está habilitado"
  type        = number
  default     = 7

  validation {
    condition     = contains([1, 3, 5, 7, 14, 30], var.retencion_logging_dias)
    error_message = "retencion_logging_dias debe ser 1, 3, 5, 7, 14 o 30."
  }
}

variable "etiquetas" {
  description = "Etiquetas adicionales"
  type        = map(string)
  default     = {}
}
