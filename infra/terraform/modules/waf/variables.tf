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

    Es el modo por defecto de TODAS las reglas. Desde H09-90 cada regla puede
    sobrescribirlo con `modo_rate_limit`, `modo_common` y `modo_bad_inputs`,
    de modo que la transición a Block es gradual e independiente.
  EOT
  type        = string
  default     = "count"

  validation {
    condition     = contains(["count", "block"], var.modo)
    error_message = "modo debe ser count o block."
  }
}

variable "modo_rate_limit" {
  description = <<-EOT
    Modo de la regla `rate-limit-ip`. `null` (por defecto) hereda `var.modo`,
    conservando el comportamiento previo a H09-90.

    Activar `block` en esta regla exige verificar el límite efectivo, la ventana
    de evaluación y el riesgo de IP compartida (CGNAT/NAT corporativo).
  EOT
  type        = string
  default     = null

  validation {
    # `? :` evalua solo la rama elegida: con null no se ejecuta `contains`, que
    # rechazaria el argumento. Verificado con `terraform validate` y con el
    # banco de pruebas de modos (tests/infra/terraform/banco_modos_waf).
    condition     = var.modo_rate_limit == null ? true : contains(["count", "block"], var.modo_rate_limit)
    error_message = "modo_rate_limit debe ser count, block o null."
  }
}

variable "waf_rate_limit_bloquea" {
  description = <<-EOT
    Interruptor booleano y reversible de la ÚNICA regla `rate-limit-ip`.
    `false` (por defecto) conserva el modo heredado (`modo_rate_limit` o
    `modo`, hoy count); `true` emite `action { block {} }` y prevalece sobre
    `modo_rate_limit`.

    Motivo de un booleano aparte: el pase a Block de esta regla queda como un
    cambio de una variable y su rollback es ponerla en `false`, sin editar el
    módulo ni el WebACL. Evidencia previa (2026-11-30): 325 peticiones en 14 d,
    0 `CountedRequests`, muestras de una sola IP Android/okhttp (MX), sin
    logging WAF. No afecta a `common` ni `bad-inputs`.
  EOT
  type        = bool
  default     = false
}

variable "modo_common" {
  description = <<-EOT
    Modo de `AWSManagedRulesCommonRuleSet`. `null` (por defecto) hereda `var.modo`.
    Se mantiene en `count` hasta disponer de evidencia de falsos positivos con
    tráfico Android real.
  EOT
  type        = string
  default     = null

  validation {
    condition     = var.modo_common == null ? true : contains(["count", "block"], var.modo_common)
    error_message = "modo_common debe ser count, block o null."
  }
}

variable "modo_bad_inputs" {
  description = <<-EOT
    Modo de `AWSManagedRulesKnownBadInputsRuleSet`. `null` (por defecto) hereda
    `var.modo`.
  EOT
  type        = string
  default     = null

  validation {
    condition     = var.modo_bad_inputs == null ? true : contains(["count", "block"], var.modo_bad_inputs)
    error_message = "modo_bad_inputs debe ser count, block o null."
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

variable "habilitar_logging_waf" {
  description = <<-EOT
    Logging de WAF a CloudWatch Logs. Deshabilitado por defecto (`false`): la
    ingesta no está presupuestada en I-000/H09-90 y su coste es variable
    (`NOT_VERIFIED`). Al activarlo se crea un log group `aws-waf-logs-*` y una
    configuración de logging con redacción de cabeceras y query strings
    sensibles. No cambia el modo de las reglas: siguen en `Count`.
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

variable "logging_waf_skip_destroy" {
  description = <<-EOT
    `skip_destroy` del log group `aws-waf-logs-*`. `false` (por defecto) permite
    retirar el log group al desactivar el logging; `true` conserva los logs ante
    un destroy accidental y exige desactivarlo en dos pasos. Coherente: sólo
    puede ser `true` si `habilitar_logging_waf` es `true`.
  EOT
  type        = bool
  default     = false
}

variable "redactar_query_strings_waf" {
  description = <<-EOT
    Nombres exactos de parámetros de query string que se redactan en los logs
    de WAF (`single_query_argument`). No se redacta la query completa: eso
    ocultaría parámetros de diagnóstico no sensibles. Lista vacía desactiva la
    redacción por nombre; las cabeceras `authorization`, `cookie` y `x-api-key`
    se redactan siempre.
  EOT
  type        = list(string)
  default     = ["access_token", "api_key", "code", "id_token", "password", "refresh_token", "token"]

  validation {
    condition = alltrue([
      for nombre in var.redactar_query_strings_waf :
      can(regex("^[A-Za-z0-9_.-]{1,64}$", nombre))
    ])
    error_message = "Cada parámetro a redactar debe ser un nombre de query string válido (1-64, letras, dígitos, _, . o -)."
  }

  validation {
    condition     = length(var.redactar_query_strings_waf) == length(distinct(var.redactar_query_strings_waf))
    error_message = "redactar_query_strings_waf no admite duplicados."
  }

  validation {
    condition     = length(var.redactar_query_strings_waf) <= 20
    error_message = "redactar_query_strings_waf admite como máximo 20 parámetros."
  }
}

variable "etiquetas" {
  description = "Etiquetas adicionales"
  type        = map(string)
  default     = {}
}
