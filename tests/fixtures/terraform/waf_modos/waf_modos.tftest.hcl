# H09-90 §5 — matriz de modos del WAF. Ejecuta el módulo real con providers
# simulados. Cada `run` es un caso exigido por el Gate de cierre de controles.

mock_provider "aws" {}
mock_provider "aws" {
  alias = "global"
}

# Caso 1: variables omitidas -> herencia de var.modo (count) en las tres reglas.
run "omitidas_heredan_count" {
  command = plan

  assert {
    condition     = output.modos_efectivos == { rate_limit = "count", common = "count", bad_inputs = "count" }
    error_message = "Sin overrides las tres reglas deben heredar count."
  }
}

# Caso 2: null explicito -> misma herencia.
run "null_explicito_hereda" {
  command = plan

  variables {
    modo_rate_limit = null
    modo_common     = null
    modo_bad_inputs = null
  }

  assert {
    condition     = output.modos_efectivos == { rate_limit = "count", common = "count", bad_inputs = "count" }
    error_message = "null explicito debe heredar count."
  }
}

# Caso 3: count explicito.
run "count_explicito" {
  command = plan

  variables {
    modo_rate_limit = "count"
    modo_common     = "count"
    modo_bad_inputs = "count"
  }

  assert {
    condition     = output.modos_efectivos["rate_limit"] == "count"
    error_message = "count explicito debe permanecer count."
  }
}

# Caso 4: primera transicion propuesta — SOLO rate-limit en Block.
run "rate_limit_block_gestionadas_count" {
  command = plan

  variables {
    modo_rate_limit = "block"
    modo_common     = "count"
    modo_bad_inputs = "count"
  }

  assert {
    condition     = output.modos_efectivos == { rate_limit = "block", common = "count", bad_inputs = "count" }
    error_message = "Block debe ser independiente por regla; no se declara Block global."
  }
}

# Caso 5: modo global block (rollback/activación total, sólo por Gate).
run "block_global" {
  command = plan

  variables {
    modo = "block"
  }

  assert {
    condition     = output.modos_efectivos == { rate_limit = "block", common = "block", bad_inputs = "block" }
    error_message = "var.modo=block debe heredarse a las tres reglas."
  }
}

# Caso 6: herencia mixta — global block con override a count (rollback parcial).
run "global_block_con_override_count" {
  command = plan

  variables {
    modo        = "block"
    modo_common = "count"
  }

  assert {
    condition     = output.modos_efectivos == { rate_limit = "block", common = "count", bad_inputs = "block" }
    error_message = "El override debe prevalecer sobre el modo global."
  }
}

# Caso 7: valor invalido rechazado por la validacion de la variable real.
run "invalido_rechazado" {
  command = plan

  variables {
    modo_rate_limit = "Block"
  }

  expect_failures = [var.modo_rate_limit]
}

# Caso 8: valor invalido en una gestionada.
run "invalido_gestionada_rechazado" {
  command = plan

  variables {
    modo_bad_inputs = "monitor"
  }

  expect_failures = [var.modo_bad_inputs]
}

# Caso 9: WAF deshabilitado no evalua null ni rompe el plan.
run "deshabilitado_planifica" {
  command = plan

  variables {
    habilitar = false
  }

  assert {
    condition     = output.modos_efectivos["rate_limit"] == "count"
    error_message = "Con el WAF deshabilitado los modos siguen siendo deterministas."
  }
}

# Caso 10: interruptor booleano -> SOLO rate-limit-ip en Block.
run "interruptor_rate_limit_block" {
  command = plan

  variables {
    waf_rate_limit_bloquea = true
  }

  assert {
    condition     = output.modos_efectivos == { rate_limit = "block", common = "count", bad_inputs = "count" }
    error_message = "waf_rate_limit_bloquea=true debe bloquear solo rate-limit-ip."
  }
}

# Caso 11: rollback -> apagar el interruptor devuelve rate-limit a Count.
run "interruptor_apagado_rollback" {
  command = plan

  variables {
    waf_rate_limit_bloquea = false
    modo                   = "count"
  }

  assert {
    condition     = output.modos_efectivos == { rate_limit = "count", common = "count", bad_inputs = "count" }
    error_message = "Rollback: false debe devolver rate-limit-ip a count."
  }
}

# Caso 12: el interruptor prevalece sobre un modo_rate_limit explicito en count.
run "interruptor_prevalece_sobre_override" {
  command = plan

  variables {
    waf_rate_limit_bloquea = true
    modo_rate_limit        = "count"
  }

  assert {
    condition     = output.modos_efectivos["rate_limit"] == "block"
    error_message = "El interruptor debe prevalecer sobre modo_rate_limit."
  }
}
