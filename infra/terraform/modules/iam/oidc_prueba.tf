# Q31-E3 - rol OIDC de PRUEBA de SOLO LECTURA para .github/workflows/cd-oidc-prueba.yml.
#
# Aislamiento: un unico subject (environment `aws-oidc-prueba`, distinto de `aws-deploy`), sin
# comodines. El rol de despliegue/apply confia en otro subject, por lo que este workflow no puede
# asumirlo y el rol de prueba no puede asumir ningun otro. Politica inline con UNA accion de lectura.
#
# Desactivado por defecto (count = 0): sin la variable en true no se crea ningun recurso.
# El proveedor OIDC existente NO se crea ni se importa aqui: se referencia por ARN
# (var.oidc_prueba_provider_arn), una variable PROPIA: asi informar el proveedor para este rol no activa los roles
# OIDC heredados (plan/apply/validacion CI), que cuelgan de github_oidc_provider_arn.

locals {
  github_subject_oidc_prueba = "repo:nexumpr@${local.github_owner_id}/Nexum-Backend@${local.github_repo_id}:environment:aws-oidc-prueba"

  trust_policy_oidc_prueba_ro = {
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Principal = {
        Federated = var.oidc_prueba_provider_arn
      }
      Action = "sts:AssumeRoleWithWebIdentity"
      Condition = {
        StringEquals = {
          "${local.github_issuer}:aud" = local.github_audience
          "${local.github_issuer}:sub" = local.github_subject_oidc_prueba
        }
      }
    }]
  }
}

resource "aws_iam_role" "oidc_prueba_ro" {
  count = var.enable_oidc_prueba_ro_role ? 1 : 0

  name                 = "${local.nombre}-github-oidc-prueba-ro"
  description          = "Prueba OIDC de solo lectura (Q31-E3); no despliega ni accede a datos"
  max_session_duration = 3600
  assume_role_policy   = jsonencode(local.trust_policy_oidc_prueba_ro)

  tags = merge({
    Name = "${local.nombre}-github-oidc-prueba-ro"
    Spec = "Q31-E3-oidc-prueba"
  }, var.etiquetas)

  lifecycle {
    precondition {
      condition     = var.oidc_prueba_provider_arn != ""
      error_message = "enable_oidc_prueba_ro_role exige oidc_prueba_provider_arn (proveedor existente verificado)."
    }
  }
}

# Unica accion: DescribeAutoScalingGroups. La accion no admite restriccion por recurso
# (Resource "*" es una limitacion real del servicio); se acota por region con aws:RequestedRegion.
resource "aws_iam_role_policy" "oidc_prueba_ro" {
  count = var.enable_oidc_prueba_ro_role ? 1 : 0

  name = "${local.nombre}-oidc-prueba-ro-asg-lectura"
  role = aws_iam_role.oidc_prueba_ro[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid      = "LeerSoloAutoScalingGroups"
      Effect   = "Allow"
      Action   = ["autoscaling:DescribeAutoScalingGroups"]
      Resource = ["*"]
      Condition = {
        StringEquals = {
          "aws:RequestedRegion" = "us-east-2"
        }
      }
    }]
  })
}
