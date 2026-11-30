# I-050 — Redis OSS compartido (ElastiCache) para las dos instancias Go.
#
# Alternativa implementada (ver `sdd/_control/H08/ADR_REDIS_PROVEEDOR.md`):
# ElastiCache **Redis OSS** node-based, 1 nodo `cache.t4g.micro`, sin réplicas,
# tal como queda trazado en I-000 (SKU `VERIFIED_AWS` 0.016 USD/nodo-hora,
# escenario C: 1080 nodo-hora = 17.2800 USD/45 d).
#
# H09 añade una **ruta opt-in de alta disponibilidad** sin recrear el grupo:
# el recurso ya es `aws_elasticache_replication_group`, así que primario +
# réplica, failover automático y Multi-AZ son modificaciones in-place y el
# endpoint primario se conserva. Con `habilitar_ha = false` (default) todas las
# expresiones del recurso son las de I-050 y el plan no cambia. Diseño, coste y
# runbook en `sdd/_control/H08/REDIS_HA_H09.md`.
#
# Requisitos aplicados (INF-050-01..07, A-080):
#  - Servicio administrado Redis OSS (nunca Valkey ni serverless sin ADR).
#  - Red privada: subnet group con las 2 subredes privadas de I-010 y el SG
#    `redis` de I-010, que sólo admite 6379 desde el SG del backend.
#  - Cifrado en tránsito (TLS) + en reposo, y usuario RBAC dedicado con
#    contraseña rotable que **nunca** se versiona (llega por variable sensible).
#  - Política de evicción `volatile-lru` en un parameter group `redis7`: sólo se
#    expulsan claves con TTL, nunca datos sin expiración.
#  - Sin snapshots (`snapshot_retention_limit = 0`): Redis es caché y DynamoDB es
#    la fuente de verdad (INF-050-05); no se paga retención de un dato recuperable.
#  - Por defecto, un solo nodo = punto único de fallo declarado, no HA.
#
# Nada de esto se aplica en I-050: `terraform plan/apply` están denegados.

terraform {
  required_version = ">= 1.4.0, < 2.0.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.72"
    }
  }
}

locals {
  nombre   = "${var.proyecto}-${var.entorno}"
  subredes = [for az in sort(keys(var.subnet_ids)) : var.subnet_ids[az]]

  # Rotación de la contraseña RBAC en dos fases (H09). La lista
  # `passwords_aplicacion` tiene prioridad; si está vacía se conserva la
  # contraseña individual de I-050 (retrocompatibilidad). Se emite en el orden
  # recibido —antigua primero y nueva después— por legibilidad del plan; el
  # proveedor AWS modela `passwords` como un conjunto y ElastiCache no define
  # un orden de rotación: durante la fase A ambas contraseñas son válidas.
  passwords_efectivas = length(var.passwords_aplicacion) > 0 ? var.passwords_aplicacion : compact([var.password_aplicacion])

  # H09: proyección de coste del nodo extra y del tráfico inter-AZ. No crea
  # recursos ni se factura al planificar; sirve para que la precondition de
  # presupuesto compare cifras declaradas en lugar de confiar en un comentario.
  horas_ha                 = coalesce(var.horas_proyeccion_ha, 0)
  coste_nodo_ha_usd        = local.horas_ha * var.precio_nodo_hora_usd
  coste_interaz_ha_usd     = var.gb_interaz_proyectados * var.precio_interaz_gb_usd
  coste_incremental_ha_usd = local.coste_nodo_ha_usd + local.coste_interaz_ha_usd
  creditos_ha_usd          = coalesce(var.creditos_disponibles_usd, -1)
}

resource "terraform_data" "validacion_redis" {
  input = {
    nodos    = var.num_nodos
    subredes = length(local.subredes)
    motor    = var.motor
    tls      = var.cifrado_en_transito
  }

  lifecycle {
    precondition {
      condition     = length(local.subredes) == 2
      error_message = "El subnet group de ElastiCache exige las 2 subredes privadas de I-010 (GOV-02)."
    }

    precondition {
      condition     = var.sg_redis_id != var.sg_backend_id
      error_message = "El SG de Redis y el del backend deben ser distintos (mínimo privilegio)."
    }

    precondition {
      condition     = var.motor == "redis"
      error_message = "El SDD exige Redis OSS; Valkey u otro motor requiere ADR humano explícito."
    }

    precondition {
      condition     = var.cifrado_en_transito && var.cifrado_en_reposo
      error_message = "INF-050-03 exige TLS en tránsito y cifrado en reposo; no son opcionales."
    }

    precondition {
      condition     = var.habilitar_failover == (var.num_nodos > 1)
      error_message = "El failover automático sólo puede activarse con más de un nodo; una sola caché no es HA."
    }

    # Un solo estado intermedio posible: o topología I-050 (1 nodo, sin
    # failover) o HA completa (2 nodos, failover y Multi-AZ). Esto impide
    # «2 nodos sin failover» (paga una réplica que no se promueve) y
    # «habilitar_ha sin réplica» (declara HA que no existe).
    precondition {
      condition     = var.habilitar_ha == (var.num_nodos == 2)
      error_message = "La HA exige exactamente 2 nodos (primario + réplica) y 2 nodos exigen habilitar_ha = true; no se admite un estado intermedio."
    }

    # Las claves del mapa son AZs; deben pertenecer a la región del módulo. Sin
    # esto, dos subredes de regiones distintas cumplirían «2 zonas» sin serlo.
    precondition {
      condition     = alltrue([for az in keys(var.subnet_ids) : startswith(az, var.region)])
      error_message = "Las 2 AZ del subnet group deben pertenecer a la región indicada en `region`."
    }

    precondition {
      condition     = length(local.passwords_efectivas) >= 1 && length(local.passwords_efectivas) <= 2
      error_message = "Se exige 1 o 2 contraseñas RBAC simultáneas; ElastiCache no admite más de 2 para rotar."
    }

    precondition {
      condition     = length(distinct(local.passwords_efectivas)) == length(local.passwords_efectivas)
      error_message = "Las contraseñas RBAC no pueden repetirse: un duplicado no aporta una segunda credencial válida."
    }

    precondition {
      condition     = alltrue([for p in local.passwords_efectivas : length(p) >= 16])
      error_message = "Cada contraseña RBAC debe tener al menos 16 caracteres; no se admite ninguna vacía (RFC-004 en despliegue)."
    }

    precondition {
      condition     = var.password_aplicacion == "" || contains(local.passwords_efectivas, var.password_aplicacion)
      error_message = "Si se declara `password_aplicacion` junto a `passwords_aplicacion`, debe figurar en la lista; no se ignora un valor en silencio."
    }

    precondition {
      condition     = var.sg_redis_id != var.sg_backend_id && var.cifrado_en_transito
      error_message = "Redis debe ser privado y usar TLS; el usuario default sustituido no debe quedar accesible."
    }

    # --- Guardas de la ruta HA ------------------------------------------------
    #
    # TLS, cifrado en reposo, RBAC, tipo de nodo, puerto, SG distinto, dos
    # subredes y motor Redis se validan de forma **incondicional** arriba: no
    # existe ninguna variable que permita relajarlos, así que la HA no puede
    # degradar la seguridad para activarse. Estas guardas añaden lo específico
    # de la topología: un solo estado coherente, Gate humano explícito,
    # aplicación inmediata verificable y presupuesto declarado.
    precondition {
      condition     = !var.habilitar_ha || can(regex("^APRUEBO_HA_REDIS_[A-Za-z0-9_.:-]{8,}$", var.autorizacion_ha))
      error_message = "habilitar_ha exige una frase de Gate humano en `autorizacion_ha` (APRUEBO_HA_REDIS_<alcance>); no se activa HA por defecto ni por omisión."
    }

    # Con `apply_immediately = false` el cambio quedaría programado para la
    # ventana de mantenimiento: el plan diría «ok» y la topología seguiría
    # siendo de un nodo. La HA exige verificación en el mismo apply.
    precondition {
      condition     = !var.habilitar_ha || var.aplicar_inmediatamente
      error_message = "habilitar_ha exige aplicar_inmediatamente = true; de lo contrario el failover se difiere a la ventana y no es verificable."
    }

    # Presupuesto: se compara el incremento proyectado (nodo extra + inter-AZ)
    # con los créditos verificados menos la reserva. Sin horas o sin créditos
    # declarados la condición es falsa: falla cerrado, no asume saldo de I-000.
    precondition {
      condition = (
        !var.habilitar_ha ||
        (local.horas_ha > 0 &&
          local.creditos_ha_usd >= 0 &&
          local.creditos_ha_usd >= local.coste_incremental_ha_usd + var.reserva_creditos_usd
        )
      )
      error_message = "La HA exige horas_proyeccion_ha > 0 y creditos_disponibles_usd verificados que cubran coste_incremental + reserva_creditos_usd."
    }
  }
}

resource "aws_elasticache_subnet_group" "redis" {
  name        = "${local.nombre}-redis-subredes"
  description = "Subredes privadas de I-010 para Redis OSS compartido"
  subnet_ids  = local.subredes

  tags = merge(
    {
      Name = "${local.nombre}-redis-subredes"
      Spec = "I-050-redis-distribuido"
    },
    var.etiquetas
  )
}

# Sólo se expulsan claves con TTL: la caché no puede quedarse sin espacio y
# expulsar datos sin expiración (A-080: claves con versión + TTL).
resource "aws_elasticache_parameter_group" "redis" {
  name        = "${local.nombre}-redis7-cache-ttl"
  family      = "redis7"
  description = "Politica de cache Nexum (eviccion solo de claves con TTL)"

  parameter {
    name  = "maxmemory-policy"
    value = "volatile-lru"
  }

  tags = merge(
    {
      Name = "${local.nombre}-redis7-cache-ttl"
      Spec = "I-050-redis-distribuido"
    },
    var.etiquetas
  )
}

# Usuario RBAC dedicado (INF-050-03): sin usuario por defecto, sin comandos
# administrativos ni peligrosos, y limitado al espacio de claves `nexum:` de A-080.
#
# Política: se parte de `-@all` y se conceden sólo las categorías que A-080 exige
# (lecturas, escrituras, TTL/keyspace, scripts Lua para rate limiting atómico,
# transacciones y comandos de conexión). Los nombres de categoría son los de
# `ACL CAT` de Redis OSS (nótese `transaction` en singular). Se deniegan además
# comandos peligrosos que llegan incluidas en @read/@write/@keyspace y que la
# caché no necesita: recorrido de claves (KEYS/SCAN/RANDOMKEY), restauración de
# valores serializados (RESTORE, permite envenenar la caché), MIGRATE (permitiría
# exfiltrar datos a otro servidor Redis) y SORT (acceso indirecto por BY/GET).
resource "aws_elasticache_user" "aplicacion" {
  user_id       = "${var.proyecto}-app"
  user_name     = "${var.proyecto}-app"
  engine        = "redis"
  access_string = "on ~nexum:* -@all +@read +@write +@keyspace +@scripting +@transaction +@connection -keys -scan -randomkey -restore -migrate -sort"

  authentication_mode {
    type      = "password"
    passwords = local.passwords_efectivas
  }

  tags = merge(
    {
      Name = "${var.proyecto}-redis-app"
      Spec = "I-050-redis-distribuido"
    },
    var.etiquetas
  )
}

# ElastiCache **añade automáticamente** un usuario `default` con `on ~* +@all` a
# todos los grupos de usuarios y no permite borrarlo (RBAC, doc oficial). No basta
# con no crearlo: hay que SUSTITUIRLO creando otro usuario cuyo `user_name` sea
# `default`, deshabilitado (`off ~* -@all`) y sin contraseña, y añadirlo al grupo.
resource "aws_elasticache_user" "default_deshabilitado" {
  user_id       = "${var.proyecto}-default-off"
  user_name     = "default"
  engine        = "redis"
  access_string = "off ~* -@all"

  authentication_mode {
    type = "no-password-required"
  }

  tags = merge(
    {
      Name = "${var.proyecto}-redis-default-off"
      Spec = "I-050-redis-distribuido"
    },
    var.etiquetas
  )

  # Deriva de representacion del proveedor AWS: la API devuelve `no-password` aunque la
  # configuracion declarada es `no-password-required`. El control real de seguridad de este
  # usuario es `access_string = "off ~* -@all"` (sin acceso), no el modo de autenticacion.
  # Sin este ignore_changes, cada plan de aplicacion propondria un update de Redis ajeno a
  # la release. Si en el futuro se cambiara el modo de autenticacion, debe hacerse con un
  # cambio explicito de `access_string`/usuario y su propio Gate.
  lifecycle {
    ignore_changes = [authentication_mode]
  }
}

resource "aws_elasticache_user_group" "aplicacion" {
  engine        = "redis"
  user_group_id = "${var.proyecto}-app"

  # El grupo contiene exactamente dos identidades: la aplicación (con contraseña)
  # y el `default` deshabilitado que sustituye al permisivo automático.
  user_ids = [
    aws_elasticache_user.aplicacion.user_id,
    aws_elasticache_user.default_deshabilitado.user_id,
  ]

  tags = merge(
    {
      Name = "${var.proyecto}-redis-app-group"
      Spec = "I-050-redis-distribuido"
    },
    var.etiquetas
  )
}

resource "aws_elasticache_replication_group" "redis" {
  replication_group_id = "${local.nombre}-redis"
  description          = "Redis OSS compartido por las 2 instancias Go (cache y rate limiting)"

  engine         = var.motor
  engine_version = var.version_motor
  node_type      = var.tipo_nodo
  port           = var.puerto

  # Un único nodo compartido por defecto: punto único de fallo declarado
  # (INF-050-02). Con `habilitar_ha` pasa a primario + réplica in-place; el
  # endpoint primario no cambia.
  num_cache_clusters         = var.num_nodos
  automatic_failover_enabled = var.habilitar_failover
  multi_az_enabled           = var.habilitar_failover

  subnet_group_name    = aws_elasticache_subnet_group.redis.name
  security_group_ids   = [var.sg_redis_id]
  parameter_group_name = aws_elasticache_parameter_group.redis.name

  # Autenticación gestionada por RBAC; sin `auth_token` en texto en el grupo.
  user_group_ids = [aws_elasticache_user_group.aplicacion.user_group_id]

  at_rest_encryption_enabled = var.cifrado_en_reposo
  transit_encryption_enabled = var.cifrado_en_transito

  # Sin backups: Redis es caché y DynamoDB es la fuente de verdad (INF-050-05).
  snapshot_retention_limit = 0

  # `false` en I-050: los cambios esperan a la ventana de mantenimiento. La HA
  # exige `true` (precondition) para que la promoción sea verificable en el
  # mismo apply y no un cambio silencioso semanas después.
  apply_immediately          = var.aplicar_inmediatamente
  auto_minor_version_upgrade = true

  tags = merge(
    {
      Name = "${local.nombre}-redis"
      Spec = "I-050-redis-distribuido"
    },
    var.etiquetas
  )
}
