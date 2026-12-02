# Permite preparar red, IAM, buckets, DynamoDB y Redis sin lanzar instancias
# que aún carecen de binario, unidad systemd y bundle de configuración.
# En producción se activa solo después de publicar y verificar los artefactos.
variable "desplegar_aplicacion" {
  description = "true: 2 EC2 + ALB + CloudFront + observabilidad; false: solo infraestructura base"
  type        = bool
  default     = false
}

variable "asg_launch_template_version" {
  description = <<-EOT
    Version numerica del Launch Template activa en el ASG. null: ultima version
    creada. H09-90 la fija al numero vigente para publicar una version nueva del
    Launch Template sin que el ASG la adopte hasta el Gate de instance refresh.
  EOT
  type        = number
  default     = null

  validation {
    condition     = var.asg_launch_template_version == null || var.asg_launch_template_version >= 1
    error_message = "asg_launch_template_version debe ser null o una version >= 1."
  }
}

variable "entorno" {
  description = "Entorno lógico"
  type        = string
  default     = "h08i"
}

variable "region" {
  description = "Región AWS"
  type        = string
  default     = "us-east-2"
}

variable "cidr_vpc" {
  description = "CIDR RFC1918 de la VPC"
  type        = string
  default     = "10.42.0.0/16"
}

variable "bits_subredes" {
  description = "Bits para derivar las subredes privadas del CIDR de la VPC"
  type        = number
  default     = 8
}

variable "zonas" {
  description = "Zonas de disponibilidad de la región"
  type        = list(string)
  default     = ["us-east-2a", "us-east-2b"]
}

variable "puerto_backend" {
  description = "Puerto interno del backend Go"
  type        = number
  default     = 8080
}

variable "ventana_mantenimiento_activa" {
  description = "Activa los interface endpoints de mantenimiento (Secrets Manager, SSM)"
  type        = bool
  default     = false
}

variable "habilitar_endpoint_ses" {
  description = "Crea el interface endpoint de SES API v2 (email) para E005; 0.02 USD/h (2 AZ). Activado en produccion para que los planes futuros no propongan destruirlo."
  type        = bool
  default     = true
}

variable "etiquetas" {
  description = "Etiquetas adicionales para default_tags"
  type        = map(string)
  default     = {}
}

# --- Observabilidad FCM/scheduler (deshabilitada por defecto) ---------------

variable "observabilidad_fcm_habilitar_metricas" {
  description = "Crea los metric filters FCM/scheduler en I-110; false por defecto."
  type        = bool
  default     = false
}

variable "observabilidad_fcm_habilitar_alarmas" {
  description = "Crea las alarmas FCM/scheduler en I-110; false por defecto. Exige métricas habilitadas."
  type        = bool
  default     = false
}

variable "observabilidad_version_esperada" {
  description = "Versión efectiva esperada (vX.Y.Z+sha12) para el filtro de versión inesperada; vacío = no se crea."
  type        = string
  default     = ""

  validation {
    # 11 o 12 hex: la política de releases fija `<sha12>` para releases nuevos,
    # pero el release desplegado `v0.20.0+4bf6758d372` se publicó con 11
    # caracteres. Aceptar ambos evita que el filtro de versión sea inutilizable
    # contra la versión real sin relajar la forma SemVer+sha.
    condition     = var.observabilidad_version_esperada == "" || can(regex("^v[0-9]+\\.[0-9]+\\.[0-9]+\\+[0-9a-f]{11,12}$", var.observabilidad_version_esperada))
    error_message = "observabilidad_version_esperada debe estar vacío o tener la forma vX.Y.Z+<sha12>."
  }
}

# --- H09-2/H09-3: agente CloudWatch y notificacion SNS ----------------------

variable "habilitar_cloudwatch_agent" {
  description = <<-EOT
    Instala el CloudWatch agent con un RPM pinneado (agents/cloudwatch-agent.lock.json).
    false por defecto: el plan vigente no cambia hasta el Gate de apply. Al pasar a
    true se exigen `agente_cloudwatch_ruta_local` y el objeto en el bucket.
  EOT
  type        = bool
  default     = false
}

variable "agente_cloudwatch_ruta_local" {
  description = "Ruta local (CUSTODIA, fuera del repositorio) del RPM ARM64 oficial. Vacia = no se publica."
  type        = string
  default     = ""

  validation {
    condition     = var.agente_cloudwatch_ruta_local == "" || can(regex("\\.rpm$", var.agente_cloudwatch_ruta_local))
    error_message = "La ruta del RPM debe terminar en .rpm o quedar vacia."
  }
}

variable "email_alertas" {
  description = "Destinatario de las alarmas SNS. Solo en tfvars de custodia; nunca se versiona. Vacio = sin suscripcion."
  type        = string
  default     = ""
  sensitive   = true

  validation {
    condition     = var.email_alertas == "" || can(regex("^[^@\\s]+@[^@\\s]+\\.[A-Za-z]{2,}$", var.email_alertas))
    error_message = "email_alertas debe estar vacio o ser una direccion con formato basico."
  }
}

variable "habilitar_notificaciones_alarmas" {
  description = "Crea SNS + CMK y conecta alarm_actions/ok_actions (RFC-007)."
  type        = bool
  default     = true
}

variable "habilitar_kms_alertas" {
  description = "Cifra el topic SNS con una CMK propia. No se admite SNS sin cifrar."
  type        = bool
  default     = true
}

variable "umbral_latencia_p95_segundos" {
  description = "p95 de TargetResponseTime (ALB) que dispara A9."
  type        = number
  default     = 2.5

  validation {
    condition     = var.umbral_latencia_p95_segundos > 0
    error_message = "umbral_latencia_p95_segundos debe ser > 0."
  }
}

variable "umbral_ses_bounces" {
  description = "Rebotes SES (Sum) en 15 minutos que disparan A10."
  type        = number
  default     = 5

  validation {
    condition     = var.umbral_ses_bounces >= 1
    error_message = "umbral_ses_bounces debe ser >= 1."
  }
}

# --- Egreso FCM/OAuth: NAT Gateway 1 AZ (deshabilitado por defecto) ---------

variable "habilitar_egreso_fcm" {
  description = <<-EOT
    false por defecto: no se crea NAT, EIP, subred pública, ruta ni regla de
    egreso. Al pasar a true, `module.egreso_fcm` sale de count=0 y aplica la
    topología NAT 1 AZ con el IGW existente de I-010. Exige Gate FinOps y
    Seguridad; no es una autorización de gasto por sí misma.
  EOT
  type        = bool
  default     = false
}

variable "egreso_fcm_az" {
  description = "AZ única del NAT Gateway y de su subred pública dedicada."
  type        = string
  default     = "us-east-2a"

  validation {
    condition     = can(regex("^[a-z]{2}-[a-z]+-[0-9][a-z]$", var.egreso_fcm_az))
    error_message = "egreso_fcm_az debe tener forma de zona de disponibilidad, p. ej. us-east-2a."
  }
}

variable "egreso_fcm_cidr_publica" {
  description = <<-EOT
    CIDR de la subred pública nueva del NAT. Por defecto 10.42.16.0/24, fuera
    de las subredes privadas 10.42.0.0/24 y 10.42.1.0/24 de I-010. Debe ser
    /27 o mayor y no solaparse con las subredes existentes.
  EOT
  type        = string
  default     = "10.42.16.0/24"

  validation {
    condition     = can(cidrhost(var.egreso_fcm_cidr_publica, 0))
    error_message = "egreso_fcm_cidr_publica debe ser un bloque IPv4 válido."
  }
}

variable "egreso_fcm_cidr_https" {
  description = <<-EOT
    Destino IPv4 del egreso TCP 443 cuando no se aporta una prefix list real de
    Google. No existe prefix list administrada por AWS para FCM/OAuth; el
    valor por defecto 0.0.0.0/0 es el único honesto si no hay lista propia.
  EOT
  type        = string
  default     = "0.0.0.0/0"

  validation {
    condition     = can(cidrhost(var.egreso_fcm_cidr_https, 0))
    error_message = "egreso_fcm_cidr_https debe ser un bloque IPv4 válido."
  }
}

variable "egreso_fcm_prefix_list_id" {
  description = "Opcional: ID de una prefix list REAL de rangos de Google; vacío = se usa el CIDR."
  type        = string
  default     = ""

  validation {
    condition     = var.egreso_fcm_prefix_list_id == "" || can(regex("^pl-[0-9a-f]+$", var.egreso_fcm_prefix_list_id))
    error_message = "egreso_fcm_prefix_list_id debe estar vacío o ser un ID pl-* existente."
  }
}

# --- I-020: cómputo ---------------------------------------------------------

variable "root_volume_gb" {
  description = "Volumen raíz por instancia (presupuesto: 15 GB x2)"
  type        = number
  default     = 15
}

variable "artefacto_s3_uri" {
  description = "URI S3 del binario linux/arm64"
  type        = string
  default     = "s3://PENDIENTE-I080/nexum-backend"
}

variable "artefacto_sha256" {
  description = "SHA-256 del binario (lo emite scripts/build-backend.ps1)"
  type        = string
  default     = ""
}

variable "unidad_s3_uri" {
  description = "URI S3 de la unidad systemd"
  type        = string
  default     = "s3://PENDIENTE-I080/nexum-backend.service"
}

variable "unidad_sha256" {
  description = "SHA-256 de la unidad systemd"
  type        = string
  default     = ""
}

# --- I-030: balanceo y publicación HTTPS --------------------------------

variable "health_check_path" {
  description = "Ruta de liveness del target group (A-090); readiness queda excluida por 503 de diseño"
  type        = string
  default     = "/api/v1/health/live"
}

variable "cloudfront_price_class" {
  description = "Price class de CloudFront; PriceClass_100 es la más barata"
  type        = string
  default     = "PriceClass_100"
}

# --- H09-2: WAF, TLS/HSTS y protección de borrado ---------------------------

variable "waf_habilitado" {
  description = <<-EOT
    Declara la WebACL de AWS WAF. true por defecto: el control existe en código,
    pero `terraform apply` sigue bloqueado y la WebACL no está en AWS hasta el
    Gate de despliegue.
  EOT
  type        = bool
  default     = true
}

variable "waf_scope" {
  description = "CLOUDFRONT (recomendado: IP real del visor) o REGIONAL (ALB interno, XFF)"
  type        = string
  default     = "CLOUDFRONT"

  validation {
    condition     = contains(["CLOUDFRONT", "REGIONAL"], var.waf_scope)
    error_message = "waf_scope debe ser CLOUDFRONT o REGIONAL."
  }
}

variable "waf_modo" {
  description = "count (observación, por defecto) o block (mitigación tras Gate y revisión de falsos positivos). Modo por defecto de todas las reglas; cada regla puede sobrescribirlo con waf_modo_rate_limit / waf_modo_common / waf_modo_bad_inputs."
  type        = string
  default     = "count"

  validation {
    condition     = contains(["count", "block"], var.waf_modo)
    error_message = "waf_modo debe ser count o block."
  }
}

# H09-90 §5: override por regla con HERENCIA segura.
#
# `default = null` -> la regla hereda `waf_modo`. El pase a Block de ESTA regla
# se controla con `waf_rate_limit_bloquea` (true por defecto en este entorno);
# este override queda como alternativa explicita y prevalece solo cuando el
# booleano es false. Ver GATE_H08I_H09_WAF_RATE_LIMIT_BLOCK.md.
variable "waf_modo_rate_limit" {
  description = "Modo de la regla rate-limit-ip (H09-90 §5). null (por defecto) hereda waf_modo, hoy count. Activar block exige tfvars de custodia y Gate especifico con evidencia de trafico y riesgo CGNAT; rollback: count."
  type        = string
  default     = null

  validation {
    condition     = var.waf_modo_rate_limit == null ? true : contains(["count", "block"], var.waf_modo_rate_limit)
    error_message = "waf_modo_rate_limit debe ser count, block o null."
  }
}

# H09-90+: interruptor reversible de UNA sola regla. `true` (valor por defecto
# de este entorno) propone el pase de `rate-limit-ip` de Count a Block; `false`
# la devuelve a Count sin tocar el módulo ni ninguna otra regla.
# `common` y `bad-inputs` siguen en Count porque sus overrides son `null` y
# heredan `waf_modo` = count. El apply sigue exigiendo plan verificado y Gate.
variable "waf_rate_limit_bloquea" {
  description = "true: la regla rate-limit-ip emite block; false: conserva el modo heredado (count). No afecta a common ni bad-inputs. Rollback: false. El default es false a proposito: fusionar el soporte no debe activar el bloqueo; la activacion exige tfvars de custodia y Gate independiente con plan verificado."
  type        = bool
  default     = false
}

variable "waf_modo_common" {
  description = "Modo de AWSManagedRulesCommonRuleSet. null (por defecto) hereda waf_modo, hoy count, hasta evidencia de falsos positivos con trafico Android real."
  type        = string
  default     = null

  validation {
    condition     = var.waf_modo_common == null ? true : contains(["count", "block"], var.waf_modo_common)
    error_message = "waf_modo_common debe ser count, block o null."
  }
}

variable "waf_modo_bad_inputs" {
  description = "Modo de AWSManagedRulesKnownBadInputsRuleSet. null (por defecto) hereda waf_modo, hoy count."
  type        = string
  default     = null

  validation {
    condition     = var.waf_modo_bad_inputs == null ? true : contains(["count", "block"], var.waf_modo_bad_inputs)
    error_message = "waf_modo_bad_inputs debe ser count, block o null."
  }
}

variable "waf_rate_limit" {
  description = "Peticiones por IP en 5 minutos antes de contar/bloquear"
  type        = number
  default     = 2000

  validation {
    condition     = var.waf_rate_limit >= 100 && var.waf_rate_limit <= 2000000
    error_message = "waf_rate_limit debe estar entre 100 y 2 000 000."
  }
}

variable "waf_forwarded_ip_header" {
  description = "Cabecera usada para la IP del cliente cuando scope = REGIONAL"
  type        = string
  default     = "X-Forwarded-For"
}

variable "waf_fallback_behavior" {
  description = "MATCH (cuenta cabeceras reenviadas malformadas) o NO_MATCH, sólo para REGIONAL"
  type        = string
  default     = "MATCH"

  validation {
    condition     = contains(["MATCH", "NO_MATCH"], var.waf_fallback_behavior)
    error_message = "waf_fallback_behavior debe ser MATCH o NO_MATCH."
  }
}

variable "waf_logging_habilitado" {
  description = "Logging de WAF a CloudWatch Logs (coste variable no presupuestado); false por defecto. Al activarlo se redactan authorization, cookie, x-api-key y query strings sensibles; las reglas siguen en Count."
  type        = bool
  default     = false
}

variable "waf_logging_retencion_dias" {
  description = "Retención del log group `aws-waf-logs-*` cuando el logging está activo"
  type        = number
  default     = 7

  validation {
    condition     = contains([1, 3, 5, 7, 14, 30], var.waf_logging_retencion_dias)
    error_message = "waf_logging_retencion_dias debe ser 1, 3, 5, 7, 14 o 30."
  }
}

variable "waf_logging_skip_destroy" {
  description = "Conserva el log group `aws-waf-logs-*` ante destroy; exige waf_logging_habilitado=true. false por defecto."
  type        = bool
  default     = false

  validation {
    condition     = !var.waf_logging_skip_destroy || var.waf_logging_habilitado
    error_message = "waf_logging_skip_destroy=true exige waf_logging_habilitado=true."
  }
}

variable "alb_proteccion_borrado" {
  description = "Deletion protection del ALB (coste 0). Un destroy exige desactivarla con Gate."
  type        = bool
  default     = true
}

variable "cloudfront_certificado_acm_arn" {
  description = <<-EOT
    ARN de certificado ACM en us-east-1 para TLS moderno. Vacío por defecto: no
    hay evidencia de control de `nexum.finance`, no se solicita certificado y la
    distribución conserva el certificado por defecto (TLSv1).
  EOT
  type        = string
  default     = ""

  validation {
    condition     = var.cloudfront_certificado_acm_arn == "" || can(regex("^arn:aws[a-z-]*:acm:us-east-1:[0-9]{12}:certificate/.+$", var.cloudfront_certificado_acm_arn))
    error_message = "cloudfront_certificado_acm_arn debe ser un ARN ACM de us-east-1 o cadena vacía."
  }
}

variable "cloudfront_dominios_alternativos" {
  description = "Alias de la distribución; sólo con certificado válido. No cambia la URL de Android"
  type        = list(string)
  default     = []
}

variable "cloudfront_minimum_protocol_version" {
  description = "Mínimo TLS cuando hay certificado propio; sin certificado AWS fija TLSv1"
  type        = string
  default     = "TLSv1.2_2021"

  validation {
    condition     = contains(["TLSv1.2_2021", "TLSv1.2_2019", "TLSv1.2_2018"], var.cloudfront_minimum_protocol_version)
    error_message = "cloudfront_minimum_protocol_version debe ser TLSv1.2_2021, TLSv1.2_2019 o TLSv1.2_2018."
  }
}

variable "cloudfront_habilitar_hsts" {
  description = "Adjunta HSTS y cabeceras de seguridad administradas por AWS (gratis)"
  type        = bool
  default     = true
}

# --- I-040: DynamoDB ---------------------------------------------------------

variable "dynamodb_nombre_tabla" {
  description = "Nombre base de la tabla única de A-060 (el módulo añade el entorno)"
  type        = string
  default     = "NEXUM_CORE"
}

variable "dynamodb_atributo_ttl" {
  description = "Atributo TTL epoch seconds fijado por la matriz física H05"
  type        = string
  default     = "expiresAt"
}

variable "dynamodb_pitr_habilitado" {
  description = "PITR presupuestado en I-000 (DDB_PITR)"
  type        = bool
  default     = true
}

variable "dynamodb_proteccion_borrado" {
  description = "Deletion protection activa (H09-90). Un teardown autorizado exige ponerla en false con Gate explicito."
  type        = bool
  default     = true
}

variable "dynamodb_habilitar_gsi2" {
  description = "GSI2 para workers programados (E057–E060); desactivado si no hay scheduler confirmado"
  type        = bool
  default     = false
}

# --- I-050: Redis OSS compartido --------------------------------------------

variable "redis_password_aplicacion" {
  description = <<-EOT
    Contraseña del usuario RBAC de Redis. Sensible y sin valor por defecto: en
    I-050 no hay despliegue y ningún secreto se versiona. En despliegue llegará
    por el mecanismo aprobado (RFC-004, aún PROPUESTO) o por variable de entorno
    fuera del repositorio.
  EOT
  type        = string
  sensitive   = true
  default     = ""
}

variable "redis_passwords_aplicacion" {
  description = <<-EOT
    Contraseñas simultáneas del usuario RBAC `nexum-app` para rotación en dos
    fases (H09; máximo 2, límite de ElastiCache). Fase A: `[antigua, nueva]`;
    la retirada de la antigua es la fase D y no forma parte de este contrato.
    Sensible: se inyecta desde la custodia fuera del repositorio. Si está vacía
    se usa `redis_password_aplicacion` (retrocompatibilidad con I-050).
  EOT
  type        = list(string)
  sensitive   = true
  default     = []

  validation {
    condition     = length(var.redis_passwords_aplicacion) <= 2
    error_message = "ElastiCache admite como máximo 2 contraseñas simultáneas por usuario."
  }

  validation {
    condition     = length(distinct(var.redis_passwords_aplicacion)) == length(var.redis_passwords_aplicacion)
    error_message = "La lista de contraseñas de Redis no puede contener duplicados."
  }

  validation {
    condition     = alltrue([for p in var.redis_passwords_aplicacion : length(p) >= 16])
    error_message = "Cada contraseña RBAC de Redis exige al menos 16 caracteres; no se admite ningún elemento vacío."
  }
}

# --- H09: alta disponibilidad de Redis (opt-in) ------------------------------
#
# Todos los valores por defecto reproducen la topología I-050 (1 nodo, sin
# failover). Con estos defaults el plan es idéntico al desplegado: la HA sólo
# existe si un Gate humano la autoriza y se pasan los valores del runbook
# `sdd/_control/H08/REDIS_HA_H09.md`.

variable "redis_habilitar_ha" {
  description = "Activa la ruta de alta disponibilidad (2 nodos, failover y Multi-AZ). Default false: plan sin cambios"
  type        = bool
  default     = false
}

variable "redis_autorizacion_ha" {
  description = "Frase del Gate humano (APRUEBO_HA_REDIS_<alcance>); obligatoria si redis_habilitar_ha = true"
  type        = string
  default     = ""

  validation {
    condition = (
      var.redis_autorizacion_ha == "" ||
      can(regex("^APRUEBO_HA_REDIS_[A-Za-z0-9_.:-]{8,}$", var.redis_autorizacion_ha))
    )
    error_message = "redis_autorizacion_ha debe ser una frase de Gate con formato APRUEBO_HA_REDIS_<alcance>."
  }
}

variable "redis_aplicar_inmediatamente" {
  description = "apply_immediately de ElastiCache; la HA exige true para que la promoción sea verificable en el mismo apply"
  type        = bool
  default     = false
}

variable "redis_num_nodos" {
  description = "Nodos de caché (primario incluido). 1 = topología I-050 desplegada; 2 = primario + réplica y exige redis_habilitar_ha=true"
  type        = number
  default     = 1

  validation {
    condition     = var.redis_num_nodos == 1 || var.redis_num_nodos == 2
    error_message = "redis_num_nodos sólo admite 1 (I-050) o 2 (HA con réplica); más réplicas exigen recotización y Gate propios."
  }
}

variable "redis_habilitar_failover" {
  description = "Failover automático de ElastiCache; el módulo exige true cuando redis_habilitar_ha=true"
  type        = bool
  default     = false
}

variable "redis_horas_proyeccion_ha" {
  description = "Horas del periodo a cubrir por el incremento (432 h = 18 días del 2026-11-30 al 2026-12-18); obligatorio con HA"
  type        = number
  default     = null

  validation {
    condition     = var.redis_horas_proyeccion_ha == null || var.redis_horas_proyeccion_ha > 0
    error_message = "redis_horas_proyeccion_ha debe ser positiva."
  }
}

variable "redis_creditos_disponibles_usd" {
  description = "Créditos verificados disponibles (lectura read-only del Gate); obligatorio con HA"
  type        = number
  default     = null

  validation {
    condition     = var.redis_creditos_disponibles_usd == null || var.redis_creditos_disponibles_usd >= 0
    error_message = "redis_creditos_disponibles_usd no puede ser negativo."
  }
}

variable "redis_reserva_creditos_usd" {
  description = "Reserva de créditos que debe permanecer intacta tras el incremento"
  type        = number
  default     = 25
}

variable "redis_precio_nodo_hora_usd" {
  description = "USD/nodo-hora de cache.t4g.micro verificados en el catálogo I-000"
  type        = number
  default     = 0.016
}

variable "redis_gb_interaz_proyectados" {
  description = "GB inter-AZ proyectados (modelado, no medido)"
  type        = number
  default     = 10
}

variable "redis_precio_interaz_gb_usd" {
  description = "USD/GB de transferencia regional verificados en el catálogo I-000"
  type        = number
  default     = 0.01
}

# --- I-060: IAM / OIDC ------------------------------------------------------

# La lista efectiva se inyecta desde el tfvars de custodia (fuera del repositorio).
# `ARTEFACTOS_RELEASE.md` documenta los ARN exactos que deben conservarse para el
# release vigente y para el rollback. En particular, `v0.19.2+3098f379d7ab` estuvo
# desplegado y debe seguir autorizado aunque ya no sea el release activo; omitirlo
# rompe el rollback a LT v17.
variable "iam_artifact_object_arns" {
  description = <<-EOT
    ARN exactos de objetos S3 de releases (binario y unidad systemd). La lista
    efectiva vive en el tfvars de custodia; `ARTEFACTOS_RELEASE.md` documenta los
    ARN de v0.19.2 y v0.20.0. Sin comodines de bucket o prefijo: el módulo IAM
    exige un objeto exacto por ARN.
  EOT
  type        = list(string)
  default     = []

  validation {
    condition = alltrue([
      for arn in var.iam_artifact_object_arns :
      can(regex("^arn:aws:s3:::[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]/.+$", arn)) && !strcontains(arn, "*") && !endswith(arn, "/")
    ])
    error_message = "Cada ARN debe ser un objeto S3 exacto (sin '*', sin terminar en '/') para no ampliar el permiso al bucket o prefijo."
  }
}

variable "release_objetivo" {
  description = <<-EOT
    Release que se va a desplegar, con la forma `vX.Y.Z+<sha12>` (por ejemplo
    `v0.21.0+abcdef123456`). Vacío = no se exige un release nuevo en la lista.
    Si no está vacío, la precondition bloqueante exige al menos un ARN exacto
    de ese release en `iam_artifact_object_arns`; en la práctica el custodio
    debe añadir los dos (binario y unidad) para que el rollout funcione.
  EOT
  type        = string
  default     = ""

  validation {
    # 11 o 12 hex: la política de releases fija `<sha12>` para releases nuevos,
    # pero el release desplegado `v0.20.0+4bf6758d372` se publicó con 11
    # caracteres. Aceptar ambos permite fijar el release objetivo real sin
    # relajar la forma SemVer+sha.
    condition     = var.release_objetivo == "" || can(regex("^v[0-9]+\\.[0-9]+\\.[0-9]+\\+[0-9a-f]{11,12}$", var.release_objetivo))
    error_message = "release_objetivo debe estar vacío o tener la forma vX.Y.Z+<sha12>."
  }
}

variable "iam_cloudwatch_log_group_arns" {
  description = "ARN exactos de log groups de I-110; vacío hasta que esa spec defina un sink"
  type        = list(string)
  default     = []
}

variable "iam_github_oidc_provider_arn" {
  description = "ARN existente/verificado de token.actions.githubusercontent.com; no se consulta ni crea en I-060"
  type        = string
  default     = ""
}

variable "iam_enable_ci_validation_role" {
  description = "Activa role trust-only CI tras verificar provider y environment protegido"
  type        = bool
  default     = false
}

variable "iam_ci_environment_protected" {
  description = "Confirmación externa de protection del environment ci-validation en GitHub"
  type        = bool
  default     = false
}

variable "iam_enable_plan_oidc_role" {
  description = "Activa role trust-only plan; permisos de state/backend pertenecen a I-070"
  type        = bool
  default     = true
}

variable "iam_enable_apply_oidc_role" {
  description = "Activa role trust-only apply; permanece desactivado hasta Gate de despliegue"
  type        = bool
  default     = false
}

variable "iam_enable_oidc_prueba_ro_role" {
  description = "Activa el rol OIDC de prueba de solo lectura (Q31-E3); requiere iam_oidc_prueba_provider_arn y Gate de apply"
  type        = bool
  default     = false
}

variable "iam_oidc_prueba_provider_arn" {
  description = "ARN del proveedor OIDC existente solo para el rol de prueba de solo lectura; no activa los roles OIDC heredados (a diferencia de iam_github_oidc_provider_arn)"
  type        = string
  default     = ""
}

variable "iam_apply_environment_protected" {
  description = "Confirmación externa de protection del environment aws-deploy en GitHub"
  type        = bool
  default     = false
}

variable "secretos_version" {
  description = "Version del bundle de secretos a fijar en el bootstrap (RFC-004). Vacio = sin bundle."
  type        = string
  default     = ""
}

variable "principal_operador_arn" {
  description = <<-EOT
    ARN del principal humano/operador autorizado a asumir las tres identidades de
    publicación creadas por RFC-011 (artefactos, secretos y gestor IaC).
    Sin valor por defecto: si falta, el plan falla cerrado. No se admiten la
    cuenta raíz, el ARN STS de una sesión ni comodines.
  EOT
  type        = string

  validation {
    condition     = can(regex("^arn:aws:iam::[0-9]{12}:(role|user)/[A-Za-z0-9+=,.@_/-]{1,64}$", var.principal_operador_arn))
    error_message = "principal_operador_arn debe ser un ARN IAM concreto de rol o usuario (fail-closed)."
  }

  validation {
    condition     = !startswith(var.principal_operador_arn, "arn:aws:sts::")
    error_message = "principal_operador_arn no puede ser un ARN STS de sesión; use el ARN IAM del rol real."
  }
}

// AMI fijada para la release. Vacio = resolver la ultima del parametro SSM publico.
// Se pasa al modulo de computo para que un despliegue de aplicacion no cambie la AMI.
variable "ami_id" {
  description = "AMI ARM64 explicita para el Launch Template. Vacio = ultima de SSM."
  type        = string
  default     = ""

  validation {
    condition     = var.ami_id == "" || can(regex("^ami-[0-9a-f]{8,17}$", var.ami_id))
    error_message = "ami_id debe estar vacio o ser un identificador ami- valido."
  }
}
