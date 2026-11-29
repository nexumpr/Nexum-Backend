# Modulo `artefactos` (I-020/I-060/I-090, Gate ARTIFACT_DELIVERY 2026-11-09).
#
# Bucket privado para binarios de release y su SBOM. El binario lo publica el rol de
# CI autorizado (no el runtime, que solo descarga); las instancias lo leen por el
# gateway endpoint de S3 con el rol runtime ya existente.
#
# No contiene secretos: el bundle de configuracion vive en `modules/secretos`.

data "aws_caller_identity" "actual" {}

locals {
  nombre_bucket = lower("${var.proyecto}-${var.entorno}-artefactos-${data.aws_caller_identity.actual.account_id}")

  # H09-2: ruta normalizada (Windows acepta '\' en tfvars; Terraform usa '/').
  agente_ruta      = replace(var.agente_cloudwatch_ruta_local, "\\", "/")
  agente_publicado = var.agente_cloudwatch_ruta_local != ""
  agente_arn       = local.agente_publicado ? "arn:aws:s3:::${local.nombre_bucket}/${var.agente_cloudwatch_clave}" : ""
  agente_uri       = local.agente_publicado ? "s3://${local.nombre_bucket}/${var.agente_cloudwatch_clave}" : ""
}

resource "aws_s3_bucket" "artefactos" {
  bucket        = local.nombre_bucket
  force_destroy = false

  tags = merge(var.etiquetas, {
    Componente = "artefactos-release"
    Gate       = "ARTIFACT_DELIVERY"
  })
}

resource "aws_s3_bucket_public_access_block" "artefactos" {
  bucket = aws_s3_bucket.artefactos.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "artefactos" {
  bucket = aws_s3_bucket.artefactos.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_versioning" "artefactos" {
  bucket = aws_s3_bucket.artefactos.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "artefactos" {
  bucket = aws_s3_bucket.artefactos.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
    bucket_key_enabled = false
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "artefactos" {
  bucket = aws_s3_bucket.artefactos.id

  rule {
    id     = "expirar-versiones-no-actuales"
    status = "Enabled"

    filter {}

    noncurrent_version_expiration {
      noncurrent_days = var.retencion_version_dias
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }
}

data "aws_iam_policy_document" "artefactos" {
  # 1. Sin TLS no hay acceso, para cualquier principal.
  statement {
    sid    = "DenegarSinTLS"
    effect = "Deny"

    actions   = ["s3:*"]
    resources = [aws_s3_bucket.artefactos.arn, "${aws_s3_bucket.artefactos.arn}/*"]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }

  # 2. El runtime descarga, nunca publica ni borra.
  statement {
    sid    = "DenegarEscrituraAlRuntime"
    effect = "Deny"

    actions = [
      "s3:PutObject",
      "s3:PutObjectAcl",
      "s3:DeleteObject",
      "s3:DeleteObjectVersion",
    ]
    resources = ["${aws_s3_bucket.artefactos.arn}/*"]

    principals {
      type        = "AWS"
      identifiers = [var.rol_runtime_arn]
    }
  }

  # 2b. El publicador NO lee los artefactos por el hecho de ser publicador.
  statement {
    sid    = "DenegarLecturaAlPublicador"
    effect = "Deny"

    actions   = ["s3:GetObject", "s3:GetObjectVersion"]
    resources = ["${aws_s3_bucket.artefactos.arn}/*"]

    principals {
      type        = "AWS"
      identifiers = [var.publicador_arn]
    }
  }

  # 2c. El publicador NO borra, aunque su IAM sea amplio.
  statement {
    sid    = "DenegarBorradoAlPublicador"
    effect = "Deny"

    actions = [
      "s3:DeleteObject",
      "s3:DeleteObjectVersion",
    ]
    resources = ["${aws_s3_bucket.artefactos.arn}/*"]

    principals {
      type        = "AWS"
      identifiers = [var.publicador_arn]
    }
  }

  # 2d. Publicar sin SSE-S3 queda denegado aunque una policy de identidad lo permita.
  statement {
    sid    = "DenegarPublicacionSinSSE"
    effect = "Deny"

    actions   = ["s3:PutObject"]
    resources = ["${aws_s3_bucket.artefactos.arn}/*"]

    principals {
      type        = "AWS"
      identifiers = [var.publicador_arn]
    }

    condition {
      test     = "StringNotEquals"
      variable = "s3:x-amz-server-side-encryption"
      values   = ["AES256"]
    }
  }

  # 3. El publicador de CI solo escribe, y solo en el prefijo de releases.
  statement {
    sid    = "PermitirPublicacionAlPublicador"
    effect = "Allow"

    actions   = ["s3:PutObject"]
    resources = ["${aws_s3_bucket.artefactos.arn}/${var.prefijo}*"]

    principals {
      type        = "AWS"
      identifiers = [var.publicador_arn]
    }

    condition {
      test     = "StringEquals"
      variable = "s3:x-amz-server-side-encryption"
      values   = ["AES256"]
    }
  }

  # 3b. El publicador NO escribe fuera del prefijo de releases, aunque su IAM sea
  #     amplio. Se expresa con not_resources porque no existe condicion IAM sobre la
  #     clave del objeto para PutObject (s3:prefix solo aplica a ListBucket).
  statement {
    sid    = "DenegarEscrituraFueraDelPrefijo"
    effect = "Deny"

    actions = [
      "s3:PutObject",
      "s3:PutObjectAcl",
    ]
    not_resources = ["${aws_s3_bucket.artefactos.arn}/${var.prefijo}*"]

    principals {
      type        = "AWS"
      identifiers = [var.publicador_arn]
    }
  }

  # 4. Nadie mas toca los objetos del bucket, aunque su IAM sea amplio.
  #    H09-2: el prefijo `agents/` queda fuera de este Deny para que Terraform
  #    (rol gestor IaC) pueda publicar el RPM del CloudWatch agent. Ese prefijo
  #    tiene su propio Deny mas abajo, con la lista de identidades autorizadas.
  statement {
    sid    = "DenegarAPrincipalsNoAutorizados"
    effect = "Deny"

    actions = [
      "s3:GetObject",
      "s3:GetObjectVersion",
      "s3:PutObject",
      "s3:PutObjectAcl",
      "s3:DeleteObject",
      "s3:DeleteObjectVersion",
    ]
    not_resources = ["${aws_s3_bucket.artefactos.arn}/agents/*"]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "StringNotEquals"
      variable = "aws:PrincipalArn"
      values   = [var.rol_runtime_arn, var.publicador_arn]
    }
  }

  # 4b. En `agents/*` solo el runtime (lectura), el publicador y el gestor IaC
  #     (publicacion del RPM) pueden operar. El publicador sigue sin poder leer
  #     (DenegarLecturaAlPublicador) y sin poder escribir fuera de `releases/`.
  statement {
    sid    = "DenegarAPrincipalsNoAutorizadosEnAgentes"
    effect = "Deny"

    actions = [
      "s3:GetObject",
      "s3:GetObjectVersion",
      "s3:PutObject",
      "s3:PutObjectAcl",
      "s3:DeleteObject",
      "s3:DeleteObjectVersion",
    ]
    resources = ["${aws_s3_bucket.artefactos.arn}/agents/*"]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "StringNotEquals"
      variable = "aws:PrincipalArn"
      values   = [var.rol_runtime_arn, var.publicador_arn, var.gestor_iac_arn]
    }
  }

  # 5. ListBucket solo para el rol gestor de IaC (HeadBucket en el refresh).
  statement {
    sid    = "DenegarListBucket"
    effect = "Deny"

    actions   = ["s3:ListBucket"]
    resources = ["${aws_s3_bucket.artefactos.arn}"]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "ArnNotEquals"
      variable = "aws:PrincipalArn"
      values   = [var.gestor_iac_arn]
    }
  }

  # 6. Versiones y multipart quedan denegados para todos.
  statement {
    sid    = "DenegarListadoDeVersionesYMultipart"
    effect = "Deny"

    actions = [
      "s3:ListBucketVersions",
      "s3:ListBucketMultipartUploads",
    ]
    resources = ["${aws_s3_bucket.artefactos.arn}"]

    principals {
      type        = "*"
      identifiers = ["*"]
    }
  }
}

resource "aws_s3_bucket_policy" "artefactos" {
  bucket = aws_s3_bucket.artefactos.id
  policy = data.aws_iam_policy_document.artefactos.json

  depends_on = [aws_s3_bucket_public_access_block.artefactos]
}

# H09-2: RPM oficial del CloudWatch agent, versionado y cifrado con SSE-S3.
# El binario NO se versiona en Git: `source` apunta a una ruta de custodia local
# fuera del repositorio. La integridad se fija por `source_hash` (SHA-256 base64
# del lock) y una precondition que falla el plan si el archivo no coincide.
resource "aws_s3_object" "agente_cloudwatch" {
  count = local.agente_publicado ? 1 : 0

  bucket                 = aws_s3_bucket.artefactos.id
  key                    = var.agente_cloudwatch_clave
  source                 = local.agente_ruta
  source_hash            = filebase64sha256(local.agente_ruta)
  server_side_encryption = "AES256"

  tags = merge(var.etiquetas, {
    Componente = "cloudwatch-agent"
    Pin        = "agents/cloudwatch-agent.lock.json"
  })

  depends_on = [
    aws_s3_bucket_policy.artefactos,
    aws_s3_bucket_server_side_encryption_configuration.artefactos,
  ]
}

resource "terraform_data" "artefactos_preconditions" {
  input = "${var.prefijo}|${var.rol_runtime_arn}|${var.publicador_arn}|${var.gestor_iac_arn}|${var.agente_cloudwatch_ruta_local}|${var.agente_cloudwatch_clave}|${var.agente_cloudwatch_sha256_base64}"

  lifecycle {
    precondition {
      condition     = endswith(var.prefijo, "/")
      error_message = "El prefijo de artefactos debe terminar en '/'."
    }

    precondition {
      condition     = can(regex("^arn:aws:iam::[0-9]{12}:role/.+$", var.rol_runtime_arn))
      error_message = "rol_runtime_arn debe ser un ARN de rol IAM valido."
    }

    precondition {
      condition     = can(regex("^arn:aws:iam::[0-9]{12}:role/.+$", var.publicador_arn))
      error_message = "publicador_arn debe ser un ARN de rol IAM: sin publicador no hay entrega de artefactos."
    }

    precondition {
      condition     = can(regex("^arn:aws:iam::[0-9]{12}:role/.+$", var.gestor_iac_arn))
      error_message = "gestor_iac_arn debe ser un ARN de rol IAM para permitir HeadBucket."
    }

    precondition {
      condition     = length(distinct([var.rol_runtime_arn, var.publicador_arn, var.gestor_iac_arn])) == 3
      error_message = "Runtime, publicador y gestor IaC deben ser tres identidades distintas."
    }

    precondition {
      condition     = var.retencion_version_dias >= 1 && var.retencion_version_dias <= 3650
      error_message = "La retencion de versiones no actuales debe estar entre 1 y 3650 dias."
    }

    precondition {
      condition     = var.agente_cloudwatch_ruta_local == "" ? true : can(filebase64sha256(local.agente_ruta))
      error_message = "La ruta local del RPM del agente no existe o no es legible; no se publica un objeto sin hash verificable."
    }

    precondition {
      condition = var.agente_cloudwatch_ruta_local == "" ? true : (
        can(regex("^agents/cloudwatch/[0-9A-Za-z._-]+/amazon-cloudwatch-agent\\.rpm$", var.agente_cloudwatch_clave)) &&
        can(filebase64sha256(local.agente_ruta)) &&
        filebase64sha256(local.agente_ruta) == var.agente_cloudwatch_sha256_base64
      )
      error_message = "El RPM del agente debe publicarse en agents/cloudwatch/<version>/amazon-cloudwatch-agent.rpm con el SHA-256 fijado en el lock."
    }
  }
}
