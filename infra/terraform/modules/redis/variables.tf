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

variable "region" {
  description = "Región AWS; debe coincidir con I-010 e I-000"
  type        = string
  default     = "us-east-2"
}

variable "subnet_ids" {
  description = "Mapa AZ -> subred privada de I-010 (2 zonas)"
  type        = map(string)

  validation {
    condition     = length(var.subnet_ids) == 2
    error_message = "Se exigen exactamente 2 subredes privadas."
  }

  validation {
    condition     = length(distinct(values(var.subnet_ids))) == 2
    error_message = "Las 2 subredes deben ser distintas."
  }

  # H09: las claves son nombres de AZ, no etiquetas libres. Sin esta validación,
  # `{ "a" = subnet1, "b" = subnet2 }` cumpliría «2 subredes» sin garantizar dos
  # zonas reales, que es justo lo que la HA necesita para sobrevivir a la caída
  # de una AZ.
  validation {
    condition     = alltrue([for az in keys(var.subnet_ids) : can(regex("^[a-z]{2}-[a-z]+-[0-9][a-z]$", az))])
    error_message = "Las claves de subnet_ids deben ser nombres de AZ (p. ej. us-east-2a, us-east-2b)."
  }
}

variable "sg_redis_id" {
  description = "Security group de Redis, propiedad de I-010 (ingress 6379 sólo desde el backend)"
  type        = string

  validation {
    condition     = can(regex("^sg-[0-9a-f]{8,17}$", var.sg_redis_id))
    error_message = "sg_redis_id debe tener formato de security group real (sg-...)."
  }
}

variable "sg_backend_id" {
  description = "Security group del backend; se compara para impedir reutilizar el mismo SG"
  type        = string

  validation {
    condition     = can(regex("^sg-[0-9a-f]{8,17}$", var.sg_backend_id))
    error_message = "sg_backend_id debe tener formato de security group real (sg-...)."
  }
}

variable "motor" {
  description = "Motor de caché; el SDD exige Redis OSS"
  type        = string
  default     = "redis"

  validation {
    condition     = var.motor == "redis"
    error_message = "Valkey u otro motor exige ADR humano explícito; I-050 implementa Redis OSS."
  }
}

variable "version_motor" {
  description = "Versión de Redis OSS verificada en I-000 (hasta 7.1, familia redis7)"
  type        = string
  default     = "7.1"

  validation {
    condition     = can(regex("^7\\.[0-9]$", var.version_motor))
    error_message = "I-000 verificó Redis OSS hasta 7.1; otra versión exige verificación previa."
  }
}

variable "tipo_nodo" {
  description = "Tipo de nodo; cache.t4g.micro es el único presupuestado en I-000"
  type        = string
  default     = "cache.t4g.micro"

  validation {
    condition     = var.tipo_nodo == "cache.t4g.micro"
    error_message = "I-000 presupuesta cache.t4g.micro; otro tipo exige recotización y Gate."
  }
}

variable "num_nodos" {
  description = <<-EOT
    Número de nodos de caché (primario incluido). `1` es la topología I-050
    desplegada y el valor por defecto. `2` (primario + réplica) sólo se admite
    con `habilitar_ha = true` y exige `habilitar_failover = true`; una
    precondition bloquea cualquier combinación intermedia.
  EOT
  type        = number
  default     = 1

  validation {
    condition     = var.num_nodos == 1 || var.num_nodos == 2
    error_message = "Sólo se admiten 1 nodo (I-050) o 2 nodos con habilitar_ha; más réplicas exigen recotización y Gate propios."
  }
}

variable "habilitar_failover" {
  description = "Failover automático; sólo válido con más de un nodo (una caché no es HA)"
  type        = bool
  default     = false
}

# --- H09: ruta opt-in de alta disponibilidad ---------------------------------
#
# El recurso administrado es `aws_elasticache_replication_group`, por lo que la
# HA se obtiene modificando atributos in-place (num_cache_clusters, failover y
# Multi-AZ) y **no** recreando el grupo ni cambiando el endpoint primario. La
# ruta está apagada por defecto: con `habilitar_ha = false` las expresiones del
# recurso son idénticas a I-050 y el plan no cambia.
#
# Ver `sdd/_control/H08/REDIS_HA_H09.md` para el diseño, el coste y el runbook.

variable "habilitar_ha" {
  description = <<-EOT
    Autoriza la topología de alta disponibilidad (primario + réplica en otra AZ,
    failover automático y Multi-AZ). Con `true` se exigen además
    `num_nodos = 2`, `habilitar_failover = true`, `aplicar_inmediatamente = true`,
    una frase de Gate en `autorizacion_ha` y presupuesto declarado y suficiente.
    Con `false` (default) el plan es idéntico a I-050: cero cambios.
  EOT
  type        = bool
  default     = false
}

variable "autorizacion_ha" {
  description = <<-EOT
    Frase del Gate humano que autoriza el cambio de topología. Obligatoria
    cuando `habilitar_ha = true`; el patrón impide valores de relleno. No es un
    secreto: es el identificador de la aprobación.
  EOT
  type        = string
  default     = ""

  validation {
    condition = (
      var.autorizacion_ha == "" ||
      can(regex("^APRUEBO_HA_REDIS_[A-Za-z0-9_.:-]{8,}$", var.autorizacion_ha))
    )
    error_message = "autorizacion_ha debe ser una frase de Gate con formato APRUEBO_HA_REDIS_<alcance> (o vacía si habilitar_ha = false)."
  }
}

variable "aplicar_inmediatamente" {
  description = <<-EOT
    `apply_immediately` de ElastiCache. Se mantiene en `false` en I-050 para no
    alterar la topología fuera de ventana. La HA exige `true`: sin aplicación
    inmediata, el failover quedaría programado para la ventana de mantenimiento
    y no sería verificable en el mismo apply.
  EOT
  type        = bool
  default     = false
}

variable "horas_proyeccion_ha" {
  description = <<-EOT
    Horas del periodo que debe cubrir el incremento de coste (p. ej. 432 h =
    18 días del 2026-11-30 al 2026-12-18). Obligatoria y > 0 para habilitar la
    HA; la precondition de presupuesto falla cerrado si falta.
  EOT
  type        = number
  default     = null

  validation {
    condition     = var.horas_proyeccion_ha == null || var.horas_proyeccion_ha > 0
    error_message = "horas_proyeccion_ha debe ser positiva (null sólo se admite con habilitar_ha = false)."
  }
}

variable "creditos_disponibles_usd" {
  description = <<-EOT
    Créditos verificados disponibles en la cuenta (lectura read-only del Gate).
    Obligatorio para habilitar la HA; no se acepta un valor inventado ni
    asumido de I-000.
  EOT
  type        = number
  default     = null

  validation {
    condition     = var.creditos_disponibles_usd == null || var.creditos_disponibles_usd >= 0
    error_message = "creditos_disponibles_usd no puede ser negativo."
  }
}

variable "reserva_creditos_usd" {
  description = "Créditos que deben seguir disponibles después del incremento (política FinOps de reserva)"
  type        = number
  default     = 25

  validation {
    condition     = var.reserva_creditos_usd >= 0
    error_message = "La reserva no puede ser negativa."
  }
}

# Precios documentados en `infra/finops/precios_us-east-2.json` (VERIFIED_AWS,
# 2026-11-06). Se declaran como variables para que un cambio de tarifa exija un
# cambio visible y revisable, no un número escondido en un comentario.

variable "precio_nodo_hora_usd" {
  description = "USD por nodo-hora de cache.t4g.micro Redis OSS (ELASTICACHE_REDIS_T4G_MICRO_HORA)"
  type        = number
  default     = 0.016

  validation {
    condition     = var.precio_nodo_hora_usd > 0
    error_message = "El precio por nodo-hora debe ser positivo."
  }
}

variable "gb_interaz_proyectados" {
  description = <<-EOT
    GB de transferencia inter-AZ proyectados para el periodo (replicación
    primario -> réplica y lecturas). I-000 modeló 10 GB; es un valor
    **modelado**, no medido, y se declara como tal.
  EOT
  type        = number
  default     = 10

  validation {
    condition     = var.gb_interaz_proyectados >= 0
    error_message = "Los GB inter-AZ proyectados no pueden ser negativos."
  }
}

variable "precio_interaz_gb_usd" {
  description = "USD por GB de transferencia regional (ELASTICACHE_INTERAZ_GB)"
  type        = number
  default     = 0.01

  validation {
    condition     = var.precio_interaz_gb_usd >= 0
    error_message = "El precio por GB inter-AZ no puede ser negativo."
  }
}

variable "puerto" {
  description = "Puerto de Redis; I-010 ya permite 6379 desde el backend"
  type        = number
  default     = 6379

  validation {
    condition     = var.puerto == 6379
    error_message = "I-010 sólo autoriza 6379 entre backend y Redis."
  }
}

variable "cifrado_en_transito" {
  description = "TLS obligatorio (INF-050-03)"
  type        = bool
  default     = true
}

variable "cifrado_en_reposo" {
  description = "Cifrado en reposo obligatorio cuando el motor lo soporta"
  type        = bool
  default     = true
}

variable "password_aplicacion" {
  description = <<-EOT
    Contraseña del usuario RBAC de la aplicación. **Sensible**: no se versiona,
    no se escribe en `tfvars` del repositorio y en despliegue provendrá de un
    mecanismo aprobado (RFC-004, aún PROPUESTO). El valor real no se conoce en
    I-050 porque no hay despliegue.
  EOT
  type        = string
  sensitive   = true
  default     = ""

  validation {
    condition     = var.password_aplicacion == "" || length(var.password_aplicacion) >= 16
    error_message = "La contraseña RBAC debe tener al menos 16 caracteres (límite de ElastiCache)."
  }
}

variable "passwords_aplicacion" {
  description = <<-EOT
    Contraseñas simultáneas del usuario RBAC `nexum-app` para rotación en dos
    fases (H09). ElastiCache admite como máximo 2 contraseñas activas por
    usuario: la fase A publica `[antigua, nueva]` y la fase D (fuera de este
    contrato) retira la antigua. Si la lista está vacía se usa
    `password_aplicacion` (retrocompatibilidad con I-050). **Sensible**: el
    valor llega desde la custodia fuera del repositorio y nunca se versiona.
  EOT
  type        = list(string)
  sensitive   = true
  default     = []

  validation {
    condition     = length(var.passwords_aplicacion) <= 2
    error_message = "ElastiCache admite como máximo 2 contraseñas simultáneas por usuario (rotación en dos fases)."
  }

  validation {
    condition     = length(distinct(var.passwords_aplicacion)) == length(var.passwords_aplicacion)
    error_message = "La lista de contraseñas RBAC no puede contener duplicados."
  }

  validation {
    condition     = alltrue([for p in var.passwords_aplicacion : length(p) >= 16])
    error_message = "Cada contraseña RBAC debe tener al menos 16 caracteres; no se admite ningún elemento vacío."
  }
}

variable "etiquetas" {
  description = "Etiquetas adicionales"
  type        = map(string)
  default     = {}
}
