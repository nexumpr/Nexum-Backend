# I-030 — Balanceo real con ALB interno y publicación HTTPS por CloudFront.
#
# Diseño ratificado D2 (`sdd/_control/H08/RFC-005-ENMIENDA_I030_TLS_D2.md`):
#   cliente --HTTPS--> CloudFront (*.cloudfront.net) --VPC Origin--> ALB interno
#   --HTTP 80 privado--> target group 8080 --> 2 instancias Go del ASG de I-020.
#
# Restricciones duras:
#  - El ALB NUNCA es internet-facing y no tiene listener 443 ni certificado ACM.
#  - No se crean certificados, dominios, Route 53, WAF ni IPv4 públicas.
#  - El security group del ALB es propiedad de I-010 (ingress 80 sólo desde la
#    prefix list administrada de CloudFront). Este módulo no lo duplica.
#  - La API no se cachea: Managed-CachingDisabled + todo el visor reenviado.
#  - Nada de esto se aplica en I-030: `terraform plan/apply` están denegados.

terraform {
  required_version = ">= 1.4.0, < 2.0.0"

  required_providers {
    aws = {
      source = "hashicorp/aws"
      # `aws_cloudfront_vpc_origin` existe desde el proveedor 5.72.0.
      version = ">= 5.72.0, < 6.0.0"
    }
  }
}

locals {
  nombre      = "${var.proyecto}-${var.entorno}"
  subredes    = [for az in sort(keys(var.subnet_ids)) : var.subnet_ids[az]]
  origin_id   = "${local.nombre}-alb-privado"
  zonas_count = length(distinct(values(var.subnet_ids)))
}

# Precondiciones evaluadas por Terraform (no por `validate`, que no las ejecuta).
resource "terraform_data" "validacion_balanceo" {
  input = {
    zonas      = local.zonas_count
    region     = var.region
    sg_alb     = var.sg_alb_id
    sg_backend = var.sg_backend_id
    health     = var.health_check_path
    waf        = var.web_acl_arn
    acm        = var.certificado_acm_arn
    alias      = var.dominios_alternativos
  }

  lifecycle {
    precondition {
      condition     = local.zonas_count == 2
      error_message = "El ALB exige exactamente 2 subredes privadas en zonas distintas (GOV-02)."
    }

    precondition {
      condition     = var.region == "us-east-2"
      error_message = "CloudFront VPC Origins e I-000/I-010 fijan us-east-2; otra región exige recotización."
    }

    precondition {
      condition     = var.sg_alb_id != var.sg_backend_id
      error_message = "El security group del ALB y el del backend deben ser distintos (mínimo privilegio)."
    }

    precondition {
      condition     = !endswith(var.health_check_path, "/ready")
      error_message = "El health check del target group no puede usar /ready: devuelve 503 por diseño hasta I-040/I-050."
    }

    # H09-2 — WAF: el ARN es opcional, pero si se informa debe ser una WebACL.
    precondition {
      condition     = var.web_acl_arn == "" || can(regex("^arn:aws[a-z-]*:wafv2:[a-z0-9-]+:[0-9]{12}:(global|regional)/webacl/.+$", var.web_acl_arn))
      error_message = "web_acl_arn debe ser el ARN de una WebACL de WAFv2 o quedar vacío."
    }

    # H09-2 — TLS: CloudFront sólo acepta certificados ACM de us-east-1 y exige
    # que cubran todos los alias. Sin certificado no se admiten alias y el mínimo
    # de TLS queda en el del certificado por defecto (TLSv1).
    precondition {
      condition     = var.certificado_acm_arn != "" || length(var.dominios_alternativos) == 0
      error_message = "Sin certificado ACM no se pueden declarar alias: una distribución con alias exige certificado propio."
    }

    precondition {
      condition     = var.certificado_acm_arn == "" || can(regex("^arn:aws[a-z-]*:acm:us-east-1:[0-9]{12}:certificate/.+$", var.certificado_acm_arn))
      error_message = "El certificado de CloudFront debe ser un ACM de us-east-1."
    }

    precondition {
      condition     = var.certificado_acm_arn == "" || length(var.dominios_alternativos) > 0
      error_message = "Un certificado ACM sin alias no aporta nada: declare los dominios que cubre."
    }

    precondition {
      condition     = contains(["TLSv1.2_2021", "TLSv1.2_2019", "TLSv1.2_2018"], var.minimum_protocol_version)
      error_message = "minimum_protocol_version debe ser TLSv1.2_2021 (recomendado), TLSv1.2_2019 o TLSv1.2_2018."
    }
  }
}

# --- Balanceador interno ----------------------------------------------------

resource "aws_lb" "principal" {
  name               = "${local.nombre}-alb"
  internal           = true
  load_balancer_type = "application"
  subnets            = local.subredes
  security_groups    = [var.sg_alb_id]

  enable_http2               = true
  drop_invalid_header_fields = true
  idle_timeout               = 60

  # Defensa en profundidad y trazabilidad del atributo (H09-2):
  #  - `desync_mitigation_mode = defensive` rechaza peticiones ambiguas que
  #    habilitan smuggling/desincronización entre ALB y backend.
  #  - `xff_header_processing_mode = append` fija el comportamiento verificado
  #    (CloudFront envía su XFF y el ALB lo conserva); no se cambia la IP que ve
  #    el backend.
  desync_mitigation_mode     = "defensive"
  xff_header_processing_mode = "append"

  # H09-2: activa por defecto (coste 0). Un `terraform destroy` deja de ser
  # suficiente por sí solo: primero hay que poner `-var alb_proteccion_borrado=false`
  # y aplicar con Gate. Ver RUNBOOK_IAC.md y WAF_TLS_H09_DECISION.md §5.
  enable_deletion_protection = var.proteccion_borrado_alb

  tags = merge(
    {
      Name = "${local.nombre}-alb-interno"
      Spec = "I-030-balanceo-https"
    },
    var.etiquetas
  )
}

resource "aws_lb_target_group" "backend" {
  name        = "${local.nombre}-tg-backend"
  port        = var.puerto_backend
  protocol    = "HTTP"
  vpc_id      = var.vpc_id
  target_type = "instance"

  # Drenado acotado: el proceso Go cierra en <= 15 s (A-030) y systemd espera 20 s.
  deregistration_delay = var.deregistration_delay

  health_check {
    enabled             = true
    healthy_threshold   = var.healthy_threshold
    unhealthy_threshold = var.unhealthy_threshold
    interval            = var.health_check_interval
    timeout             = var.health_check_timeout
    path                = var.health_check_path
    port                = "traffic-port"
    protocol            = "HTTP"
    matcher             = "200"
  }

  # Backend stateless (A-020): sin afinidad de sesión (bloque omitido = deshabilitada).

  tags = merge(
    {
      Name = "${local.nombre}-tg-backend"
      Spec = "I-030-balanceo-https"
    },
    var.etiquetas
  )
}

resource "aws_lb_listener" "http_privado" {
  load_balancer_arn = aws_lb.principal.arn
  port              = var.puerto_alb
  protocol          = "HTTP"

  # Sin redirección 80->443 aquí: el ALB sólo recibe tráfico de CloudFront y la
  # redirección de visitantes ocurre en la distribución (D2).
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.backend.arn
  }

  tags = merge(
    {
      Name = "${local.nombre}-listener-http-privado"
      Spec = "I-030-balanceo-https"
    },
    var.etiquetas
  )
}

# Asocia los dos destinos reales del ASG sin crear servidores adicionales.
resource "aws_autoscaling_attachment" "backend" {
  autoscaling_group_name = var.asg_name
  lb_target_group_arn    = aws_lb_target_group.backend.arn
}

# --- CloudFront (borde HTTPS) ---------------------------------------------

# Requisitos oficiales verificados (AWS, 2026-11-06): IGW adjunto (I-010), subred
# privada con al menos una IPv4 libre, SG del ALB con ingress desde la prefix list
# `com.amazonaws.global.cloudfront.origin-facing` y us-east-2 soportada.
resource "aws_cloudfront_vpc_origin" "alb" {
  vpc_origin_endpoint_config {
    name                   = "${local.nombre}-vpc-origin"
    arn                    = aws_lb.principal.arn
    http_port              = var.puerto_alb
    https_port             = 443
    origin_protocol_policy = "http-only" # límite aceptado en D2: sin TLS de aplicación en el tramo privado

    origin_ssl_protocols {
      items    = ["TLSv1.2"]
      quantity = 1
    }
  }

  tags = merge(
    {
      Name = "${local.nombre}-vpc-origin"
      Spec = "I-030-balanceo-https"
    },
    var.etiquetas
  )
}

# Políticas administradas por AWS: sin caché para respuestas financieras y
# reenvío de todas las cabeceras del visor (incluida Authorization) salvo Host.
data "aws_cloudfront_cache_policy" "sin_cache" {
  name = "Managed-CachingDisabled"
}

data "aws_cloudfront_origin_request_policy" "api" {
  name = "Managed-AllViewer"
}

# H09-2: política administrada de AWS con HSTS y cabeceras de seguridad. Es
# gratuita (las response headers policies no se facturan) y no depende de dominio
# propio: aplica al dominio `*.cloudfront.net` que ya consume Android.
data "aws_cloudfront_response_headers_policy" "seguridad" {
  count = var.habilitar_hsts ? 1 : 0
  name  = "Managed-SecurityHeadersPolicy"
}

resource "aws_cloudfront_distribution" "api" {
  enabled         = true
  is_ipv6_enabled = var.ipv6_habilitado
  comment         = "Nexum-Backend API - I-030 (D2: CloudFront HTTPS + ALB interno)"
  price_class     = var.cloudfront_price_class
  http_version    = "http2"

  # H09-2: alias opcionales. Sin certificado ACM válido quedan vacíos y la
  # distribución sigue sirviéndose sólo por su dominio `*.cloudfront.net`, que es
  # la URL que consume Android. Añadir alias exige el certificado (§viewer_certificate).
  aliases = var.dominios_alternativos

  # H09-2: WAF declarado en `modules/waf` y asociado aquí por ARN. El módulo del
  # WAF no referencia la distribución, de modo que no hay ciclo Terraform.
  web_acl_id = var.web_acl_arn

  origin {
    # `DomainName` es el nombre DNS del recurso de origen (documentación CloudFront:
    # «Origin domain is the DNS domain name of the resource», ejemplo ELB
    # `*.us-west-2.elb.amazonaws.com`). El ARN del VPC origin NO es un nombre DNS y
    # el recurso `VpcOrigin` ni siquiera expone campo `DomainName`: se usa el DNS del
    # ALB interno y el vínculo con el VPC origin va en `vpc_origin_config`.
    domain_name = aws_lb.principal.dns_name
    origin_id   = local.origin_id

    connection_attempts = 3
    connection_timeout  = 10

    vpc_origin_config {
      vpc_origin_id = aws_cloudfront_vpc_origin.alb.id
    }
  }

  default_cache_behavior {
    target_origin_id = local.origin_id

    # Ningún visitante recibe HTTP: CloudFront redirige a HTTPS.
    viewer_protocol_policy = "redirect-to-https"

    # API REST completa: no se restringe ningún método ni cuerpo.
    allowed_methods = ["DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "POST", "PUT"]
    cached_methods  = ["GET", "HEAD"]

    # Sin caché (TTL 0 gestionado por AWS) y con Authorization/idempotencia reenviados.
    cache_policy_id          = data.aws_cloudfront_cache_policy.sin_cache.id
    origin_request_policy_id = data.aws_cloudfront_origin_request_policy.api.id

    # Compresión desactivada: la respuesta financiera no se reescribe en el borde.
    compress = false

    # H09-2: HSTS y cabeceras de seguridad en el borde, gratis. La política
    # administrada de AWS fija `Strict-Transport-Security`, `X-Content-Type-Options`,
    # `X-Frame-Options` y `Referrer-Policy` aunque el origen no las envíe.
    response_headers_policy_id = var.habilitar_hsts ? data.aws_cloudfront_response_headers_policy.seguridad[0].id : null
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  # H09-2: la rama ACM queda CONDICIONADA por variable y deshabilitada por
  # defecto. Habilitarla exige un certificado real en us-east-1 que cubra TODOS
  # los alias y un Gate humano; ver WAF_TLS_H09_DECISION.md §4.
  #
  # Certificado por defecto de CloudFront: sin ACM, sin dominio propio (D2).
  # LIMITACIÓN OFICIAL: con el certificado por defecto AWS fija la security
  # policy en TLSv1 y no permite elegir TLSv1.2_2021 sin un certificado propio.
  dynamic "viewer_certificate" {
    for_each = var.certificado_acm_arn == "" ? [1] : []
    content {
      cloudfront_default_certificate = true
    }
  }

  dynamic "viewer_certificate" {
    for_each = var.certificado_acm_arn == "" ? [] : [1]
    content {
      acm_certificate_arn      = var.certificado_acm_arn
      ssl_support_method       = "sni-only"
      minimum_protocol_version = var.minimum_protocol_version
    }
  }

  tags = merge(
    {
      Name = "${local.nombre}-cloudfront-api"
      Spec = "I-030-balanceo-https"
    },
    var.etiquetas
  )
}
