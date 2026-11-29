mock_provider "aws" {}

# El proveedor mock no calcula `aws_iam_policy_document`; se sustituye por un JSON
# valido para que la validacion del recurso (policy) no falle por el mock.
override_data {
  target = data.aws_iam_policy_document.kms_alertas[0]
  values = {
    json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
  }
}

override_data {
  target = data.aws_iam_policy_document.sns_alertas[0]
  values = {
    json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
  }
}

variables {
  entorno                    = "test"
  alb_arn                    = "arn:aws:elasticloadbalancing:us-east-2:123456789012:loadbalancer/app/nexum-alb/abc123"
  target_group_arn           = "arn:aws:elasticloadbalancing:us-east-2:123456789012:targetgroup/nexum-tg/def456"
  email_alertas              = "alertas@example.invalid"
  habilitar_notificaciones   = true
  habilitar_kms_alertas      = true
  redis_replication_group_id = "nexum-test-redis"
  dynamodb_table_name        = "NEXUM_CORE_TEST"
}

run "dimensiones_alb_y_tg" {
  command = plan

  assert {
    condition     = local.alb_suffix == "app/nexum-alb/abc123"
    error_message = "LoadBalancer debe ser app/<nombre>/<id>, sin prefijo loadbalancer/: ${local.alb_suffix}"
  }

  assert {
    condition     = local.tg_suffix == "targetgroup/nexum-tg/def456"
    error_message = "TargetGroup debe ser targetgroup/<nombre>/<id>: ${local.tg_suffix}"
  }
}

run "sns_cmk_y_acciones_de_alarma" {
  command = plan

  assert {
    condition     = length(aws_sns_topic.alertas) == 1
    error_message = "RFC-007: el topic SNS debe existir cuando habilitar_notificaciones=true."
  }

  assert {
    condition     = length(aws_kms_key.alertas) == 1
    error_message = "RFC-007: la CMK debe existir; no se admite SNS sin cifrar."
  }

  assert {
    condition     = length(aws_sns_topic_subscription.email) == 1
    error_message = "La suscripcion email debe declararse cuando hay destinatario."
  }

  assert {
    condition     = length(local.acciones_alarma) == 1
    error_message = "Las alarmas deben publicar en el topic cuando hay notificaciones."
  }

  assert {
    condition     = local.kms_habilitado == true
    error_message = "El topic debe cifrarse con la CMK."
  }
}

run "sin_notificaciones_no_crea_sns_ni_cmk" {
  command = plan

  variables {
    email_alertas            = ""
    habilitar_notificaciones = false
    habilitar_kms_alertas    = false
  }

  assert {
    condition     = length(aws_sns_topic.alertas) == 0
    error_message = "Sin notificaciones no se crea topic."
  }

  assert {
    condition     = length(aws_kms_key.alertas) == 0
    error_message = "Sin notificaciones no se crea CMK (coste cero)."
  }

  assert {
    condition     = length(local.acciones_alarma) == 0
    error_message = "Sin notificaciones las alarmas no tienen acciones."
  }
}

run "alarmas_solo_con_metricas_reales" {
  command = plan

  assert {
    condition     = length(aws_cloudwatch_metric_alarm.redis_conexiones) == 1 && length(aws_cloudwatch_metric_alarm.dynamodb_throttles) == 1
    error_message = "Con replication group y tabla reales, A7/A8 deben declararse."
  }

  assert {
    condition     = length(aws_cloudwatch_metric_alarm.fcm_worker_sin_latido) == 0
    error_message = "Las alarmas FCM no deben crearse sin metricas verificadas."
  }
}
