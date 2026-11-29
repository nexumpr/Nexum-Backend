# WAF — transición segura de `count` a `block` (H09-2)

**Estado:** `PROCEDIMIENTO_DOCUMENTADO — NO_EJECUTADO`. El WAF está declarado en Terraform y **no**
existe en AWS. En modo `count` **no bloquea**: sólo cuenta y publica métricas.

## 1. Por qué empezar en Count

- Una regla administrada con acción `block` desde el primer minuto puede romper clientes legítimos
  (Android, Postman, verificación de correo) por falsos positivos de OWASP CRS.
- En `count` el tráfico pasa igual, pero cada regla publica `CountedRequests`, se pueden revisar
  *sampled requests* y comparar con los errores del backend.
- El coste es idéntico en ambos modos: la WebACL y las reglas se facturan por existencia.

## 2. Fases

| Fase | Estado | Acción | Evidencia exigida |
|---|---|---|---|
| 0 | **Actual** | Código con `waf_modo = "count"`; apply pendiente | `terraform validate` + pruebas estructurales + plan custodiado |
| 1 | Bloqueada por Gate de apply | `terraform apply` del plan autorizado | SHA-256 del plan, `web_acl_id` no vacío en la distribución |
| 2 | Bloqueada por observación | 24–72 h en `count` con tráfico real | `CountedRequests` por regla, `AllowedRequests`, sampled requests, tasa de 5xx/401/429 del backend sin cambio |
| 3 | Bloqueada por Gate de transición | `waf_modo = "block"` + plan + apply | Diff del plan (`0 add`, 1 update de `aws_wafv2_web_acl`) y SHA-256 |
| 4 | Bloqueada por verificación | Smoke HTTPS E001–E015 y health | 200/201/204 esperados; ninguno 403 nuevo atribuible a WAF |

## 3. Criterios de aceptación para pasar a Block

1. `CountedRequests` de `AWSManagedRulesCommonRuleSet` < 1 % del total, y ninguna petición legítima
   conocida (login, refresh, registro, verificación) aparece en sampled requests.
2. El tráfico bloqueable por `AWSManagedRulesKnownBadInputsRuleSet` es sólo escáneres o payloads que el
   backend ya rechaza.
3. La regla de tasa no alcanza 2 000 req/5 min por IP con el uso normal ni con la suite de pruebas.
4. Existe un plan con `waf_modo = "block"` custodiado y con SHA-256 registrado en el Gate.

## 4. Rollback

| Situación | Acción | Efecto |
|---|---|---|
| Falso positivo en Block | `waf_modo = "count"` + apply autorizado | Deja de bloquear en segundos; no se recrea nada |
| Bloqueo masivo | `web_acl_arn = ""` (o `waf_habilitado=false`) + apply | Desasocia/destruye; **reabre** AWS-0011 |
| Emergencia sin plan | No se contempla: la política prohíbe `apply` sin Gate | Se escala al responsable |

- El rollback **no** requiere `instance refresh` ni cambia la URL de Android.
- El rollback a `count` conserva métricas y muestras para el análisis.
- Volver a `block` exige repetir la fase 3 con un plan nuevo.

## 5. Qué no se declara

- No se declara mitigación activa hasta que exista un apply en `block` verificado por HTTPS.
- No se declara que el WAF sustituya el rate limiting de aplicación (A-080) ni la autenticación.
- No se declara `WAF_ACTIVO_EN_AWS` por el hecho de tener el código.
