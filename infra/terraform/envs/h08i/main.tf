terraform {
  # 1.10 es el mínimo que soporta locking nativo de S3 (`use_lockfile`), que es el
  # mecanismo vigente; el locking con DynamoDB está deprecado. Terraform instalado
  # en el entorno: 1.16.6.
  required_version = ">= 1.10.0, < 2.0.0"

  required_providers {
    aws = {
      source = "hashicorp/aws"
      # `aws_cloudfront_vpc_origin` existe desde el proveedor 5.72.0.
      version = "~> 5.72"
    }
  }

  # Sin bloque backend: la validación local se hace con
  # `terraform init -backend=false`. El backend real (S3 + DynamoDB) se define
  # en I-070 con su propio Gate.
}

provider "aws" {
  region = var.region

  default_tags {
    tags = merge(
      {
        Proyecto = "Nexum-Backend"
        Spec     = "I-010-red-vpc"
        Entorno  = var.entorno
        Gestion  = "terraform"
      },
      var.etiquetas
    )
  }
}

# H09-2: WAF de scope CLOUDFRONT. AWS sólo permite crear/administrar estas
# WebACL en us-east-1, con independencia de la región del resto del stack.
# La simulación IAM+SCP del 2026-11-28 devolvió `allowed` para
# `wafv2:CreateWebACL`/`AssociateWebACL` con `aws:RequestedRegion=us-east-1`.
provider "aws" {
  alias  = "us_east_1"
  region = "us-east-1"

  default_tags {
    tags = merge(
      {
        Proyecto = "Nexum-Backend"
        Spec     = "H09-2-waf"
        Entorno  = var.entorno
        Gestion  = "terraform"
      },
      var.etiquetas
    )
  }
}

# RFC-011 — Nombres deterministas de los buckets y de las identidades de
# publicación. Se derivan de la cuenta para poder referenciar los ARN sin
# crear un ciclo entre los roles y los módulos que crean los buckets.
data "aws_caller_identity" "actual" {}

locals {
  cuenta_id = data.aws_caller_identity.actual.account_id

  bucket_artefactos_nombre = lower("nexum-${var.entorno}-artefactos-${local.cuenta_id}")
  bucket_secretos_nombre   = lower("nexum-${var.entorno}-secretos-${local.cuenta_id}")

  # Nombres de rol esperados. Se declaran aparte porque `checks.tf` los compara
  # con `module.identidades.nombres` en una **precondition bloqueante** (los
  # `check` sólo advierten y no detienen el apply).
  nombre_artefactos_publicador = lower("nexum-${var.entorno}-artefactos-publicador")
  nombre_secretos_publicador   = lower("nexum-${var.entorno}-secretos-publicador")
  nombre_secretos_gestor_iac   = lower("nexum-${var.entorno}-secretos-gestor-iac")

  # ARN derivados del ID de cuenta y del nombre de rol que crea el módulo
  # `identidades_publicacion`. No son valores inventados: son la forma canónica
  # del ARN de un rol de IAM en esta cuenta. Al ser función determinista de
  # (cuenta, nombre), la precondition sobre el nombre garantiza el ARN; el `check`
  # sobre el ARN real añade la comprobación en el apply.
  arn_artefactos_publicador = "arn:aws:iam::${local.cuenta_id}:role/${local.nombre_artefactos_publicador}"
  arn_secretos_publicador   = "arn:aws:iam::${local.cuenta_id}:role/${local.nombre_secretos_publicador}"
  arn_secretos_gestor_iac   = "arn:aws:iam::${local.cuenta_id}:role/${local.nombre_secretos_gestor_iac}"

  # Rollback mínimo que la lista de custodia debe conservar. v0.19.2 estuvo
  # desplegado en LT v17 y v0.20.0 es el release posterior: si falta cualquiera,
  # un instance_refresh hacia atrás falla con AccessDenied al descargar el
  # binario o la unidad. El `check` de checks.tf avisa; no crea recursos.
  artefactos_release_requeridos = [
    "arn:aws:s3:::${local.bucket_artefactos_nombre}/releases/v0.19.2+3098f379d7ab/nexum-backend-linux-arm64",
    "arn:aws:s3:::${local.bucket_artefactos_nombre}/releases/v0.19.2+3098f379d7ab/nexum-backend.service",
    "arn:aws:s3:::${local.bucket_artefactos_nombre}/releases/v0.20.0+4bf6758d372/nexum-backend-linux-arm64",
    "arn:aws:s3:::${local.bucket_artefactos_nombre}/releases/v0.20.0+4bf6758d372/nexum-backend.service",
  ]
}

module "red" {
  source = "../../modules/red"

  proyecto                     = "nexum"
  entorno                      = var.entorno
  region                       = var.region
  cidr_vpc                     = var.cidr_vpc
  bits_subredes                = var.bits_subredes
  zonas                        = var.zonas
  puerto_backend               = var.puerto_backend
  ventana_mantenimiento_activa = var.ventana_mantenimiento_activa
  habilitar_endpoint_ses       = var.habilitar_endpoint_ses
}

output "vpc_id" {
  value = module.red.vpc_id
}

output "subredes_privadas" {
  value = module.red.subredes_privadas
}

output "security_groups" {
  value = module.red.security_groups
}

output "interface_endpoint_permanente" {
  value = module.red.interface_endpoint_permanente
}

# --- Egreso FCM/OAuth: NAT Gateway 1 AZ (count=0 por defecto) ---------------
#
# El bloque existe siempre, pero `count = 0` mientras
# `habilitar_egreso_fcm = false`: no crea recursos y no cambia el plan actual.
# Al activarlo, usa la VPC, el IGW y la route table privada reales de I-010.
# La subred pública es nueva y dedicada al NAT; el entorno no tenía ninguna.
module "egreso_fcm" {
  count = var.habilitar_egreso_fcm ? 1 : 0

  source = "../../modules/egreso_fcm"

  habilitar = var.habilitar_egreso_fcm

  proyecto = "nexum"
  entorno  = var.entorno
  region   = var.region

  vpc_id              = module.red.vpc_id
  internet_gateway_id = module.red.internet_gateway_id
  zona                = var.egreso_fcm_az
  subred_publica_cidr = var.egreso_fcm_cidr_publica

  private_route_table_ids = [module.red.route_table_privada]

  backend_security_group_id   = module.red.security_groups["backend"]
  cidr_egreso_https           = var.egreso_fcm_cidr_https
  prefix_list_egreso_https_id = var.egreso_fcm_prefix_list_id

  etiquetas = var.etiquetas
}

output "egreso_fcm" {
  description = "NAT Gateway 1 AZ, EIP, ruta privada y regla 443; null si está deshabilitado"
  value = var.habilitar_egreso_fcm ? {
    nat_gateway_id          = module.egreso_fcm[0].nat_gateway_id
    eip                     = module.egreso_fcm[0].eip
    private_route_table_ids = module.egreso_fcm[0].private_route_table_ids
    public_subnet_id        = module.egreso_fcm[0].public_subnet_id
    regla_egreso_id         = module.egreso_fcm[0].regla_egreso_id
    cidr_egreso_https       = module.egreso_fcm[0].cidr_egreso_https
    punto_unico_de_fallo    = module.egreso_fcm[0].punto_unico_de_fallo
    estado                  = module.egreso_fcm[0].estado
  } : null
}

# Etapa inicial: no instanciar EC2 hasta publicar artefactos y verificar SHA.
# El módulo I-020 conserva capacidad fija de DOS instancias cuando se habilita.
module "computo" {
  count = var.desplegar_aplicacion ? 1 : 0

  source = "../../modules/computo"

  proyecto      = "nexum"
  entorno       = var.entorno
  region        = var.region
  subnet_ids    = module.red.subredes_privadas
  sg_backend_id = module.red.security_groups["backend"]

  puerto_backend = var.puerto_backend

  asg_launch_template_version = var.asg_launch_template_version

  iam_instance_profile_name = module.iam.runtime_instance_profile_name
  secretos_s3_uri           = var.secretos_version == "" ? "" : "${module.secretos.secrets_uri_base}${var.secretos_version}/secrets.json"
  root_volume_gb            = var.root_volume_gb
  artefacto_s3_uri          = var.artefacto_s3_uri
  artefacto_sha256          = var.artefacto_sha256
  unidad_s3_uri             = var.unidad_s3_uri
  unidad_sha256             = var.unidad_sha256
  ami_id                    = var.ami_id

  # H09-2: agente CloudWatch reproducible. Deshabilitado por defecto para no
  # cambiar el plan vigente; al habilitarlo, la precondition de `computo` exige
  # URI/SHA/version del pin y el objeto debe existir en el bucket.
  habilitar_cloudwatch_agent = var.habilitar_cloudwatch_agent
  cloudwatch_log_group       = local.log_group_backend_name
  agente_cloudwatch_uri      = local.agente_cloudwatch_uri
  agente_cloudwatch_sha256   = local.agente_cloudwatch_lock.sha256
  agente_cloudwatch_version  = local.agente_cloudwatch_lock.version
}

output "asg_name" {
  value = var.desplegar_aplicacion ? module.computo[0].asg_name : null
}

output "capacidad_computo" {
  value = var.desplegar_aplicacion ? module.computo[0].capacidad : null
}

output "cpu_credits" {
  value = var.desplegar_aplicacion ? module.computo[0].cpu_credits : null
}

output "health_endpoints" {
  value = var.desplegar_aplicacion ? module.computo[0].health_endpoints : null
}

# --- H09-2: WAF (CloudFront global o ALB regional) --------------------------

module "waf" {
  source = "../../modules/waf"

  providers = {
    aws        = aws
    aws.global = aws.us_east_1
  }

  proyecto  = "nexum"
  entorno   = var.entorno
  etiquetas = var.etiquetas

  habilitar                = var.waf_habilitado
  scope                    = var.waf_scope
  region_global            = "us-east-1"
  modo                     = var.waf_modo
  modo_rate_limit          = var.waf_modo_rate_limit
  waf_rate_limit_bloquea   = var.waf_rate_limit_bloquea
  modo_common              = var.waf_modo_common
  modo_bad_inputs          = var.waf_modo_bad_inputs
  rate_limit               = var.waf_rate_limit
  forwarded_ip_header      = var.waf_forwarded_ip_header
  fallback_behavior        = var.waf_fallback_behavior
  habilitar_logging_waf    = var.waf_logging_habilitado
  retencion_logging_dias   = var.waf_logging_retencion_dias
  logging_waf_skip_destroy = var.waf_logging_skip_destroy
}

output "waf" {
  description = "WebACL declarada (no aplicada), reglas, modo y logging"
  value = {
    arn             = module.waf.arn
    name            = module.waf.name
    scope           = module.waf.scope
    modo            = module.waf.modo
    modos_efectivos = module.waf.modos_efectivos
    reglas          = module.waf.reglas
    rate_limit      = module.waf.rate_limit
    logging         = module.waf.logging
    estado          = module.waf.estado
    asociacion      = var.waf_scope == "CLOUDFRONT" ? "web_acl_id de la distribucion" : "aws_wafv2_web_acl_association sobre el ALB"
  }
}

# En scope REGIONAL la WebACL no se asocia por `web_acl_id` (eso es sólo
# CloudFront): se asocia al ALB interno con `aws_wafv2_web_acl_association`.
# La asociación vive en la raíz para no crear dependencia WAF -> balanceo dentro
# del módulo y evitar un ciclo con `web_acl_arn`.
resource "aws_wafv2_web_acl_association" "alb" {
  count = var.waf_habilitado && var.waf_scope == "REGIONAL" && var.desplegar_aplicacion ? 1 : 0

  resource_arn = module.balanceo[0].alb_arn
  web_acl_arn  = module.waf.arn
}

# --- I-030: balanceo interno + publicación HTTPS por CloudFront (D2) -------

module "balanceo" {
  count = var.desplegar_aplicacion ? 1 : 0

  source = "../../modules/balanceo"

  proyecto = "nexum"
  entorno  = var.entorno
  region   = var.region
  vpc_id   = module.red.vpc_id

  subnet_ids    = module.red.subredes_privadas
  sg_alb_id     = module.red.security_groups["alb"]
  sg_backend_id = module.red.security_groups["backend"]
  asg_name      = module.computo[0].asg_name

  puerto_backend         = var.puerto_backend
  health_check_path      = var.health_check_path
  cloudfront_price_class = var.cloudfront_price_class

  # H09-2 — WAF, TLS y protección de borrado.
  # El ARN se calcula en `module.waf`, que no depende de esta distribución: no
  # hay ciclo. Sólo se asocia en scope CLOUDFRONT; en REGIONAL la asociación se
  # hace contra el ALB en la raíz.
  web_acl_arn              = var.waf_habilitado && var.waf_scope == "CLOUDFRONT" ? module.waf.arn : ""
  proteccion_borrado_alb   = var.alb_proteccion_borrado
  certificado_acm_arn      = var.cloudfront_certificado_acm_arn
  dominios_alternativos    = var.cloudfront_dominios_alternativos
  minimum_protocol_version = var.cloudfront_minimum_protocol_version
  habilitar_hsts           = var.cloudfront_habilitar_hsts
}

output "balanceo" {
  description = "ALB interno, target group, VPC origin y dominio CloudFront"
  value = var.desplegar_aplicacion ? {
    alb_arn            = module.balanceo[0].alb_arn
    alb_es_interno     = module.balanceo[0].alb_es_interno
    target_group_arn   = module.balanceo[0].target_group_arn
    listener           = module.balanceo[0].listener_http_privado
    health_check       = module.balanceo[0].health_check
    vpc_origin_id      = module.balanceo[0].vpc_origin_id
    cloudfront_domain  = module.balanceo[0].cloudfront_domain_name
    cloudfront_id      = module.balanceo[0].cloudfront_distribution_id
    certificado        = module.balanceo[0].cloudfront_certificado
    sin_cache          = module.balanceo[0].sin_cache
    waf                = module.balanceo[0].waf
    proteccion_borrado = module.balanceo[0].proteccion_borrado
    estado_despliegue  = module.balanceo[0].estado_despliegue
  } : null
}

# --- I-040: DynamoDB (tabla única A-060) -----------------------------------

module "dynamodb" {
  source = "../../modules/dynamodb"

  proyecto = "nexum"
  entorno  = var.entorno
  region   = var.region

  nombre_tabla       = var.dynamodb_nombre_tabla
  atributo_ttl       = var.dynamodb_atributo_ttl
  pitr_habilitado    = var.dynamodb_pitr_habilitado
  proteccion_borrado = var.dynamodb_proteccion_borrado
  habilitar_gsi2     = var.dynamodb_habilitar_gsi2
}

# --- I-060: IAM runtime + trust-only OIDC contracts ------------------------


# ARTIFACT_DELIVERY: nombre determinista del bucket de artefactos. Se replica aqui
# para no crear un ciclo artefactos -> iam -> artefactos al conceder GetObject al
# runtime. Una prueba de contrato verifica que coincide con modules/artefactos.
data "aws_caller_identity" "para_artefactos" {}

locals {
  artefactos_bucket = lower("nexum-${var.entorno}-artefactos-${data.aws_caller_identity.para_artefactos.account_id}")

  # H09-2: pin reproducible del CloudWatch agent. El lock es la unica fuente de
  # version y SHA; la ruta del RPM llega por tfvars de custodia (fuera de Git).
  agente_cloudwatch_lock  = jsondecode(file("${path.module}/../../agents/cloudwatch-agent.lock.json"))
  agente_cloudwatch_clave = "agents/cloudwatch/${local.agente_cloudwatch_lock.version}/amazon-cloudwatch-agent.rpm"
  agente_cloudwatch_uri   = "s3://${local.artefactos_bucket}/${local.agente_cloudwatch_clave}"
  agente_cloudwatch_arn   = "arn:aws:s3:::${local.artefactos_bucket}/${local.agente_cloudwatch_clave}"
}

module "identidades" {
  source = "../../modules/identidades_publicacion"

  proyecto                 = "nexum"
  entorno                  = var.entorno
  etiquetas                = var.etiquetas
  cuenta_id                = local.cuenta_id
  principal_operador_arn   = var.principal_operador_arn
  bucket_artefactos_nombre = local.bucket_artefactos_nombre
  bucket_secretos_nombre   = local.bucket_secretos_nombre
  prefijo_artefactos       = "releases/"
  prefijo_secretos         = "nexum/secrets/"
  rol_runtime_arn          = module.iam.runtime_role_arn
}

module "artefactos" {
  source = "../../modules/artefactos"

  proyecto        = "nexum"
  entorno         = var.entorno
  etiquetas       = var.etiquetas
  prefijo         = "releases/"
  rol_runtime_arn = module.iam.runtime_role_arn

  # RFC-011: los ARN se derivan de la cuenta y del nombre determinista del rol.
  # Se pasan como cadena conocida (no como valor "unknown") porque las
  # preconditions de I-060 validan el formato en tiempo de plan; la raíz
  # comprueba después con `check` que coinciden con `aws_iam_role.*.arn`.
  publicador_arn = local.arn_artefactos_publicador

  # La política del bucket deniega `s3:ListBucket` a todos salvo esta identidad
  # (para que `HeadBucket` del refresh no quede denegado y Terraform no crea que
  # el bucket ha desaparecido). La identidad que ejecuta Terraform en esta cuenta
  # es el operador, no un rol OIDC: por eso la exención es el operador real.
  # El rol `secretos-gestor-iac` sigue existiendo para asumirlo en publicaciones.
  gestor_iac_arn = var.principal_operador_arn

  # H09-2: objeto exacto del RPM del agente. Vacio si el agente esta deshabilitado.
  agente_cloudwatch_ruta_local    = var.agente_cloudwatch_ruta_local
  agente_cloudwatch_clave         = local.agente_cloudwatch_clave
  agente_cloudwatch_sha256_base64 = local.agente_cloudwatch_lock.sha256_base64
}

module "secretos" {
  source = "../../modules/secretos"

  proyecto               = "nexum"
  entorno                = var.entorno
  etiquetas              = var.etiquetas
  rol_runtime_arn        = module.iam.runtime_role_arn
  prefijo                = "nexum/secrets/"
  retencion_version_dias = 30
  publicador_arn         = local.arn_secretos_publicador

  # Dos identidades con propósitos distintos:
  #  - `gestor_iac_arn` (ListBucket/HeadBucket) sigue siendo el operador que ejecuta
  #    Terraform, o el refresh deniega `HeadBucket` y el plan intenta recrear el bucket.
  #  - `gestor_objetos_arn` es el rol dedicado `secretos-gestor-iac`, el único que debe
  #    leer y actualizar el bundle. Antes se pasaba el operador en su lugar y el rol
  #    dedicado quedaba denegado por la política de recurso (403 real).
  gestor_iac_arn     = var.principal_operador_arn
  gestor_objetos_arn = module.identidades.secretos_gestor_iac_arn
}

locals {
  # I-110 crea el log group con un nombre determinista. El ARN se construye aquí sin
  # referenciar el módulo de observabilidad para evitar el ciclo
  # IAM -> observabilidad -> balanceo -> computo -> IAM.
  log_group_backend_name = "/nexum/${var.entorno}/backend"
  iam_log_group_arns = length(var.iam_cloudwatch_log_group_arns) > 0 ? var.iam_cloudwatch_log_group_arns : (
    var.desplegar_aplicacion ? [
      "arn:aws:logs:${var.region}:${data.aws_caller_identity.actual.account_id}:log-group:${local.log_group_backend_name}"
    ] : []
  )
}

module "iam" {
  source = "../../modules/iam"

  proyecto = "nexum"
  entorno  = var.entorno

  dynamodb_table_arn = module.dynamodb.table_arn
  dynamodb_index_arns = [
    for index_name in keys(module.dynamodb.indices) :
    "${module.dynamodb.table_arn}/index/${index_name}"
  ]
  dynamodb_gsi2_enabled = var.dynamodb_habilitar_gsi2

  # Los objetos exactos esperan I-080; los log groups/sink los define I-110.
  # Listas vacías significan que NO se concede acceso S3/CloudWatch.
  # Objetos exactos (binario y unidad systemd) sólo se conocen tras publicar el
  # release (I-020/I-080). Un ARN con comodín NO es aceptable aquí: la validación
  # del módulo exige objeto exacto y sin '*'. En la fase base (sin cómputo) la
  # lista queda vacía y el rol runtime no obtiene acceso a artefactos todavía.
  artifact_object_arns      = var.iam_artifact_object_arns
  agent_object_arns         = var.habilitar_cloudwatch_agent ? [local.agente_cloudwatch_arn] : []
  secretos_object_arns      = [module.secretos.secrets_prefix_arn]
  cloudwatch_log_group_arns = local.iam_log_group_arns

  # Provider OIDC existente, environment y SCP no se verifican ni mutan en I-060.
  github_oidc_provider_arn    = var.iam_github_oidc_provider_arn
  enable_ci_validation_role   = var.iam_enable_ci_validation_role
  ci_environment_protected    = var.iam_ci_environment_protected
  enable_plan_oidc_role       = var.iam_enable_plan_oidc_role
  enable_apply_oidc_role      = var.iam_enable_apply_oidc_role
  enable_oidc_prueba_ro_role  = var.iam_enable_oidc_prueba_ro_role
  oidc_prueba_provider_arn    = var.iam_oidc_prueba_provider_arn
  apply_environment_protected = var.iam_apply_environment_protected
}

output "iam" {
  description = "Instance profile runtime, permisos mínimos, y límites SCP/OIDC/secretos"
  value = {
    runtime_role_name        = module.iam.runtime_role_name
    runtime_instance_profile = module.iam.runtime_instance_profile_name
    runtime_permissions      = module.iam.runtime_permissions
    oidc                     = module.iam.oidc
    scp_state                = module.iam.scp_state
    secret_state             = module.iam.secret_state
    state_and_workflows      = module.iam.state_and_workflows
    estado_despliegue        = module.iam.estado_despliegue
  }
}

output "dynamodb" {
  description = "Tabla única, claves, índices, TTL, cifrado y PITR"
  value = {
    table_name         = module.dynamodb.table_name
    table_arn          = module.dynamodb.table_arn
    hash_key           = module.dynamodb.hash_key
    range_key          = module.dynamodb.range_key
    billing_mode       = module.dynamodb.billing_mode
    indices            = module.dynamodb.indices
    ttl                = module.dynamodb.ttl
    cifrado_en_reposo  = module.dynamodb.cifrado_en_reposo
    pitr               = module.dynamodb.pitr
    streams            = module.dynamodb.streams
    proteccion_borrado = module.dynamodb.proteccion_borrado
    estado_despliegue  = module.dynamodb.estado_despliegue
  }
}

# --- I-050: Redis OSS compartido -------------------------------------------

module "redis" {
  source = "../../modules/redis"

  proyecto = "nexum"
  entorno  = var.entorno
  region   = var.region

  subnet_ids    = module.red.subredes_privadas
  sg_redis_id   = module.red.security_groups["redis"]
  sg_backend_id = module.red.security_groups["backend"]

  password_aplicacion  = var.redis_password_aplicacion
  passwords_aplicacion = var.redis_passwords_aplicacion

  # H09: ruta opt-in de HA. Los defaults reproducen I-050 (1 nodo), de modo que
  # el plan por defecto no cambia; ver `sdd/_control/H08/REDIS_HA_H09.md`.
  habilitar_ha             = var.redis_habilitar_ha
  autorizacion_ha          = var.redis_autorizacion_ha
  num_nodos                = var.redis_num_nodos
  habilitar_failover       = var.redis_habilitar_failover
  aplicar_inmediatamente   = var.redis_aplicar_inmediatamente
  horas_proyeccion_ha      = var.redis_horas_proyeccion_ha
  creditos_disponibles_usd = var.redis_creditos_disponibles_usd
  reserva_creditos_usd     = var.redis_reserva_creditos_usd
  precio_nodo_hora_usd     = var.redis_precio_nodo_hora_usd
  gb_interaz_proyectados   = var.redis_gb_interaz_proyectados
  precio_interaz_gb_usd    = var.redis_precio_interaz_gb_usd
}

output "redis" {
  description = "Endpoint compartido, topología, seguridad y política de caché"
  value = {
    replication_group_id = module.redis.replication_group_id
    endpoint             = module.redis.endpoint_primario
    puerto               = module.redis.puerto
    motor                = module.redis.motor
    topologia            = module.redis.topologia
    ha                   = module.redis.ha
    seguridad            = module.redis.seguridad
    cache                = module.redis.cache
    red                  = module.redis.red
    estado_despliegue    = module.redis.estado_despliegue
  }
}


# --- I-110: observabilidad, metricas, alarmas y FinOps -----------------------

module "observabilidad" {
  count = var.desplegar_aplicacion ? 1 : 0

  source = "../../modules/observabilidad"

  proyecto = "nexum"
  entorno  = var.entorno
  region   = var.region

  alb_arn          = module.balanceo[0].alb_arn
  target_group_arn = module.balanceo[0].target_group_arn

  retencion_dias      = 7
  umbral_5xx          = 5
  umbral_auth_401     = 20
  presupuesto_usd     = 1
  habilitar_dashboard = true

  # RFC-007 APROBADA: notificacion operativa. El destinatario real NUNCA esta
  # en el repositorio: `email_alertas` se inyecta por tfvars de custodia.
  email_alertas            = var.email_alertas
  habilitar_notificaciones = var.habilitar_notificaciones_alarmas
  habilitar_kms_alertas    = var.habilitar_kms_alertas

  # H09-3: alarmas solo sobre metricas que existen en esta cuenta.
  redis_replication_group_id   = module.redis.replication_group_id
  dynamodb_table_name          = module.dynamodb.table_name
  umbral_latencia_p95_segundos = var.umbral_latencia_p95_segundos
  umbral_ses_bounces           = var.umbral_ses_bounces

  # FCM/scheduler: deshabilitado por defecto. Activar solo tras el Gate y con
  # el pipeline de logs verificado; los filtros no crean por sí solos métricas.
  habilitar_metricas_fcm = var.observabilidad_fcm_habilitar_metricas
  habilitar_alarmas_fcm  = var.observabilidad_fcm_habilitar_alarmas
  version_esperada       = var.observabilidad_version_esperada
}

output "observabilidad" {
  description = "Logs, metric filters, alarmas, presupuesto y dashboard (sin AWS aplicado)"
  value = var.desplegar_aplicacion ? {
    log_group         = module.observabilidad[0].log_group_backend
    retencion_dias    = module.observabilidad[0].retencion_dias
    namespace         = module.observabilidad[0].namespace_metricas
    notificacion      = module.observabilidad[0].notificacion
    alarmas           = module.observabilidad[0].alarmas
    presupuesto       = module.observabilidad[0].presupuesto
    dashboard         = module.observabilidad[0].dashboard
    fcm               = module.observabilidad[0].observabilidad_fcm
    estado_despliegue = module.observabilidad[0].estado_despliegue
  } : null
}
