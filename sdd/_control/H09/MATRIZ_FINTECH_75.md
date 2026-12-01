# Matriz de trazabilidad fintech E001-E075 (H09)

Fuente de verdad: `sdd/03-endpoints/openapi/nexum-api-v1.json` (75 operaciones: 62 Bearer, 13 publicas). Rama `fix/h09-fintech-trazabilidad`, base `7358404`. Estado global de certificacion: **AWS NOT_RUN**; nada de esta matriz certifica despliegue.

## Alcance honesto de la evidencia

| Nivel | Que demuestra | Que NO demuestra |
|---|---|---|
| `LOCAL_PASS` unitario (U) | handlers/servicios con fakes en memoria (`tests/unit/transport`, `internal/**`) | persistencia real |
| `LOCAL_PASS` integracion HTTP local con fakes (H, I) | H = `cmd/server/matriz_endpoints_test.go`: Router real + `montar*` reales + JWT RS256 real + `LogoutStore` real contra un stub DynamoDB de bucle local (solo GetItem de sesion/perfil). I = `tests/integration` (servicios con libro mayor en memoria) | DynamoDB/Redis reales, TTL, transacciones, latencia |
| Integracion DynamoDB/Redis reales | NO EJECUTADA (`NOT_RUN`) en esta matriz | todo lo anterior |
| Certificacion AWS / despliegue HTTP real | NO EJECUTADA (`AWS NOT_RUN`) | todo lo anterior |

Los fakes jamas se atribuyen a AWS. El stub de H no emula DynamoDB: cualquier otra operacion responde 500 y el handler debe fallar cerrado (503) sin 2xx ni internos.

## Codigos de estado

`LP-H` pasa en el harness parametrizado (62 protegidas x 12 casos de credencial; cuerpo/Content-Type/campo desconocido) · `LP-U` pasa en pruebas unitarias/integracion con fakes (deteccion semantica por contenido de la prueba, no por nombre de archivo; heuristica por patrones, ver Limites) · `503H+U` el harness solo alcanza el 503 fail-closed (almacen/limitador ausente se evalua antes del cuerpo) y la validacion de cuerpo se demuestra en U · `FC+U` el harness demuestra 503 fail-closed (sin Redis) y la autenticacion se demuestra en U · `NA` no aplicable (publica, sin cuerpo, sin recurso propio, estatica) · `GAP` brecha concreta · `S` control estructural de cuota (`cmd/server/rutas_limitadores_test.go`: ruta con clase y limitador cableado) · `S+U` ademas 429/Retry-After en U.
Columna FIN: `$` centavos/limites int64/montos invalidos · `E` If-Match/ETag/CAS · `I` idempotencia/replay/409 · `C` concurrencia (ver resumen). T = P publica / B Bearer. U = n.o de pruebas Go que referencian el E-ID (unit + cmd + internal). I = `H` participa en el harness; `iN` = N pruebas en `tests/integration`. S = pruebas en `tests/security` con el E-ID.

## Matriz (75 filas)

| ID | Op | T | U | I | S | AUTH | CUERPO | BOLA | FIN | RL | Brecha |
|---|---|---|---|---|---|---|---|---|---|---|---|
| E001 | POST /auth/register | P | 8 | - | 1 | NA | LP-U | NA | NA | S+U | - |
| E002 | POST /auth/login | P | 6 | - | 0 | NA | LP-U | NA | NA | S | - |
| E003 | POST /auth/refresh | P | 18 | - | 0 | NA | LP-U | NA | NA | S+U | - |
| E004 | POST /auth/logout | B | 95 | H | 0 | LP-H | NA | LP-U | NA | S+U | - |
| E005 | POST /auth/password/forgot | P | 23 | - | 0 | NA | LP-U | NA | NA | S+U | - |
| E006 | POST /auth/password/reset | P | 17 | - | 0 | NA | LP-U | NA | NA | S+U | - |
| E007 | POST /auth/password/change | B | 26 | H | 0 | FC+U | 503H+U | LP-U | NA | S+U | - |
| E008 | GET /auth/sessions | B | 27 | H | 0 | LP-H | NA | LP-U | NA | S+U | - |
| E009 | DELETE /auth/sessions/{sessionId} | B | 25 | H | 0 | LP-H | NA | LP-U | NA | S+U | - |
| E010 | POST /auth/email-verification/request | B | 28 | H | 0 | FC+U | NA | NA | NA | S+U | - |
| E011 | POST /auth/email-verification/confirm | P | 21 | - | 0 | NA | LP-U | NA | NA | S+U | - |
| E012 | GET /users/me | B | 20 | H | 0 | LP-H | NA | LP-U | NA | S | - |
| E013 | PATCH /users/me | B | 38 | H | 0 | LP-H | LP-H | NA | NA | S | - |
| E014 | DELETE /users/me | B | 51 | H | 0 | LP-H | LP-H | LP-U | NA | S | - |
| E015 | GET /privacy/notices/current | P | 1 | - | 0 | NA | NA | NA | NA | NA | - |
| E016 | GET /users/me/consents | B | 36 | H | 0 | LP-H | NA | LP-U | NA | S | - |
| E017 | POST /users/me/consents | B | 31 | H | 0 | LP-H | LP-H | LP-U | NA | S | - |
| E018 | GET /users/me/onboarding | B | 26 | H | 0 | LP-H | NA | LP-U | NA | S | - |
| E019 | PATCH /users/me/onboarding | B | 37 | H | 0 | LP-H | LP-H | LP-U | NA | S | - |
| E020 | GET /users/me/export | B | 51 | H | 0 | LP-H | NA | LP-U | NA | S | - |
| E021 | GET /bootstrap | B | 3 | H | 0 | LP-H | NA | NA | NA | S | - |
| E022 | GET /catalogs/categories | P | 14 | - | 0 | NA | NA | NA | NA | NA | - |
| E023 | GET /catalogs/frequencies | P | 16 | - | 0 | NA | NA | NA | NA | NA | - |
| E024 | GET /income | B | 27 | H | 0 | LP-H | NA | LP-U | LP-U:$ | S+U | - |
| E025 | PUT /income | B | 31 | H | 0 | LP-H | LP-H | LP-U | LP-U:$E | S | - |
| E026 | GET /financial-summary | B | 21 | H+i4 | 0 | LP-H | NA | LP-U | LP-U:$ | S | - |
| E027 | GET /movements | B | 12 | H | 0 | LP-H | NA | LP-U | LP-U:$ | S | - |
| E028 | POST /movements | B | 25 | H | 0 | LP-H | LP-H | LP-U | LP-U:$I | S | - |
| E029 | GET /movements/{movementId} | B | 7 | H | 0 | LP-H | NA | LP-U | LP-U:$ | S | - |
| E030 | PATCH /movements/{movementId} | B | 12 | H | 0 | LP-H | LP-H | LP-U | LP-U:$E | S | - |
| E031 | DELETE /movements/{movementId} | B | 11 | H | 0 | LP-H | NA | LP-U | LP-U:$ | S | - |
| E032 | GET /recurring-payments | B | 15 | H | 0 | LP-H | NA | LP-U | LP-U:$ | S | - |
| E033 | POST /recurring-payments | B | 39 | H | 0 | LP-H | LP-H | LP-U | LP-U:$I | S | - |
| E034 | GET /recurring-payments/{recurringPaymentId} | B | 9 | H | 0 | LP-H | NA | LP-U | LP-U:$ | S | - |
| E035 | PATCH /recurring-payments/{recurringPaymentId} | B | 12 | H | 0 | LP-H | LP-H | LP-U | LP-U:$E | S | - |
| E036 | DELETE /recurring-payments/{recurringPaymentId} | B | 7 | H | 0 | LP-H | NA | LP-U | NA | S | - |
| E037 | POST /recurring-payments/{recurringPaymentId}/payments | B | 39 | H+i2 | 0 | LP-H | LP-H | LP-U | LP-U:$I | S+U | - |
| E038 | GET /goals | B | 16 | H | 0 | LP-H | NA | LP-U | LP-U:$ | S | - |
| E039 | POST /goals | B | 23 | H | 0 | LP-H | LP-H | LP-U | LP-U:$I | S | - |
| E040 | GET /goals/{goalId} | B | 10 | H | 0 | LP-H | NA | LP-U | LP-U:$ | S | - |
| E041 | PATCH /goals/{goalId} | B | 22 | H | 0 | LP-H | LP-H | LP-U | LP-U:$E | S | - |
| E042 | DELETE /goals/{goalId} | B | 4 | H+i2 | 0 | LP-H | NA | LP-U | LP-U:$ | S | - |
| E043 | POST /goal-contributions/preview | B | 13 | H+i1 | 0 | LP-H | LP-H | LP-U | LP-U:$I | S+U | - |
| E044 | POST /goal-contributions | B | 17 | H+i1 | 0 | LP-H | LP-H | LP-U | LP-U:$I | S+U | - |
| E045 | GET /goal-contributions | B | 8 | H+i1 | 0 | LP-H | NA | LP-U | LP-U:$ | S | - |
| E046 | GET /goal-contributions/{contributionId} | B | 6 | H+i1 | 0 | LP-H | NA | LP-U | LP-U:$ | S | - |
| E047 | POST /goal-contributions/{contributionId}/reverse | B | 9 | H+i1 | 0 | LP-H | LP-H | LP-U | LP-U:$I | S | - |
| E048 | GET /budgets | B | 8 | H+i3 | 0 | LP-H | NA | LP-U | LP-U:$ | S | - |
| E049 | PUT /budgets | B | 12 | H+i3 | 0 | LP-H | LP-H | LP-U | LP-U:$E | S | - |
| E050 | GET /budgets/usage | B | 7 | H+i4 | 0 | LP-H | NA | LP-U | LP-U:$ | S | - |
| E051 | GET /dashboard | B | 9 | H+i3 | 0 | LP-H | NA | LP-U | LP-U:$ | S | - |
| E052 | GET /analytics/insights | B | 15 | H | 0 | LP-H | NA | LP-U | LP-U:$ | S | - |
| E053 | GET /analytics/categories | B | 9 | H | 0 | LP-H | NA | LP-U | LP-U:$ | S+U | - |
| E054 | GET /analytics/spending-patterns | B | 8 | H | 0 | LP-H | NA | LP-U | NA | S+U | - |
| E055 | GET /analytics/recommendations | B | 14 | H | 0 | LP-H | NA | LP-U | LP-U:$ | S+U | - |
| E056 | GET /analytics/savings-streak | B | 11 | H | 0 | LP-H | NA | LP-U | NA | S+U | - |
| E057 | GET /notification-preferences | B | 12 | H | 0 | LP-H | NA | LP-U | NA | S+U | - |
| E058 | PUT /notification-preferences | B | 11 | H | 0 | LP-H | LP-H | LP-U | NA | S+U | - |
| E059 | POST /devices/push-tokens | B | 24 | H | 0 | LP-H | LP-H | LP-U | NA | S+U | - |
| E060 | DELETE /devices/push-tokens/{deviceRegistrationId} | B | 8 | H | 0 | LP-H | NA | LP-U | NA | S+U | - |
| E061 | GET /notifications | B | 23 | H | 0 | LP-H | NA | LP-U | NA | S+U | - |
| E062 | PATCH /notifications/{notificationId}/read | B | 5 | H | 0 | LP-H | NA | LP-U | NA | S+U | - |
| E063 | POST /notifications/read-all | B | 26 | H | 0 | LP-H | NA | LP-U | NA | S+U | - |
| E064 | GET /reminders | B | 6 | H | 0 | LP-H | NA | LP-U | NA | S | - |
| E065 | POST /reminders | B | 6 | H | 0 | LP-H | LP-H | NA | NA | S | - |
| E066 | PATCH /reminders/{reminderId} | B | 9 | H | 0 | LP-H | LP-H | LP-U | NA | S | - |
| E067 | DELETE /reminders/{reminderId} | B | 3 | H | 0 | LP-H | NA | LP-U | NA | S | - |
| E068 | GET /users/me/preferences | B | 37 | H | 0 | LP-H | NA | LP-U | NA | S | - |
| E069 | PATCH /users/me/preferences | B | 41 | H | 0 | LP-H | LP-H | LP-U | NA | S | - |
| E070 | GET /help/faq | P | 7 | - | 0 | NA | NA | NA | NA | NA | - |
| E071 | GET /education/tips | P | 5 | - | 0 | NA | NA | NA | NA | NA | - |
| E072 | GET /health/live | P | 1 | - | 0 | NA | NA | NA | NA | NA | - |
| E073 | GET /health/ready | P | 4 | - | 0 | NA | NA | NA | NA | NA | - |
| E074 | GET /demo/bootstrap | B | 4 | H | 0 | LP-H | NA | NA | NA | S+U | - |
| E075 | POST /voice/parse | B | 12 | H | 0 | LP-H | LP-H | NA | NA | S+U | - |

## Resumen de cobertura por categoria (de 75; denominador por aplicabilidad entre parentesis)

| Categoria | LOCAL_PASS | NA | GAP | Evidencia principal |
|---|---|---|---|---|
| Auth/sesiones: 401 sin token/invalido/alterado/expirado/alg none-HS256-RS512/kid/sin sid + sesion revocada | 60 LP-H (+2 FC+U) | 13 | 0 | `matriz_endpoints_test.go` (12 casos x operacion protegida) + `logout_v602_test.go`, `sessions_test.go` |
| Autorizacion/BOLA (404 sin filtracion) | 56 LP-U | 19 | 0 | unit/integracion con titulares A/B (`fintech_security_test.go`, `fintech_aislamiento_test.go`, `*_test.go` por dominio) |
| Integridad financiera (E024-E056) | 30 LP-U | 45 | 0 | `financial_integrity_test.go`, `fintech_security_test.go`, `contributions_amount_limits_test.go` |
| Validacion/transporte (cuerpo, Content-Type, campo desconocido) | 22 LP-H + 1 503H+U + 6 LP-U (publicas) | 46 | 0 | harness + `fuzz_binding_test.go`, `binding.go` |
| Rate limiting 429/Retry-After | 27 S+U + 41 S | 7 | 0 | `rutas_limitadores_test.go`, `tests/security/rate_limit_test.go` |
| Integracion HTTP local con fakes | 62 operaciones protegidas en H; 12 con `tests/integration` dedicada | 13 publicas fuera de H | ver Brecha | harness + `tests/integration` |

Antes (E-ID referenciado por prueba): unit 75/75, `tests/integration` 12 (E026, E037, E042-E051), `tests/security` 1 (E001) mas controles transversales (`adversarial_test.go`, `rate_limit_test.go`, cmd). Despues: +62 operaciones protegidas con integracion HTTP local H (auth/sesion) y 60 con cuerpo/fail-closed sondeado. Operaciones con alguna brecha: 0.

## Defectos y observaciones

- E001 (registro) y E002 (login): cuerpo malformado, campo desconocido y Content-Type invalido cubiertos en `register_handler_test.go`, `login_v602_test.go` y `login_content_type_test.go` (nuevo; cierra la brecha de Content-Type de E002).
- Sin defecto de runtime reproducible en autenticacion: 60 de las 62 rutas protegidas devuelven 401 a los 12 casos; E007 y E010 devuelven 503 fail-closed sin Redis (su 401 esta en U).
- Observacion de diseno (no defecto): en rutas con almacen/limitador obligatorio ausente, el 503 se evalua antes del cuerpo, por eso H no alcanza la validacion (`503H+U`).

## Limites

1. `LP-U` en BOLA/FIN usa deteccion por patrones sobre el contenido de cada prueba (dos titulares, 404, importes, If-Match, idempotencia); es evidencia de existencia, no revision manual de cada asercion.
2. Sin DynamoDB/Redis reales no se prueba CAS transaccional, TTL ni cuotas distribuidas; `rutas_limitadores_test.go` es estructural.
3. E015 (privacidad) y su evidencia son ajenos a este frente. No se modifico OpenAPI, DTO, rutas ni contratos.
