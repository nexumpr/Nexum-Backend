# Matriz de seguridad por endpoint (E001-E075) - Frente A, H09

Fecha: 2026-12-02. Rama `fix/h09-final-seguridad` (base `origin/main` a9d75c1). Archivo propio del Frente A.

## Alcance, método y límites (leer primero)

- **Estado que acredita**: IMPLEMENTADO y PROBADO localmente. No acredita fusión, despliegue ni certificación AWS (NOT_RUN).
- **Dónde viven las pruebas**: `cmd/server/seguridad_endpoints_*_test.go` (paquete `main`), no `tests/security/`. Motivo: el cableado real de las 75 operaciones (`montarE0xx`, `montarOleada1..5`, mapeo ruta-handler-middleware) está en `package main` y no es importable desde `tests/`. Reutilizan el cargador OpenAPI, el firmador RS256 y las constantes de `matriz_endpoints_test.go`; no se modificó ningún archivo existente.
- **Real**: `Router` real, cadena global idéntica a `NewHTTPServer` (Trace, Recovery, SecurityHeaders, CORS), RS256 real (`security.LoadTokenProvider`), `LogoutStore` real como autorizador de sesión, servicios de aplicación y adaptadores DynamoDB reales (el SDK habla HTTP con un stub).
- **Falso**: DynamoDB (stub `httptest` SIN estado propio: registra cada petición que emiten los adaptadores, responde "no existe" a lecturas y "condición fallida" a escrituras), Redis (limitadores sustituidos por dobles), SES/FCM. Por tanto el aislamiento A/B se acredita sobre **las claves y condiciones que emiten los adaptadores reales** (nada fuera de `USER#<A>`, nunca el titular B, toda escritura con `ConditionExpression`, ninguna escritura prospera), no contra datos reales en DynamoDB.
- **Oráculo no tautológico**: `TestSeguridadOraculoDeAislamientoDetecta` demuestra que el verificador marca 3 formas de fuga y acepta una petición legítima.
- **Contrato**: sin 403; el contrato usa 404 homogéneo (`NOT_FOUND`; E009 usa `RESOURCE_NOT_FOUND`). No se modificó OpenAPI, código productivo ni contratos.

## Resultado agregado

| Medida | Valor |
|---|---|
| Operaciones en OpenAPI (IDs únicos E001-E075, verificado) | 75 (62 Bearer + 13 públicas) |
| Subpruebas nuevas ejecutadas / PASS / FAIL | 2031 / 2031 / 0 (+13 pruebas de nivel superior PASS) |
| Subpruebas previas de la matriz transversal re-ejecutadas (cmd/server `TestMatriz*`) | 956 PASS / 0 FAIL |
| Reproducción de hallazgos (`TestHallazgosAbiertosReproduccion`) | NOT_RUN (guardada con `NEXUM_SEGURIDAD_HALLAZGOS=1`; no cuenta como evidencia) |
| N/A explícitos con motivo (no cuentan como ejecutados) | ver sección N/A |
| `-race` | NOT_RUN: el toolchain local no tiene cgo (`go: -race requires cgo`) |
| **SEGURIDAD_ENDPOINTS_ACREDITADOS** | **73/75** (faltan E005 por H-01 y E049 por H-02) |

## Hallazgos reales (no se relajó ninguna expectativa)

| ID | Endpoint | Severidad | Reproducción exacta | Corrección mínima propuesta |
|---|---|---|---|---|
| H-01 | E005 `POST /auth/password/forgot` (público) | Baja | `POST` con cuerpo JSON válido y `Content-Type: text/plain` (o sin Content-Type) se procesa (obtiene el flujo de negocio; en el arnés 500 por el stub) en vez de 400. Todos los demás endpoints con cuerpo rechazan `text/plain` con 400. Una petición cross-origin "simple" (text/plain) podría disparar correos de recuperación (acotado por cuota de correo/IP). Reproducir: `NEXUM_SEGURIDAD_HALLAZGOS=1 go test -count=1 -run TestHallazgosAbiertosReproduccion/H-01 ./cmd/server/` | En `password_forgot_handler.go` exigir `hasJSONContentType(r)` antes de leer el cuerpo (mismo helper que E002/E011), 400 `INVALID_REQUEST`. |
| H-02 | E049 `PUT /budgets` | Media (integridad) | Cuerpo `{"period":"2026-11","currency":"MXN"}` (sin `budgets`, requerido por OpenAPI) con `If-Match` válido no es rechazado: llega a la comparación de versión (412 en el arnés) y, con versión correcta, equivale a `budgets:[]` (reemplazo destructivo de todos los presupuestos del periodo). `[]` explícito sí es legítimo (`minItems:0`). Reproducir: `... -run TestHallazgosAbiertosReproduccion/H-02 ./cmd/server/` | En `budgets_put_handler.go` declarar `Budgets *[]appBudget.BudgetInput` (o `json.RawMessage`) y devolver 400/422 si es nil, antes del servicio. |

### Observaciones (no vulnerabilidades; sin cambio de expectativa)

- O-01: la mayoría de los endpoints con cuerpo acepta la ausencia de `Content-Type` (E075 responde 200); `text/plain` sí se rechaza con 400 salvo E005 (H-01). No se asertó la ausencia de Content-Type.
- O-02: `RequireIdempotencyKey` solo valida longitud 16-128 (no el charset); la clave se persiste como `sha256(...)` y `net/http` rechaza cabeceras con caracteres de control, por lo que no hay inyección de claves. E001 sí valida charset (`ValidIdempotencyKey`).
- O-03: las respuestas 404/405 del router usan el cuerpo plano `{"code","message"}` y no el sobre `{"error":{...}}`; el código es correcto y no filtra datos. Inconsistencia de forma, no de seguridad.
- O-04: E026/E048/E050/E051 leen datos del propio titular (zona horaria/presupuestos) antes de validar `period` o la firma del cursor; el rechazo es 400 exacto y sin escrituras (se asertó solo-lectura bajo `USER#A`).
- O-05: E015/E022/E023/E070/E071 sirven `Cache-Control: public, max-age=300` (contenido público estático); el resto, `no-store`.

## N/A explícitos (no cuentan como ejecutados)

- Cuota por usuario (120/min) de las 62 rutas protegidas: exige Redis real; sin Redis no hay limitador (fail-open documentado). Lo cubren `tests/security/rate_limit_test.go` y `TestMatrizLimitadoresCubreTodasLasRutas` (solo cobertura de montaje). NOT_RUN contra Redis real.
- Cuota de aplicación de los 7 GET públicos (E015, E022, E023, E070-E073): no existe a nivel de aplicación (contenido estático/sondas); depende de ALB/WAF (fuera de alcance).
- Validación posterior a la carga del recurso: E030 (3 casos), E035 (1), E066 (3). Requieren estado; cubiertas por pruebas de aplicación con almacén poblado.
- IDOR con efecto real en DynamoDB y reutilización de cursor entre titulares: requieren estado real; ver `TestFintechCursorNoTransferibleEntreTitulares` (tests/unit/transport) y `tests/integration` (Frente B). Aquí solo se acredita aislamiento de claves y escritura condicional.
- E005: XFF múltiple (degrada la cuota por IP por diseño). E020/E063: control positivo de consulta (503 fail-closed del arnés).

## Vocabulario de casos (nombres exactos de subtest)

- `AUT` = `TestSeguridadAutenticacionPorEndpoint/<ID>/{audiencia_incorrecta,emisor_incorrecto,nbf_futuro,sin_sub,sin_exp,sesion_de_otro_titular,epoca_desalineada,control_positivo_token_valido_supera_el_middleware}`
- `AUTm` = `TestMatrizAutenticacionPorOperacionProtegida/<ID>/{sin_cabecera,esquema_basic,bearer_basura,bearer_vacio,alterado,expirado,alg_none,alg_hs256,alg_rs512_label,kid_desconocido,sin_sid,sesion_revocada}`
- `IDOR` = `TestSeguridadAutorizacionIDORPorRecurso/<ID>/{idor_recurso_ajeno_404,idor_respuesta_homogenea_ajeno_vs_inexistente}`
- `IDORb` = `TestSeguridadAutorizacionIDORIdsEnCuerpo/<ID>/idor_goalId_ajeno_en_cuerpo_404`
- `JWT` = `TestSeguridadIdentidadSoloDelJWT/<ID>/{jwt_usuario-A_inyecta_usuario-B,jwt_usuario-B_inyecta_usuario-A}`
- `CUE` = `TestSeguridadEntradasCuerpoPorEndpoint/<ID>/{base_estructuralmente_valida,json_malformado,json_concatenado,cuerpo_vacio,cuerpo_arreglo,campo_desconocido_*,content_type_text_plain,cuerpo_excesivo_2MiB,falta_<campo>,tipo_*,dinero_*,enum_invalido_*,fecha_*,excede_max_*}`
- `PRE` = `TestSeguridadEntradasPrecondiciones/<ID>/{if_match_*,idempotency_key_*}`
- `RUT` = `TestSeguridadEntradasIdentificadorDeRuta/<ID>/id_{no_uuid,inyeccion_sql,caracter_nulo,largo_300,unicode,espacios,separador_codificado}`
- `QRY` = `TestSeguridadEntradasConsulta/<ID>/{consulta_valida_acepta,bajo_minimo_*,sobre_maximo_*,negativo_*,no_numerico_*,decimal_*,desbordado_*,booleano_invalido_*,enum_invalido_*,patron_*,cursor_*,fecha_*,id_no_uuid_*,valor_fuera_de_catalogo_*}`
- `PUB` = `TestSeguridadPublicosEscritura/<ID>/{authorization_basura_no_altera_el_resultado,xff_con_varias_cabeceras_rechazado,cuota_excedida_429_con_retry_after,cuota_caida_falla_cerrada_503,respuesta_homogenea_entradas_inexistentes}`
- `PUBL` = `TestSeguridadPublicosLectura/<ID>/{sin_credenciales,authorization_basura_y_parametros_ignorados,cuerpo_en_get_ignorado} (+ E073/readiness_no_filtra_detalle_de_la_dependencia, E072/liveness_cuerpo_minimo)`
- `TRV` = `TestSeguridadTransversalPorEndpoint/<ID>/{cabeceras_de_seguridad,metodo_no_admitido_405,cors_origen_no_permitido_sin_cabeceras_acao,cors_preflight_origen_permitido_sin_comodin}`
- `INV` = `TestSeguridadInventario75/<ID>`
- `MEN` = `TestMatrizEntradaInvalidaYFalloCerradoPorOperacion/<ID>/{sin_cuerpo,json_malformado,content_type_invalido,campo_desconocido}`
- `LIM` = `TestMatrizLimitadoresCubreTodasLasRutas/<ID>`

## Matriz por endpoint

Columna "Controles nuevos": familia y número de subpruebas PASS (`AUT`/`AUTm` autenticación, `IDOR`/`IDORb` aislamiento A/B, `JWT` identidad solo del token, `CUE`/`PRE`/`RUT`/`QRY` entradas, `PUB`/`PUBL` públicos, `TRV` transversal, `INV` inventario, `MEN`/`LIM` matriz previa). Nombres exactos en el vocabulario anterior; sustituir `<ID>`.

| ID | Método y ruta | Acceso | Recursos del titular | Entradas | Pruebas previas (por archivo) | Controles ejecutados (PASS) | Faltante / N/A | Estado |
|---|---|---|---|---|---|---|---|---|
| E001 | POST `/auth/register` | público | crea USER#<id> (perfil, ingreso, consentimiento, onboarding, idempotencia) | cuerpo; Idempotency-Key | tests/security/register_adversarial_test.go; tests/unit/transport/register_* | LIM 1, CUE 29, PRE 3, INV 1, PUB 4, TRV 4 | N/A: homogeneidad de respuesta con cuenta existente (requiere estado; cubierta por TestRegisterConflictDoesNotRevealProfileData). | ACREDITADO |
| E002 | POST `/auth/login` | público | sesión nueva del titular | cuerpo | tests/unit/transport/login_v602_test.go | LIM 1, CUE 27, INV 1, PUB 5, TRV 4 | - | ACREDITADO |
| E003 | POST `/auth/refresh` | público | cadena de refresh del titular | cuerpo | tests/unit/transport/refresh_handler_test.go | LIM 1, CUE 16, INV 1, PUB 5, TRV 4 | - | ACREDITADO |
| E004 | POST `/auth/logout` | Bearer | sesión propia | ninguna | tests/unit/transport/logout_v602_test.go; tests/security/adversarial_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E005 | POST `/auth/password/forgot` | público | cuenta por correo (outbox de recuperación) | cuerpo | tests/unit/transport/password_forgot_error_test.go; fintech_security_test.go (TestFintechE005*) | LIM 1, CUE 14, INV 1, PUB 3, TRV 4 | H-01 abierto: acepta Content-Type text/plain (caso excluido de la suite verde; reproducción NOT_RUN/gated). N/A: XFF múltiple (degrada la cuota por IP por diseño); enumeración de cuentas con datos reales (cubierta por TestFintechE005SinEnumeracionDeCuentas). | HALLAZGO ABIERTO |
| E006 | POST `/auth/password/reset` | público | token de un solo uso + perfil | cuerpo | tests/unit/transport/password_reset_confirm_test.go | LIM 1, CUE 17, INV 1, PUB 5, TRV 4 | - | ACREDITADO |
| E007 | POST `/auth/password/change` | Bearer | perfil/hash del titular | cuerpo | tests/unit/transport/password_change_test.go | AUTm 12, MEN 4, LIM 1, AUT 14, CUE 16, JWT 2, INV 1, TRV 4 | Fail-closed 503 en la matriz transversal (sin Redis); aquí 401 real con cuota doble. | ACREDITADO |
| E008 | GET `/auth/sessions` | Bearer | sesiones del titular | query: limit,cursor | tests/unit/transport/sessions_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, QRY 11, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E009 | DELETE `/auth/sessions/{sessionId}` | Bearer | sesión indicada (debe ser del titular) | id en ruta | tests/unit/transport/session_revoke_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, IDOR 2, RUT 7, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E010 | POST `/auth/email-verification/request` | Bearer | correo propio (token ONE_USE) | ninguna | tests/unit/transport/email_verification_request_test.go | AUTm 12, MEN 1, LIM 1, AUT 14, JWT 2, INV 1, TRV 4 | Fail-closed 503 en la matriz transversal (sin Redis); aquí 401 real con cuota doble. | ACREDITADO |
| E011 | POST `/auth/email-verification/confirm` | público | token de un solo uso + perfil | cuerpo | tests/unit/transport/email_verification_confirm_test.go | LIM 1, CUE 13, INV 1, PUB 5, TRV 4 | - | ACREDITADO |
| E012 | GET `/users/me` | Bearer | perfil | ninguna | tests/unit/transport/profile_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E013 | PATCH `/users/me` | Bearer | perfil | cuerpo; If-Match | tests/unit/transport/profile_patch_test.go | AUTm 12, MEN 4, LIM 1, AUT 8, CUE 13, PRE 5, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E014 | DELETE `/users/me` | Bearer | cuenta completa (purga) | cuerpo | tests/unit/transport/e014_delete_handler_test.go; tests/unit/application/e014_deletion_test.go | AUTm 12, MEN 4, LIM 1, AUT 8, CUE 16, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E015 | GET `/privacy/notices/current` | público | ninguno (aviso público) | ninguna | internal/transport/http/privacy_notice_handler_test.go | LIM 1, INV 1, PUBL 3, TRV 4 | - | ACREDITADO |
| E016 | GET `/users/me/consents` | Bearer | consentimientos | query: limit,cursor | tests/unit/transport/consents_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, QRY 11, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E017 | POST `/users/me/consents` | Bearer | consentimientos | cuerpo | tests/unit/transport/consents_write_test.go | AUTm 12, MEN 4, LIM 1, AUT 8, CUE 18, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E018 | GET `/users/me/onboarding` | Bearer | onboarding | ninguna | tests/unit/transport/onboarding_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E019 | PATCH `/users/me/onboarding` | Bearer | onboarding | cuerpo | tests/unit/transport/onboarding_patch_test.go | AUTm 12, MEN 4, LIM 1, AUT 8, CUE 15, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E020 | GET `/users/me/export` | Bearer | exportación de todos los datos del titular | query: limit,cursor | tests/unit/transport/export_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, QRY 10, JWT 2, INV 1, TRV 4 | N/A: control positivo de consulta (503 fail-closed por dependencias del export en el arnés). | ACREDITADO |
| E021 | GET `/bootstrap` | Bearer | perfil+ingreso+preferencias | ninguna | internal/transport/http/bootstrap_handler_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E022 | GET `/catalogs/categories` | público | ninguno (catálogo) | ninguna | tests/unit/transport/catalogs_test.go | LIM 1, INV 1, PUBL 3, TRV 4 | - | ACREDITADO |
| E023 | GET `/catalogs/frequencies` | público | ninguno (catálogo) | ninguna | tests/unit/transport/frequencies_test.go | LIM 1, INV 1, PUBL 3, TRV 4 | - | ACREDITADO |
| E024 | GET `/income` | Bearer | ingreso | ninguna | tests/unit/transport/income_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E025 | PUT `/income` | Bearer | ingreso | cuerpo; If-Match | tests/unit/transport/income_test.go | AUTm 12, MEN 4, LIM 1, AUT 8, CUE 22, PRE 5, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E026 | GET `/financial-summary` | Bearer | movimientos (agregado) | query: period | tests/unit/transport/fintech_security_test.go (TestFintechBOLA...) | AUTm 12, MEN 1, LIM 1, AUT 8, QRY 5, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E027 | GET `/movements` | Bearer | movimientos | query: limit,cursor,type,from,to | tests/unit/transport/movements_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, QRY 16, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E028 | POST `/movements` | Bearer | movimientos | cuerpo; Idempotency-Key | tests/unit/transport/movements_test.go; tests/unit/application/movements_idempotency_* | AUTm 12, MEN 4, LIM 1, AUT 8, CUE 32, PRE 3, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E029 | GET `/movements/{movementId}` | Bearer | movimiento {id} | id en ruta | tests/unit/transport/movement_item_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, IDOR 2, RUT 7, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E030 | PATCH `/movements/{movementId}` | Bearer | movimiento {id} | cuerpo; id en ruta; If-Match | tests/unit/transport/movement_item_test.go | AUTm 12, MEN 4, LIM 1, AUT 8, IDOR 2, CUE 14, RUT 7, PRE 5, JWT 2, INV 1, TRV 4 | N/A (3): validación de description>120 y de occurredAt ocurre tras cargar el movimiento; sin estado no se puede acreditar aquí. | ACREDITADO |
| E031 | DELETE `/movements/{movementId}` | Bearer | movimiento {id} | id en ruta | tests/unit/transport/movement_item_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, IDOR 2, RUT 7, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E032 | GET `/recurring-payments` | Bearer | recurrentes | query: limit,cursor,active,type | tests/unit/transport/recurring_list_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, QRY 13, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E033 | POST `/recurring-payments` | Bearer | recurrentes | cuerpo; Idempotency-Key | tests/unit/transport/recurring_test.go | AUTm 12, MEN 4, LIM 1, AUT 8, CUE 35, PRE 3, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E034 | GET `/recurring-payments/{recurringPaymentId}` | Bearer | recurrente {id} | id en ruta | tests/unit/transport/recurring_read_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, IDOR 2, RUT 7, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E035 | PATCH `/recurring-payments/{recurringPaymentId}` | Bearer | recurrente {id} | cuerpo; id en ruta; If-Match | tests/unit/transport/recurring_patch_test.go | AUTm 12, MEN 4, LIM 1, AUT 8, IDOR 2, CUE 24, RUT 7, PRE 5, JWT 2, INV 1, TRV 4 | N/A (1): enum_invalido_type se valida tras cargar el recurrente. | ACREDITADO |
| E036 | DELETE `/recurring-payments/{recurringPaymentId}` | Bearer | recurrente {id} | id en ruta | tests/unit/transport/recurring_delete_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, IDOR 2, RUT 7, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E037 | POST `/recurring-payments/{recurringPaymentId}/payments` | Bearer | recurrente {id} + movimiento | cuerpo; id en ruta; Idempotency-Key | internal/transport/http/recurring_payment_handler_test.go; tests/integration (E037) | AUTm 12, MEN 4, LIM 1, AUT 8, IDOR 2, CUE 22, RUT 7, PRE 3, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E038 | GET `/goals` | Bearer | metas | query: limit,cursor,status | tests/unit/transport/goals_list_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, QRY 12, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E039 | POST `/goals` | Bearer | metas | cuerpo; Idempotency-Key | tests/unit/transport/goals_test.go | AUTm 12, MEN 4, LIM 1, AUT 8, CUE 31, PRE 3, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E040 | GET `/goals/{goalId}` | Bearer | meta {id} | id en ruta | tests/unit/transport/goals_queries_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, IDOR 2, RUT 7, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E041 | PATCH `/goals/{goalId}` | Bearer | meta {id} | cuerpo; id en ruta; If-Match | tests/unit/transport/goals_update_test.go | AUTm 12, MEN 4, LIM 1, AUT 8, IDOR 2, CUE 22, RUT 7, PRE 5, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E042 | DELETE `/goals/{goalId}` | Bearer | meta {id} | id en ruta | tests/unit/transport/e042_store_stubs_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, IDOR 2, RUT 7, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E043 | POST `/goal-contributions/preview` | Bearer | metas del cuerpo (goalId) | cuerpo | tests/unit/transport/contributions_preview_test.go | AUTm 12, MEN 4, LIM 1, AUT 8, IDORb 1, CUE 21, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E044 | POST `/goal-contributions` | Bearer | metas del cuerpo + movimiento | cuerpo; Idempotency-Key | tests/unit/transport/contributions_create_test.go | AUTm 12, MEN 4, LIM 1, AUT 8, IDORb 1, CUE 24, PRE 3, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E045 | GET `/goal-contributions` | Bearer | aportaciones | query: limit,cursor,goalId,from,to,status | tests/unit/transport/contributions_list_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, QRY 17, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E046 | GET `/goal-contributions/{contributionId}` | Bearer | aportación {id} | id en ruta | tests/unit/transport/contributions_get_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, IDOR 2, RUT 7, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E047 | POST `/goal-contributions/{contributionId}/reverse` | Bearer | aportación {id} | cuerpo; id en ruta; Idempotency-Key | tests/unit/transport/contributions_reverse_test.go | AUTm 12, MEN 4, LIM 1, AUT 8, IDOR 2, CUE 14, RUT 7, PRE 3, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E048 | GET `/budgets` | Bearer | presupuestos | query: limit,cursor,period | tests/unit/transport/budgets_list_test.go; fintech_security_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, QRY 15, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E049 | PUT `/budgets` | Bearer | presupuestos | cuerpo; If-Match | tests/unit/transport/budgets_replace_test.go; fintech_security_test.go (TestFintechE049*) | AUTm 12, MEN 4, LIM 1, AUT 8, CUE 17, PRE 5, JWT 2, INV 1, TRV 4 | H-02 abierto: acepta cuerpo sin `budgets` requerido y lo trata como lista vacía (caso falta_budgets excluido; reproducción gated). | HALLAZGO ABIERTO |
| E050 | GET `/budgets/usage` | Bearer | presupuestos+movimientos | query: period | tests/unit/transport/budget_usage_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, QRY 5, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E051 | GET `/dashboard` | Bearer | resumen+metas+movimientos | query: period | tests/unit/transport/dashboard_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, QRY 5, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E052 | GET `/analytics/insights` | Bearer | movimientos (analítica) | query: period | tests/unit/transport/analytics_insights_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, QRY 5, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E053 | GET `/analytics/categories` | Bearer | movimientos (analítica) | query: period | tests/unit/transport/analytics_categories_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, QRY 5, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E054 | GET `/analytics/spending-patterns` | Bearer | movimientos (analítica) | query: period | tests/unit/transport/analytics_patterns_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, QRY 5, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E055 | GET `/analytics/recommendations` | Bearer | movimientos (analítica) | query: period | tests/unit/transport/analytics_recommendations_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, QRY 5, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E056 | GET `/analytics/savings-streak` | Bearer | movimientos (analítica) | ninguna | tests/unit/transport/analytics_savings_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E057 | GET `/notification-preferences` | Bearer | preferencias de notificación | ninguna | tests/unit/transport/notification_preferences_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E058 | PUT `/notification-preferences` | Bearer | preferencias de notificación | cuerpo | tests/unit/transport/notification_preferences_test.go | AUTm 12, MEN 4, LIM 1, AUT 8, CUE 20, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E059 | POST `/devices/push-tokens` | Bearer | dispositivos push | cuerpo; Idempotency-Key | tests/unit/transport/push_devices_test.go | AUTm 12, MEN 4, LIM 1, AUT 8, CUE 20, PRE 3, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E060 | DELETE `/devices/push-tokens/{deviceRegistrationId}` | Bearer | dispositivo {id} | id en ruta | tests/unit/transport/push_devices_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, IDOR 2, RUT 7, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E061 | GET `/notifications` | Bearer | notificaciones | query: limit,cursor,isRead,type | tests/unit/transport/notifications_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, QRY 13, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E062 | PATCH `/notifications/{notificationId}/read` | Bearer | notificación {id} | id en ruta | tests/unit/transport/notifications_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, IDOR 2, RUT 7, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E063 | POST `/notifications/read-all` | Bearer | notificaciones | ninguna | tests/unit/transport/notifications_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, JWT 2, INV 1, TRV 4 | N/A: control positivo (503 fail-closed: exige Redis). | ACREDITADO |
| E064 | GET `/reminders` | Bearer | recordatorios | query: limit,cursor,active | internal/transport/http/reminders_handler_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, QRY 12, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E065 | POST `/reminders` | Bearer | recordatorios | cuerpo; Idempotency-Key | internal/transport/http/reminders_handler_test.go | AUTm 12, MEN 4, LIM 1, AUT 8, CUE 23, PRE 3, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E066 | PATCH `/reminders/{reminderId}` | Bearer | recordatorio {id} | cuerpo; id en ruta; If-Match | internal/transport/http/reminders_handler_test.go | AUTm 12, MEN 4, LIM 1, AUT 8, IDOR 2, CUE 15, RUT 7, PRE 5, JWT 2, INV 1, TRV 4 | N/A (3): title>120 y dueAt inválida se validan tras cargar el recordatorio. | ACREDITADO |
| E067 | DELETE `/reminders/{reminderId}` | Bearer | recordatorio {id} | id en ruta | internal/transport/http/reminders_handler_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, IDOR 2, RUT 7, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E068 | GET `/users/me/preferences` | Bearer | preferencias | ninguna | tests/unit/transport/preferences_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E069 | PATCH `/users/me/preferences` | Bearer | preferencias | cuerpo; If-Match | tests/unit/transport/preferences_test.go | AUTm 12, MEN 4, LIM 1, AUT 8, CUE 15, PRE 5, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E070 | GET `/help/faq` | público | ninguno (FAQ) | ninguna | tests/unit/transport/content_test.go | LIM 1, INV 1, PUBL 3, TRV 4 | - | ACREDITADO |
| E071 | GET `/education/tips` | público | ninguno (tips) | ninguna | tests/unit/transport/content_test.go | LIM 1, INV 1, PUBL 3, TRV 4 | - | ACREDITADO |
| E072 | GET `/health/live` | público | ninguno (liveness) | ninguna | tests/unit/transport/health_normative_test.go; tests/integration/http_integracion_test.go | LIM 1, INV 1, PUBL 4, TRV 4 | - | ACREDITADO |
| E073 | GET `/health/ready` | público | ninguno (readiness) | ninguna | tests/unit/transport/health_normative_test.go; tests/integration/http_integracion_test.go | LIM 1, INV 1, PUBL 4, TRV 4 | - | ACREDITADO |
| E074 | GET `/demo/bootstrap` | Bearer | sandbox estático (sin datos del titular) | ninguna | internal/transport/http/demo_bootstrap_handler_test.go | AUTm 12, MEN 1, LIM 1, AUT 8, JWT 2, INV 1, TRV 4 | - | ACREDITADO |
| E075 | POST `/voice/parse` | Bearer | ninguno (sin persistencia) | cuerpo | internal/transport/http/voice_parse_handler_test.go | AUTm 12, MEN 4, LIM 1, AUT 8, CUE 17, JWT 2, INV 1, TRV 4 | - | ACREDITADO |

SEGURIDAD_ENDPOINTS_ACREDITADOS=73/75

## Comandos y resultados (2026-12-02)

Sin Docker/WSL/AWS/red. Desde `.worktrees/h09-final-seguridad`:

- `gofmt -l cmd/server tests/security` -> sin salida.
- `go vet ./cmd/... ./tests/security/...` -> sin salida (OK).
- `go test -count=1 ./cmd/server/` -> ok.
- `go test -count=1 -v -run TestSeguridad ./cmd/server/` -> 2031 subpruebas PASS, 0 FAIL, 13 pruebas PASS.
- `go test -count=1 ./tests/security/...` -> ok.
- `go test -race ...` -> NOT_RUN (cgo no disponible).
- `NEXUM_SEGURIDAD_HALLAZGOS=1 go test -count=1 -run TestHallazgosAbiertosReproduccion ./cmd/server/` -> FAIL esperado (reproduce H-01 y H-02); sin la variable, NOT_RUN.
