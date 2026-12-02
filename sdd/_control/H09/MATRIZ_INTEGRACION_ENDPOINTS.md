# Matriz de integración por endpoint E001-E075 (H09, Frente B)

Rama `fix/h09-final-integracion`, base `origin/main` a9d75c1. Documento propio del Frente B.
Estados que no se mezclan: implementado ≠ probado ≠ fusionado ≠ desplegado ≠ acreditado. Aquí sólo se declara
"probado en el nivel indicado"; no se declara nada desplegado ni acreditado en AWS.

## 1. Niveles de evidencia

| Nivel | Significado | Qué prueba | Qué NO prueba |
|---|---|---|---|
| N1 | Router real -> middleware/autenticación real -> handler real -> servicio de aplicación real -> repositorio de prueba con estado | Contrato HTTP, validación, precondiciones, lógica de negocio, estado inicial/final, aislamiento A/B | Persistencia DynamoDB real |
| N2 | N1 + adaptador real disponible en entorno de prueba | Además: el adaptador real (p. ej. sellador AES-GCM, modelo K-Means, token RS256, worker READALL) | Servicios externos reales |
| N3 | Servicio externo simulado (servidor HTTP de bucle local) | Composición real de `cmd/server` con DynamoDB simulado fail-closed | Persistencia real |
| N4 | Certificación E2E histórica AWS (v0.24.0) | Fuera de este frente: `EVIDENCIA_CERT_75_V0240.md`, no se reejecuta ni se afirma aquí | — |

Regla: ninguna prueba de este documento acredita DynamoDB productivo. Los dobles con estado reproducen las reglas
documentadas de los puertos (idempotencia por titular, CAS por versión, tombstone, orden por SK, sin `Scan`) y no
sustituyen a `tests/unit/dynamo` (adaptadores contra el SDK) ni a la certificación N4.

## 2. Dependencias reales vs sustituidas

| Componente | En estas pruebas |
|---|---|
| Router, middleware de traza/recuperación/cabeceras, autenticación Bearer, handlers | REAL |
| Servicios `internal/application/*` (movimientos, metas, aportaciones, presupuestos, recurrentes, recordatorios, notificaciones, preferencias, perfil, ingreso, consentimientos, onboarding, push, analítica, voz) | REAL |
| Tokens de acceso | REAL: RS256 con clave generada por la prueba (`security.LoadTokenProvider`) |
| Sellador de tokens push | REAL (N2): `internal/adapters/crypto` AES-GCM con clave aleatoria de la prueba |
| Modelo de recomendaciones E055 | REAL (N2): `ml.Load()` embebido |
| Worker de lectura masiva E063 | REAL (N2): `notifications.ReadAllWorker.Ciclo` |
| Persistencia (DynamoDB) | SUSTITUIDA: `libroMayor` (existente), los almacenes con estado de `tests/integration` y, para identidad, `tests/support/identitystore` (un único propietario de estado para los puertos de registro, login, refresh, logout, sesiones, revocación, cambio y restablecimiento de contraseña, verificación de correo y eliminación de cuenta) |
| Autorizador de sesión | `sesionesDoble` (alta/revocación) en las pruebas de recursos; en las de identidad es el propio `identitystore.Store` (estado ACTIVE, época y expiración del perfil); REAL (`LogoutStore`) en `cmd/server` contra DynamoDB simulado |
| Redis / limitadores de cuota | SUSTITUIDOS por `identitystore.Cuotas` (identidad: 429 con Retry-After y fallo cerrado 503); `nil` en el resto de endpoints (sin cuota simulada) |
| SES / FCM | NO se contacta a ninguno. Correo de E005/E010: `identitystore.Correo` captura destino y token (el envío de E005 lo hace el `ResetWorker` REAL); el token push de E059 sólo se sella |
| AWS, Docker, red | NO |

El libro compartido hace que las pruebas crucen endpoints: E028 -> E026/E050/E051/E053; E031 -> E026/E053;
E039 -> E044 -> E040/E038/E051; E033 -> E037 -> E026; E044/E047 -> E056; E042 -> E038/E040.

## 3. Archivos

- `tests/integration/router_soporte_test.go`: entorno (router real + tokens reales + sesiones con estado + cadena de middleware).
- `tests/integration/router_oleada3_test.go`: E026, E037, E042-E051.
- `tests/integration/router_metas_test.go`: E038-E041 (+ E042/E044 cruzados).
- `tests/integration/router_movimientos_test.go`: E027-E031.
- `tests/integration/router_recurrentes_test.go`: E032-E036 (+ E037).
- `tests/integration/router_preferencias_test.go`: E057, E058, E068, E069.
- `tests/integration/router_recordatorios_test.go`: E064-E067.
- `tests/integration/router_perfil_ingreso_test.go`: E012, E013, E024, E025.
- `tests/integration/router_consentimientos_test.go`: E016, E017.
- `tests/integration/router_onboarding_test.go`: E018, E019.
- `tests/integration/router_dispositivos_test.go`: E059, E060.
- `tests/integration/router_notificaciones_test.go`: E061-E063.
- `tests/integration/router_analitica_test.go`: E052-E056.
- `tests/integration/router_salud_test.go`: E072, E073.
- `tests/integration/router_identidad_test.go`: E002-E011 y E014 (`TestRouterIdentidadSesionesE002E003E004E008E009`, `TestRouterIdentidadCuotasYFalloCerradoE002E003`, `TestRouterRecuperacionDeContrasenaE005E006`, `TestRouterCambioDeContrasenaE007`, `TestRouterVerificacionDeCorreoE010E011`, `TestRouterEliminacionDeCuentaE014`).
- `tests/integration/router_exportacion_test.go`: E020 (`Fuente` compuesta sobre los dobles de la suite).
- `tests/integration/router_bootstrap_test.go`: E021.
- `tests/support/identitystore/identitystore.go` y `dobles.go`: doble de identidad con estado compartido (nuevo, propietario único) y adaptadores de prueba de correo, cuotas y lease. `tests/support/memorystore` no se modifica; el nuevo almacén lo envuelve para E001.
- `tests/integration/router_soporte_test.go`: `llamar` fija `RemoteAddr` loopback (la política de IP de identidad sólo acepta un peer loopback sin XFF).
- `cmd/server/integracion_estaticos_test.go`: E015, E022, E023, E070, E071, E074, E075 (composición real `montarOleada1..5`).
- `tests/integration/financial_integrity_test.go`: único cambio, el doble `libroMayor` ahora excluye el tombstone de E031 de los agregados (los adaptadores reales lo excluyen).
- Reutilizados sin cambio: `tests/integration/register_http_test.go` (E001), `tests/integration/http_integracion_test.go`, `cmd/server/matriz_endpoints_test.go`.

Cobertura transversal ya existente para los 75 (no cuenta como integración por endpoint): `cmd/server/matriz_endpoints_test.go`
(`TestMatrizContratoOperaciones75`: 75 operaciones, 62 Bearer, 13 públicas; `TestMatrizAutenticacionPorOperacionProtegida`: 12 casos de
credencial inválida x 62 operaciones = 401; `TestMatrizEntradaInvalidaYFalloCerradoPorOperacion`: sin 2xx ni internos con DynamoDB simulado). Es N3
y sólo prueba autenticación y fail-closed, no lógica de negocio.

## 4. Matriz por endpoint

Convenciones. "Aut." = en cada test se exige 401 sin cabecera (`UNAUTHORIZED`) y con Bearer basura, y (donde se indica) con sesión revocada.
"Aisl." = el titular B no lee ni modifica el recurso del titular A (404 homogéneo o lista vacía). Importes siempre cadenas decimales (`"1000.00"`),
verificados como cadena, nunca float. T = `TestRouter...` en `tests/integration` salvo que se indique `cmd/server`.

### 4.1 Auth y sesiones (E001-E011)

| ID | Método ruta | Nivel | Prueba concreta (caso) | Qué verifica / estado |
|---|---|---|---|---|
| E001 | POST /auth/register | N1 | `register_http_test.go`: `TestRegisterHTTPRespuesta201Completa`, `TestRegisterHTTPTwoInstancesSameKeyReplay`, `...SameEmailDifferentKeys`, `...RateLimited`, `...Unavailable` | Router real + `RegisterService` real + `memorystore`: 201 completo, replay idempotente, correo duplicado, 429, 503. Reutilizado |
| E002 | POST /auth/login | N3 | `TestRouterIdentidadSesionesE002E003E004E008E009/E002_validacion_y_credenciales_sin_enumeracion`, `.../E002_login_correcto_crea_sesion_y_tokens_utilizables`; `TestRouterIdentidadCuotasYFalloCerradoE002E003` | Argon2id real y emisor RS256 real. Content-Type, email, password, campo extra, platform ios -> 400; contraseña errónea, cuenta inexistente y cuenta DISABLED -> 401 `UNAUTHORIZED` con el mismo mensaje; OK 200 con 8 campos, `expiresIn 900`, sesión ACTIVE persistida, localizador por digest (no el refresh en claro), el access token autoriza E008; cuota 429 `Retry-After 30`; Redis caído 503. Sin sesión creada en los rechazos |
| E003 | POST /auth/refresh | N3 | `.../E003_rotacion_replay_revoca_la_familia`; `TestRouterIdentidadCuotasYFalloCerradoE002E003` | Cuerpo vacío 400; token desconocido y deviceId distinto 401; rotación 200 (refresh nuevo, mismo sessionId, localizador anterior CONSUMED, nuevo ACTIVE, nuevo access válido); replay del consumido 409 `CONFLICT` y sesión REVOKED `REFRESH_REPLAY_DETECTED`; el refresh legítimo posterior 401 y los access tokens de la sesión 401; Redis caído 503 |
| E004 | POST /auth/logout | N3 | `.../E004_cierre_de_sesion_revoca_acceso_y_refresh` | 204 sin cuerpo; sesión REVOKED `USER_LOGOUT`; localizador de refresh vigente REVOKED; refresh 401; el mismo access ya no autoriza (segundo logout 401); otra sesión del titular sigue operativa |
| E005 | POST /auth/password/forgot | N3 | `TestRouterRecuperacionDeContrasenaE005E006/E005_validacion_y_respuesta_identica_con_y_sin_cuenta`, `.../E005_el_worker_real_entrega_el_correo_y_cierra_el_trabajo`, `.../E005_E006_cuotas_y_fallo_cerrado`, `.../E005_fallo_de_correo_reintenta_sin_perder_el_trabajo` | Email inválido 422; campo extra/JSON roto 400; 202 `{status:accepted,requestId}` idéntico con y sin cuenta (misma admisión RESET#, trabajo sólo con cuenta); no envía en la petición; el `ResetWorker` REAL entrega 1 correo (destino y token de 43 caracteres capturados, sin SES) y no reenvía; proveedor caído -> el siguiente ciclo lo entrega; cuota 429 `Retry-After 900` sin nuevo trabajo; Redis caído 503 sin aceptar trabajo |
| E006 | POST /auth/password/reset | N3 | `.../E006_validacion_y_token_invalido`, `.../E006_restablece_invalida_sesiones_y_el_token_es_de_un_solo_uso`, `.../E005_E006_cuotas_y_fallo_cerrado` | Token del correo capturado por E005. Contraseña corta/ausente 422; token desconocido 400; OK 200: hash, versión y `sessionEpoch` avanzan, el access previo da 401 (época A6), login con la clave vieja 401 y con la nueva 200; segundo uso 409 `CONFLICT`; B intacta; cuota 429; Redis caído 503 |
| E007 | POST /auth/password/change | N3 | `TestRouterCambioDeContrasenaE007/rechazos_sin_efecto`, `.../cambio_correcto_revoca_todas_las_sesiones_del_titular`, `.../cuota_y_fallo_cerrado` | Clave corta / actual incorrecta 422, campo extra 400 (sin escritura); OK 200 con época+1 y versión+1: el access actual y el de otra sesión del titular dan 401, B sigue 200; login con la clave vieja 401; cuota 429; limitador caído 503 |
| E008 | GET /auth/sessions | N3 | `.../E008_listado_paginado_aislado_y_sin_campos_internos` | 3 sesiones de A en 2 páginas (limit=2) sin duplicados, 5 campos por ítem, exactamente 1 `current`, la revocada por replay sale `revoked:true`, sin refreshHash/jti/familia/dispositivo; cursor de otro limit o de otro titular 400, cursor corto y limit=101 400; B ve sólo la suya |
| E009 | DELETE /auth/sessions/{sessionId} | N3 | `.../E009_revocacion_ajena_inexistente_idempotente_y_rechazo_posterior` | uuid inválido 400; inexistente y de otro titular 404 (la sesión de A queda ACTIVE); 204 sin cuerpo con motivo `USER_REVOKED_SESSION`; repetir 204; el access de la sesión revocada 401; E008 la refleja `revoked:true`; B intacta |
| E010 | POST /auth/email-verification/request | N3 | `TestRouterVerificacionDeCorreoE010E011/E010_emite_token_de_un_solo_uso_y_envia_el_correo`, `.../E010_fallo_de_correo_503_sin_simular_envio`, `.../cuotas_y_fallo_cerrado` | 202; token persistido (sólo su hash) y correo capturado al destino del perfil con token de 43 caracteres y vida de 30 min; proveedor caído 503 sin registrar un envío; ya verificado 409 sin correo; cuota 429 sin token ni correo nuevos |
| E011 | POST /auth/email-verification/confirm | N3 | `.../E011_validacion_y_token_inexistente`, `.../E011_confirma_una_vez_y_E010_deja_de_enviar`, `.../cuotas_y_fallo_cerrado` | Token corto 400; campo extra 400; desconocido 400 (perfil sin verificar); OK 200 con `emailVerified` y versión+1; segundo uso 409; E002 posterior devuelve `emailVerified:true`; B intacta; cuota 429 |

### 4.2 Perfil, configuración y privacidad (E012-E025, E057-E058, E068-E069)

| ID | Método ruta | Nivel | Prueba concreta (caso) | Precondición/fixture -> datos -> esperado -> estado |
|---|---|---|---|---|
| E012 | GET /users/me | N1 | `TestRouterPerfilE012E013/E012_perfil_del_titular_conocido` | Perfiles A ("Ana", verificado) y B sembrados -> 200, 6 campos exactos, `Cache-Control: private, no-store`, B ve el suyo. Aut. |
| E013 | PATCH /users/me | N1 | `TestRouterPerfilE012E013/E013_modificacion_precondiciones_y_campos_no_modificados` | Sin If-Match 428; `"v9"` 412 `VERSION_CONFLICT`; `displayName:""` 422; campo ajeno 400; válido 200 (v1->v2, email intacto, ETag `"v2"`); If-Match viejo 412; E012 refleja; B intacto. Aut. |
| E014 | DELETE /users/me | N3 | `TestRouterEliminacionDeCuentaE014/rechazos_sin_efecto`, `.../aceptada_programa_la_purga_y_revoca_todas_las_sesiones`, `.../segunda_solicitud_y_aislamiento_entre_titulares` | Frase errónea / clave incorrecta / sin clave 422, campo extra y Content-Type 400 (perfil intacto, sin purga); 202 con recibo de 5 campos (`scheduled`, `sessionsRevoked:true`), perfil `DELETION_PENDING` con época+1 y versión+1, control con hash del correo; todos los access/refresh/login de la cuenta dejan de funcionar; segunda solicitud 401; B intacta. SOLO la solicitud: la purga multi-ítem posterior NO se ejecuta aquí (ver §6) |
| E015 | GET /privacy/notices/current | N1 (composición real) | `cmd/server` `TestIntegracionEstaticosPublicosE015E022E023E070E071/E015_aviso_vigente_con_fecha_inmutable`; `TestIntegracionE015FailClosedSinFechaEfectiva` | Con `E015_EFFECTIVE_AT=2026-11-20T00:00:00Z`: 200, versión `2026-11-v3`, fecha exacta, texto/url/contenido no vacíos; sin fecha 503 `CONTENT_NOT_AVAILABLE`. Pública |
| E016 | GET /users/me/consents | N1 | `TestRouterConsentimientosE016E017/E016_*` | Vacío -> lista vacía; tras E017 historial de 3 en orden, paginación limit=2 sin duplicados, cursor de otro titular/otro limit 400, limit 0/101 400, B sólo ve la suya. Aut. |
| E017 | POST /users/me/consents | N1 | `TestRouterConsentimientosE016E017/E017_registro_validacion_y_denegacion_explicita` | Sin `granted` 422, propósito inválido 422, versión vacía 422, tipo erróneo 400 (sin escritura); `granted:false` se conserva (201, 5 campos); historial de sólo adición. Aut. |
| E018 | GET /users/me/onboarding | N1 | `TestRouterOnboardingE018E019/E018_sin_estado_404`, `.../E019_completar_conserva_campos_no_enviados_y_E018_lo_refleja` | Sin ítem 404 `NOT_FOUND`; tras E019 refleja pasos/permisos/version=3; B 404. Aut. |
| E019 | PATCH /users/me/onboarding | N1 | `TestRouterOnboardingE018E019/E019_validacion_y_creacion`, `.../E019_completar_...` | Paso inexistente 422; campo desconocido 400; creación v1 con pasos en orden canónico, `done=false`, `completedAt=null`; completar fija `completedAt` y lo conserva; `microphone` no enviado se conserva. Aut. |
| E020 | GET /users/me/export | N1 | `TestRouterExportacionE020/E020_recorre_las_8_colecciones_con_singletons_en_cada_pagina`, `.../E020_contenido_exacto_decimales_y_sin_campos_internos`, `.../E020_validacion_de_cursor_limite_y_aislamiento` | Servicio REAL con una `Fuente` que compone los dobles de la suite: 16 filas de 8 colecciones en 4 páginas (limit=4) sin duplicados ni exceso, los 6 singletons completos en cada página, movimiento/aportación/presupuesto creados por E028/E044/E049; importes exactos (`250.75`, `200.00`, `18500.50`), efecto de E044 en la meta (`200.00`), perfil con 6 campos, dispositivo con 5 campos sin token ni huella, nada de B; limit 0/101/abc, cursor corto/manipulado/de otro titular 400; B 2 movimientos y singletons nulos; sin perfil 404 |
| E021 | GET /bootstrap | N1 | `TestRouterBootstrapE021/E021_agrega_perfil_resumen_y_catalogo`, `.../E021_refleja_E013_y_E028_y_no_cruza_titulares`, `.../E021_rechaza_parametros_y_metodo_y_sin_perfil_404` | Perfil + resumen + catálogo; el resumen coincide campo a campo con E026; tras E013 (nombre, versión 2) y E028 (gasto 250.75) cambia a `1250.75`/neto `3749.25`; B ve lo suyo; query 400; sin perfil 404 |
| E022 | GET /catalogs/categories | N1 (composición real) | `cmd/server` `.../E022_categorias_catalogo_conocido` | 7 categorías exactas (id/name/type), `public, max-age=300`. Pública |
| E023 | GET /catalogs/frequencies | N1 (composición real) | `cmd/server` `.../E023_frecuencias_catalogo_conocido` | 7 frecuencias en orden (`weekly`..`annual`), 2 campos. Pública |
| E024 | GET /income | N1 | `TestRouterIngresoE024E025` | A sin ingreso 404; B (seed 10000.00 mensual v3) -> 200 `"10000.00"`, ETag `"v3"`; tras E025 refleja `"20000.00"`; B intacto. Aut. |
| E025 | PUT /income | N1 | `TestRouterIngresoE024E025` | Sin If-Match 428; `"v5"` 412; monto 0.00 422; monto numérico 400; frecuencia inválida 422 (sin escritura); `"v1"` crea (v2, `"18500.50"`); `"v1"` ya obsoleto 412; `"v2"` actualiza a v3. Aut. |
| E057 | GET /notification-preferences | N1 | `TestRouterPreferenciasNotificacionE057E058/E057_defaults_del_contrato` | Primera lectura materializa defaults (push false, reminder true, budgetAlerts true, streak false, v1); B aislado. Aut. |
| E058 | PUT /notification-preferences | N1 | `TestRouterPreferenciasNotificacionE057E058/E058_actualiza_y_conserva_version_monotona` | Tipo erróneo 400; hora inválida 422 (sin escritura); válido 200 v2; E057 refleja `quietHours`. Aut. |
| E068 | GET /users/me/preferences | N1 | `TestRouterPreferenciasPersonalesE068E069/E068_primera_lectura_materializa_defaults` | 200 con `locale es-MX`, `timezone America/Mexico_City`, `timeZone`, `version 1` (4 campos del OpenAPI); persiste defaults sólo de A; sin ETag (el OpenAPI no lo declara). Aut. |
| E069 | PATCH /users/me/preferences | N1 | `TestRouterPreferenciasPersonalesE068E069/E069_precondiciones_validacion_y_efecto`, `.../aislamiento_entre_titulares` | 428; `"v9"` 412; locale `zz` / zona inexistente 422; campo ajeno 400; `en-US` -> v2 con `timezone` intacta; PATCH `{}` no sube versión; B independiente. Aut. |

### 4.3 Movimientos, recurrentes, metas, aportaciones, presupuestos, resumen y dashboard (E026-E051)

| ID | Método ruta | Nivel | Prueba concreta (caso) | Precondición/fixture -> datos -> esperado -> estado |
|---|---|---|---|---|
| E026 | GET /financial-summary | N1 | `TestRouterAportacionesE043aE047.../E026_E051_suman_una_sola_vez`, `.../E047_reversion_y_efecto_en_E026`; `TestRouterMovimientosE027aE031/E026_y_E050_reflejan_el_alta_exacta`, `.../E031_eliminacion_...`; `TestRouterE037...` | Ingreso 5000.00, gasto 1000.00, ahorro 275.00, neto 3725.00 (una sola suma de la aportación); reversión baja ahorro a 75.00; E028 3765.44 exacto; B en 0.00; 7 campos exactos. Aut. |
| E027 | GET /movements | N1 | `TestRouterMovimientosE027aE031/E027_paginacion_filtros_y_aislamiento` | 5 vigentes recorridos limit=2 sin duplicados; cursor manipulado/otro filtro/otro titular 400; limit 0 y type inválido 400; `type=income` 1; B ve 1. Aut. |
| E028 | POST /movements | N1 | `.../E028_alta_validacion_y_replay` | Sin Idempotency-Key 400; importe numérico/`"1234.5"` 400; 0.00, USD, tipo inválido 422 (sin escritura); 201 con 10 campos, `Location`, v1; replay con `X-Idempotent-Replay`; mismo key otro cuerpo 409 `CONFLICT`. Aut. |
| E029 | GET /movements/{id} | N1 | `.../E029_lectura_y_aislamiento` | 200 contenido conocido, `occurredAt` `...T10:00:00.000Z`, ETag `"v1"`; B 404; inexistente 404. Aut. |
| E030 | PATCH /movements/{id} | N1 | `.../E030_modificacion_parcial_y_precondiciones` | 428; `"v9"` 412; B 404; `amount` no editable 400; cambia descripción/categoría (v2, importe y fecha intactos); `"v1"` obsoleto 412; E029 refleja. Aut. |
| E031 | DELETE /movements/{id} | N1 | `.../E031_eliminacion_idempotente_y_efecto_en_E026`, `.../E031_movimiento_ligado_a_aportacion_409` | B 404; 204 sin cuerpo; E029 404; repetir 204; gasto desaparece de E026 (30.00) y de E027; movimiento ligado a aportación 409 y sigue visible. Aut. |
| E032 | GET /recurring-payments | N1 | `TestRouterRecurrentesE032aE036.../E032_listado_filtros_paginacion_y_aislamiento` | 3 reglas de A en 2 páginas sin duplicados, `type=income` 1, `type`/`active` inválidos 400, cursor manipulado/ajeno 400, B ve 1. Aut. |
| E033 | POST /recurring-payments | N1 | `.../E033_alta_validacion_replay_sin_generar_pagos` | Sin clave 400; monto 0.00 422; nombre vacío 400; 201 con 11 campos, v1, activa, `Location`; replay marcado; otro cuerpo 409; no crea movimientos. Aut. |
| E034 | GET /recurring-payments/{id} | N1 | `.../E034_lectura_y_aislamiento` | 200 + ETag `"v1"`; B 404. Aut. |
| E035 | PATCH /recurring-payments/{id} | N1 | `.../E035_modificacion_parcial_y_precondiciones` | 428; `"v7"` 412; B 404; `frequency` no admitida 400; nombre+monto (v2, `nextDueDate` y `frequency` intactos); `"v1"` obsoleto 412. Aut. |
| E036 | DELETE /recurring-payments/{id} | N1 | `.../E036_eliminacion_desactiva_y_E037_deja_de_pagar` | B 404; 204; activas pasan de 3 a 2; pagar la regla eliminada se rechaza (404/409/422) sin movimiento; repetir 204; inexistente 404. Aut. |
| E037 | POST /recurring-payments/{id}/payments | N1 | `TestRouterE037PagoRecurrenteConEfectoEnResumen`; `TestRouterRecurrentesE032aE036.../E037_paga_la_regla_modificada_y_E026_lo_refleja` | Sin clave 400; B 404; monto numérico 400; 200 con movimiento `1000.00`, `occurredAt 2026-11-06T05:30:00.000Z` (día civil local), vínculo a la regla; replay marcado sin 2.º movimiento; mismo día otra clave 409; E026 gasto `1000.00` (B `0.00`). Aut. |
| E038 | GET /goals | N1 | `TestRouterMetasE038aE041.../E038_listado_paginado_con_totales` | 3 metas de A en 2 páginas sin duplicados; `totals.activeCount 3`, `saved "550.50"` (toda la colección); cursor de B 400; `status` inválido 400; `status=archived` 0; B ve 1. Aut. |
| E039 | POST /goals | N1 | `.../E039_creacion_replay_y_conflicto` | Sin clave / USD / monto numérico 400; monto 0.00 422 (sin escritura); 201 con `savedAmount == openingSaved "100.00"`, `Location`; replay; otro cuerpo 409. Aut. |
| E040 | GET /goals/{id} | N1 | `.../E040_lectura_y_aislamiento`, `.../E044_aporta_y_E040_refleja_el_ahorro` | 9 campos exactos, ETag `"v1"`; B 404; tras E044 `savedAmount "350.50"` y `openingSaved "100.00"` intacto. Aut. |
| E041 | PATCH /goals/{id} | N1 | `.../E041_actualizacion_precondiciones_y_campos` | 428; `W/"v2"` y `"v99"` 412; B 404; objetivo `350.49` bajo el ahorro 422; nombre+objetivo OK (ETag nuevo, `targetDate` y `savedAmount` intactos); If-Match previo 412. Aut. |
| E042 | DELETE /goals/{id} | N1 | `TestRouterE042EliminacionDeMetaConAportaciones`; `TestRouterMetasE038aE041.../E042_con_aportacion_vigente_409_y_sin_ella_204_y_E038_la_excluye` | Con aportación vigente 409 y sin tombstone; B 404; sin aportaciones 204 sin cuerpo (meta archivada, otra intacta, fuera del dashboard/E038/E040); 2.º DELETE 204 idempotente sin escritura; inexistente 404. Aut. |
| E043 | POST /goal-contributions/preview | N1 | `TestRouterAportacionesE043aE047.../E043_preview_valido_no_escribe`, `.../E043_suma_incompleta_422`, `.../E043_meta_ajena_404` | 200 (5 campos, `remaining "0.00"`, `canCommit true`) sin escribir; suma incompleta 422 `BUSINESS_RULE_VIOLATION`; meta ajena 404/422. Aut. |
| E044 | POST /goal-contributions | N1 | `.../E044_sin_idempotency_key_400`, `.../E044_capacidad_excedida_es_atomica`, `.../E044_alta_y_replay` | Sin clave 400; capacidad excedida rechaza TODO (sin aportación, sin movimiento, meta intacta); 3 altas (200.00/50.00/25.00 dividida) -> 3 aportaciones + movimientos ligados; replay marcado sin duplicar; otro cuerpo 409. Aut. |
| E045 | GET /goal-contributions | N1 | `.../E045_paginacion_sin_duplicados` | limit=2: página 1 con cursor, página 2 con 1, sin duplicados, cubre las 3; cursor manipulado 400; B lista vacía. Aut. |
| E046 | GET /goal-contributions/{id} | N1 | `.../E046_consulta_y_aislamiento` | 200 con 2 asignaciones, `amount "25.00"`; B 404; inexistente 404. Aut. |
| E047 | POST /goal-contributions/{id}/reverse | N1 | `.../E047_reversion_y_efecto_en_E026` | B 404; sin clave 400; 200 `reversed`, meta A 1000 centavos (resta 200.00), E026 ahorro 75.00; segunda reversión 409 sin restar otra vez; E046 refleja. Aut. |
| E048 | GET /budgets | N1 | `TestRouterPresupuestosE048E049E050` | Sin conjunto: lista vacía y ETag `"b2026-11-0"`; tras E049 pagina 1+1 con ETag `"b2026-11-1"`, sin duplicar categoría; B vacío y ETag `-0`; periodo `2026-13` 400. Aut. |
| E049 | PUT /budgets | N1 | `TestRouterPresupuestosE048E049E050` | 428 sin If-Match; `W/` 400; ETag de otro periodo 412 `VERSION_CONFLICT`; `"b2026-11-0"` crea (200, ETag `-1`, 2 límites `"1000.00"`); ETag obsoleto 412. Aut. |
| E050 | GET /budgets/usage | N1 | `TestRouterPresupuestosE048E049E050` | Sin presupuesto 0 filas; con límites: comida `250.00`, transporte `100.00` (sólo gasto; el ahorro no consume). Aut. |
| E051 | GET /dashboard | N1 | `TestRouterAportacionesE043aE047.../E026_E051_suman_una_sola_vez`; `TestRouterE042...` | 5 campos; 2 metas de A (no B) con `savedAmount 210.00 / 165.00`; la meta eliminada desaparece. Aut. |

### 4.4 Analítica (E052-E056)

| ID | Método ruta | Nivel | Prueba concreta (caso) | Qué verifica |
|---|---|---|---|---|
| E052 | GET /analytics/insights | N2 | `TestRouterAnaliticaE052aE056/sin_datos_...`, `.../E052_E054_E055_con_historial_suficiente` | Sin muestras `enoughData false`, `minimumSamples 12`, sin items; con 14+ movimientos items de 6 campos; B sin historial no hereda. Aut. |
| E053 | GET /analytics/categories | N1 | `.../E053_reparto_exacto_100_por_ciento_con_decimal`, `.../E031_elimina_y_E053_deja_de_contar` | 600/300/100 -> 60/30/10 % (suma 100) con `amount "600.00"`; el ingreso no cuenta; periodo inválido 400; B 0; el movimiento eliminado deja de contar. Aut. |
| E054 | GET /analytics/spending-patterns | N1 | `.../E052_E054_E055_con_historial_suficiente` | Patrón `comida` con `sampleSize >= 3`; sin gastos vacío. Aut. |
| E055 | GET /analytics/recommendations | N2 | `.../sin_datos_...`, `.../E052_E054_E055_con_historial_suficiente` | Sin historial `hasEnoughData false` sin inventar; con historial `true`, items de 5 campos, respuesta determinista (2 llamadas idénticas), modelo K-Means real. Aut. |
| E056 | GET /analytics/savings-streak | N1 | `.../E056_racha_con_aportaciones_reales_E044` | Sin aportaciones 0 días, zona UTC, `asOfDate 2026-11-19`; 3 días consecutivos reales creados por E044 -> 3 (el hueco del 14 no suma); B 0; revertir la de hoy -> 0. Aut. |

### 4.5 Notificaciones, dispositivos, recordatorios y voz/demo (E059-E067, E074-E075)

| ID | Método ruta | Nivel | Prueba concreta (caso) | Qué verifica |
|---|---|---|---|---|
| E059 | POST /devices/push-tokens | N2 | `TestRouterDispositivosPushE059E060/E059_registro_validacion_cifrado_y_replay`, `.../E059_mismo_dispositivo_rota_token_conservando_id` | Sin clave 400; proveedor/token inválido 400; 201 con 4 campos sin el token; en el almacén el token está cifrado (AES-GCM real) y sólo se abre con el AAD del titular; replay sin duplicar; otro token misma clave 409; misma etiqueta conserva el id. Sin FCM. Aut. |
| E060 | DELETE /devices/push-tokens/{id} | N2 | `.../E060_baja_aislamiento_e_idempotencia` | B 404 (A sigue activo); 204 sin cuerpo y dispositivo inactivo; repetir 204; inexistente 404. Aut. |
| E061 | GET /notifications | N1 | `TestRouterNotificacionesE061E062E063ConWorker/E061_listado_estructura_paginacion_filtros_y_contador` | 30 de A en páginas de 10 sin duplicados, orden más reciente primero, `unreadCount 28`, `isRead=false` 28, `type=budget` 6, `type`/`limit`/cursor inválidos 400, B ve 3. Aut. |
| E062 | PATCH /notifications/{id}/read | N1 | `.../E062_marca_leida_idempotente_y_aislada` | B 404 (no marca); 200 `isRead true`; repetir 200 y contador baja una sola vez (27); inexistente 404. Aut. |
| E063 | POST /notifications/read-all | N2 | `.../E063_sin_capacidad_503_y_no_persiste`, `.../E063_aceptacion_202_y_procesamiento_asincrono_con_worker` | Sin capacidad 503 sin persistir; query -> 400; 202 `{status:accepted, requestId}` sin procesar (siguen 27 sin leer); el `ReadAllWorker` real procesa: estado `completed`, `processedCount 27`, cola vacía, 0 sin leer en A, B intacto (3). Aut. |
| E064 | GET /reminders | N1 | `TestRouterRecordatoriosE064aE067/E064_listado_filtro_paginacion_y_aislamiento` | 3 de A en 2 páginas sin duplicados, `active=true` 2, cursor de B o con otro filtro 400, B ve 1. Aut. |
| E065 | POST /reminders | N1 | `.../E065_alta_validacion_y_replay` | Sin clave 400; título vacío / fecha inválida 400; zona inexistente 422 (sin escritura); 201 (v1, activo, `frequency monthly`, `Location`); replay no duplica; otro título misma clave 409. Aut. |
| E066 | PATCH /reminders/{id} | N1 | `.../E066_modificacion_parcial_y_precondiciones` | 428; `"v9"` 412; B 404; título+activo (v2, `dueAt` y `timezone` intactos, ETag `"v2"`); `"v1"` obsoleto 412. Aut. |
| E067 | DELETE /reminders/{id} | N1 | `.../E067_eliminacion_idempotente_y_resto_intacto` | B 404; 204 sin cuerpo; repetir 204; PATCH sobre eliminado 404; no se lista y los demás quedan; inexistente 404. Aut. |
| E074 | GET /demo/bootstrap | N3 (composición real) | `cmd/server` `TestIntegracionE074E075DemoYVoz/E074_*` | 401 sin credencial y con sesión revocada (autorizador real contra DynamoDB simulado); con token `{enabled:false, scope:"sandbox"}` (demo deshabilitada por defecto) |
| E075 | POST /voice/parse | N3 (composición real) | `.../E075_*` | 401 sin credencial; "gasté 150 pesos en comida" -> `createMovement`, `parsedAmount "150.00"` cadena, `requiresConfirmation true`; "hola" -> `unknown` `"0.00"`; texto vacío, campo extra y JSON truncado 400 |

### 4.6 Catálogos, contenido y salud (E022-E023, E070-E073)

| ID | Método ruta | Nivel | Prueba concreta (caso) | Qué verifica |
|---|---|---|---|---|
| E070 | GET /help/faq | N1 (composición real) | `cmd/server` `.../E070_faq_ids_unicos_y_contenido`; `publicos_rechazan_metodos_de_escritura` | 10 entradas `faq-NN` únicas, 3 campos no vacíos; POST 405. Pública |
| E071 | GET /education/tips | N1 (composición real) | `.../E071_consejos_ids_unicos_y_contenido` | consejos `tip-NN` únicos con título y texto no vacíos. Pública |
| E072 | GET /health/live | N1 | `TestRouterSaludE072E073/E072_vivacidad_200_sin_credencial_ni_dependencias`, `.../E073_dependencia_caida_...` | 200 `{status:ok, service, timestamp RFC3339}` exacto, `no-store`, sin depender de dependencias, sigue 200 en apagado. Pública |
| E073 | GET /health/ready | N1 | `.../E073_sin_dependencias_registradas_503`, `.../E073_dependencia_sana_200`, `.../E073_dependencia_caida_503_sin_detalle_interno`, `.../E073_dependencia_lenta_503_por_timeout`, `.../E073_apagado_503_y_E072_sigue_200` | 503 sin evidencia de dependencias; 200 con dependencia sana; 503 `DEPENDENCY_UNAVAILABLE` sin filtrar nombres ni errores; timeout acotado (<1 s); apagado 503. Pública |

## 5. Recuento por nivel

Acreditados con prueba por endpoint (75 de 75 con el alcance de cada nivel). Reparto:

- N1 (router + servicio real + doble con estado): E001, E012, E013, E016-E019, E020, E021, E024-E051 (salvo los N2 indicados), E053, E054, E056-E058, E061, E062, E064-E069, E072, E073; con contenido estático real de `cmd/server`: E015, E022, E023, E070, E071.
- N2 (adaptador real en entorno de prueba): E052, E055 (modelo K-Means), E059, E060 (sellador AES-GCM), E063 (ReadAllWorker real) = 5.
- N3 (dependencia externa SIMULADA y declarada): E002-E011 y E014 (identidad: hasher Argon2id y emisor RS256 reales; almacén `tests/support/identitystore`, limitadores Redis `Cuotas`, correo capturado `Correo`, lease `Arrendador`; ResetWorker real en E005) = 11; E074, E075 (composición real de `cmd/server` con DynamoDB simulado para la sesión) = 2.
- N4: no se afirma para ninguno.

Alcance honesto de lo acreditado (ver §6): E014 prueba la SOLICITUD y sus efectos (perfil `DELETION_PENDING`, época, sesiones, control del trabajo), no la purga multi-ítem posterior; E005/E010 usan un correo en memoria (no SES) y E005/E006/E010/E011 los limitadores simulados (no Redis).

## 6. Pendientes y límites de la acreditación

Pendientes de integración por endpoint: ninguno (0).

Límites que NO se cierran con esta evidencia y quedan en otros niveles:

| Tema | Límite | Dónde está cubierto |
|---|---|---|
| Persistencia DynamoDB | Ningún doble prueba condiciones de DynamoDB reales (CAS, TransactWrite, TTL) | `tests/unit/dynamo` (adaptadores) y N4 histórica |
| Purga de cuenta (E014) | El doble programa el trabajo; el worker multi-ítem de purga y las lecturas posteriores no se ejecutan | `cmd/server/e014_purga_test.go`, `tests/unit/dynamo/e014_*` |
| SES / FCM / Redis | Correo capturado en memoria; limitadores y lease simulados; el backoff de reintento del worker de E005 no se aplica en el doble (sólo el estado PENDIENTE) | `internal/adapters/ses`, pruebas de adaptador, N4 |
| Concurrencia multi-nodo | Los CAS se verifican secuencialmente, no entre dos nodos | `tests/unit/dynamo`, tests de concurrencia existentes |
| `-race` | NOT_RUN (sin cgo/gcc) | CI |

Cobertura transversal ya existente (`cmd/server/matriz_endpoints_test.go`): contrato 75/62/13, 12 casos de credencial inválida x 62 operaciones protegidas, entrada inválida y fail-closed por operación (N3).

## 7. Hallazgos

Sin defectos funcionales reproducibles en código productivo. Observaciones (no modificadas):

1. 405 `METHOD_NOT_ALLOWED` del router responde `{"code","message"}` plano, sin sobre `{"error":{...,"traceId"}}` ni `traceId` (visto en `GET/POST /health/live`). El OpenAPI de E072/E073 no declara 405, por lo que no es incompatibilidad contractual; propuesta mínima si se desea uniformidad: emitir el sobre `ErrorEnvelope` en el 405 del router. Reproducción: `TestRouterSaludE072E073/metodo_no_permitido_405_con_Allow`.
2. E068/E012 (GET) no emiten `ETag` (el contrato sólo exige `Cache-Control`); el cliente usa `version` del cuerpo para `If-Match`. Coherente con el OpenAPI; sólo se documenta.
3. E033/E065 con título/nombre vacío responden 400 (forma) y no 422; E043 suma incompleta responde 422 `BUSINESS_RULE_VIOLATION`. Consistente con el reparto 400/422 documentado en los servicios.
4. El doble `libroMayor` preexistente no excluía el tombstone de E031 en los agregados; se corrigió el doble (los adaptadores reales sí lo excluyen), sin tocar código productivo.
5. E007 responde 200 (no 202) con `{status:"accepted",requestId}`, igual que E006 y E011; coincide con el comentario del handler ("Contrato: 200 Accepted"). Los códigos de validación difieren por endpoint (E006 contraseña corta 422; E011 token corto 400; E014 frase errónea 422): se verificaron tal cual los emite el código vigente.
6. E009 responde 404 con código `RESOURCE_NOT_FOUND`, mientras el resto de la API usa `NOT_FOUND`. Es el comportamiento vigente del handler; sólo se documenta (no se modifica código productivo).

## 8. Ejecución (resultado real)

Entorno: Windows, Go local, sin Docker/WSL/AWS/red. Fecha 2026-12-02.

| Comando | Resultado |
|---|---|
| `gofmt -l cmd tests internal pkg` | sin salida (limpio) |
| `go vet ./cmd/... ./tests/...` | sin hallazgos |
| `go test -count=1 ./tests/integration/... ./cmd/... ./tests/support/... ./tests/unit/transport/... ./tests/security/...` | PASS en todos los paquetes con pruebas |
| `go test -count=1 -v ./tests/integration/ -run TestRouter` | 125 PASS (pruebas + subpruebas), 0 FAIL, 0 SKIP |
| `go test -count=1 -v ./cmd/server -run TestIntegracion` | 15 PASS, 0 FAIL, 0 SKIP |
| `go test -race ...` | NOT_RUN: `-race` exige cgo y no hay `gcc` en este equipo (CI ejecuta `go test -race ./tests/integration/...`) |
| Sensibilidad (mutación puntual por `-overlay`, árbol intacto, ronda anterior) | `FormatETag` alterado -> 6 pruebas FALLAN; sin overlay PASS |

Total nuevo: 140 casos PASS (125 + 15), 0 FAIL, 0 N/A, 0 endpoints pendientes.

`INTEGRACION_ENDPOINTS_ACREDITADOS=75/75` (N1/N2/N3 en entorno de prueba; ninguno implica DynamoDB productivo, SES/Redis reales ni despliegue).
