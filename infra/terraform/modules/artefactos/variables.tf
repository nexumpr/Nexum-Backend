variable "proyecto" {
  description = "Prefijo del nombre del bucket."
  type        = string
}

variable "entorno" {
  description = "Entorno (h08i, prod...)."
  type        = string
}

variable "etiquetas" {
  description = "Etiquetas comunes."
  type        = map(string)
  default     = {}
}

variable "prefijo" {
  description = "Prefijo S3 de los releases (debe terminar en '/')."
  type        = string
  default     = "releases/"

  validation {
    condition     = endswith(var.prefijo, "/")
    error_message = "El prefijo debe terminar en '/'."
  }
}

variable "retencion_version_dias" {
  description = "Dias que se conservan las versiones no actuales del artefacto."
  type        = number
  default     = 365
}

variable "rol_runtime_arn" {
  description = "ARN del rol de instancia: solo descarga artefactos."
  type        = string
}

variable "publicador_arn" {
  description = "ARN del rol de CI que publica binarios y SBOM."
  type        = string
  default     = ""
}

variable "gestor_iac_arn" {
  description = "ARN del rol de Terraform; exento del Deny de ListBucket para HeadBucket."
  type        = string
  default     = ""
}

# --- H09-2: paquete del CloudWatch agent -----------------------------------
#
# El RPM oficial se custodia FUERA del repositorio y se publica con Terraform en
# `agents/cloudwatch/<version>/amazon-cloudwatch-agent.rpm`. La ruta local queda
# vacia por defecto: sin ruta no se crea el objeto y el plan actual no cambia.

variable "agente_cloudwatch_ruta_local" {
  description = "Ruta local (fuera del repositorio) del RPM ARM64 oficial. Vacia = no se publica el objeto."
  type        = string
  default     = ""

  validation {
    condition     = var.agente_cloudwatch_ruta_local == "" || can(regex("\\.rpm$", var.agente_cloudwatch_ruta_local))
    error_message = "La ruta del RPM debe terminar en .rpm o quedar vacia."
  }
}

variable "agente_cloudwatch_clave" {
  description = "Clave S3 versionada del RPM, p.ej. agents/cloudwatch/1.300075.0b2061/amazon-cloudwatch-agent.rpm"
  type        = string
  default     = ""
}

variable "agente_cloudwatch_sha256_base64" {
  description = "SHA-256 en base64 del RPM (mismo formato que filebase64sha256), fijado en el lock."
  type        = string
  default     = ""

  validation {
    condition     = var.agente_cloudwatch_sha256_base64 == "" || can(regex("^[A-Za-z0-9+/]{43}=$", var.agente_cloudwatch_sha256_base64))
    error_message = "agente_cloudwatch_sha256_base64 debe estar vacio o ser un SHA-256 en base64 (44 caracteres)."
  }
}
