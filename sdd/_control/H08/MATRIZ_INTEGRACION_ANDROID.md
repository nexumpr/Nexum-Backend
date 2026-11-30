# Matriz de integración Android — 75 operaciones

**Generado automáticamente** por `herramientas/generar_matriz_android.py` desde `sdd/03-endpoints/openapi/nexum-api-v1.yaml` (fuente autoritativa). **No editar a mano.**

| Campo | Valor |
|---|---|
| Operaciones | **75** (E001–E075, sin duplicados) |
| Autenticación | **62 Bearer** · **13 públicas** |
| Métodos | DELETE 7 · GET 36 · PATCH 8 · POST 21 · PUT 3 |
| Paginación | 20 operaciones con cursor/limit |
| Idempotencia | 9 operaciones con `Idempotency-Key` |
| ETag/If-Match | 8 operaciones |
| Estado | Producción `v0.22.1+eb77efa67bcf`; certificación **74/75** (E015 `CONTENT_MISMATCH`) |

> **Regla de lectura:** `ESTADO` es el estado de despliegue/certificación según la memoria versionada; no implica que la app Android haya sido aceptada. Los importes se muestran como string decimal y el servidor los persiste en centavos `int64`.

## 1. Tabla de operaciones

| E-ID | Método | Ruta | Auth | Request (requeridos) | Response (clave) | Errores | Paginación | Idempotencia | ETag | Estado | Observaciones Android |
|---|---|---|---|---|---|---|---|---|---|---|---|
| E001 | POST | /api/v1/auth/register | Pública | body: name*:string, email*:string, password*:string, income*:RegisterIncomeInput, recurringExpenses*:array<RegisterRecurringExpenseInput>, privacy*:RegisterPrivacyInput, client:RegisterClientInput | 201: user*:RegisterUser, income*:RegisterIncome, recurringPayments*:array<RegisterRecurringPayment>, consent*:RegisterConsent, onboarding*:RegisterOnboarding | 400, 401, 409, 422, 429, 500, 503 | — | Sí | No | DEPLOYED | Pública: no enviar Authorization; Idempotency-Key obligatoria; reintentar con el mismo cuerpo |
| E002 | POST | /api/v1/auth/login | Pública | body: email*:string, password*:string, deviceId:string, deviceName:string, platform:enum[android] | 200: accessToken*:string, refreshToken*:string, tokenType*:enum[Bearer], expiresIn*:enum[900], sessionId*:string, session*:LoginSession, user*:LoginUser, onboarding*:LoginOnboarding | 400, 401, 409, 422, 429, 500, 503 | — | No | No | DEPLOYED | Pública: no enviar Authorization |
| E003 | POST | /api/v1/auth/refresh | Pública | body: refreshToken*:string, deviceId:string | 200: accessToken*:string, refreshToken*:string, tokenType*:enum[Bearer], expiresIn*:integer, sessionId*:string, session:object | 400, 401, 409, 422, 429, 500, 503 | — | No | No | DEPLOYED | Pública: no enviar Authorization |
| E004 | POST | /api/v1/auth/logout | Bearer | — | 204: (sin cuerpo) | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; 204 sin cuerpo: no parsear JSON |
| E005 | POST | /api/v1/auth/password/forgot | Pública | body: email*:string | 202: status*:enum[accepted], requestId*:string | 400, 409, 413, 422, 429, 500, 503 | — | No | No | DEPLOYED | Pública: no enviar Authorization; 202 asíncrono: no asumir efecto inmediato; SES: 202 no prueba recepción en buzón |
| E006 | POST | /api/v1/auth/password/reset | Pública | body: token*:string, newPassword*:string | 200: status*:enum[accepted], requestId*:string | 400, 409, 422, 429, 500, 503 | — | No | No | DEPLOYED | Pública: no enviar Authorization |
| E007 | POST | /api/v1/auth/password/change | Bearer | body: currentPassword*:string, newPassword*:string | 200: status*:enum[accepted], requestId*:string | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login |
| E008 | GET | /api/v1/auth/sessions | Bearer | — | 200: items*:array<Session>, nextCursor:string | 400, 401, 403, 404, 429, 500, 503 | cursor+limit | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; cursor opaco; reenviar nextCursor |
| E009 | DELETE | /api/v1/auth/sessions/{sessionId} | Bearer | path: sessionId | 204: (sin cuerpo) | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; 204 sin cuerpo: no parsear JSON |
| E010 | POST | /api/v1/auth/email-verification/request | Bearer | — | 202: status*:enum[accepted], requestId*:string | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; 202 asíncrono: no asumir efecto inmediato; SES: 202 no prueba recepción en buzón |
| E011 | POST | /api/v1/auth/email-verification/confirm | Pública | body: token*:string | 200: status*:enum[accepted], requestId*:string | 400, 409, 422, 429, 500, 503 | — | No | No | DEPLOYED | Pública: no enviar Authorization |
| E012 | GET | /api/v1/users/me | Bearer | — | 200: id*:string, email*:string, displayName*:string, emailVerified*:boolean, createdAt*:string, version*:integer | 400, 401, 403, 404, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login |
| E013 | PATCH | /api/v1/users/me | Bearer | body: displayName:string | 200: id*:string, email*:string, displayName*:string, emailVerified*:boolean, createdAt*:string, version*:integer | 400, 401, 403, 404, 409, 412, 422, 428, 429, 500, 503 | — | No | Sí | DEPLOYED | Bearer; 401 -> renovar E003 o login; If-Match obligatorio; manejar 428/412 |
| E014 | DELETE | /api/v1/users/me | Bearer | body: confirmation*:enum[DELETE_MY_ACCOUNT], currentPassword*:string | 202: requestId*:string, status*:enum[scheduled], requestedAt*:string, sessionsRevoked*:boolean, deletionRequestId:string | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; 202 asíncrono: no asumir efecto inmediato; borrado: 202 y purga asíncrona; sesión revocada de inmediato |
| E015 | GET | /api/v1/privacy/notices/current | Pública | — | 200: version*:string, effectiveAt*:string, text*:string, url*:string, content:string, requiresAcceptance:boolean | 400, 429, 500, 503 | — | No | No | DEPLOYED / CONTENT_MISMATCH | Pública: no enviar Authorization; aviso v2 no conforme; no tratar como definitivo |
| E016 | GET | /api/v1/users/me/consents | Bearer | — | 200: items*:array<Consent>, nextCursor:string | 400, 401, 403, 404, 429, 500, 503 | cursor+limit | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; cursor opaco; reenviar nextCursor |
| E017 | POST | /api/v1/users/me/consents | Bearer | body: noticeVersion*:string, purpose*:enum[privacyNotice\|notifications\|analytics], granted*:boolean | 201: id*:string, noticeVersion*:string, purpose*:enum[privacyNotice\|notifications\|analytics], granted*:boolean, recordedAt*:string | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login |
| E018 | GET | /api/v1/users/me/onboarding | Bearer | — | 200: completedSteps*:array<string>, done*:boolean, version*:integer, microphone:boolean, notifications:boolean, configured:boolean, completedAt:['string', 'null'] | 400, 401, 403, 404, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login |
| E019 | PATCH | /api/v1/users/me/onboarding | Bearer | body: completedSteps*:array<string>, microphone:boolean, notifications:boolean, configured:boolean | 200: completedSteps*:array<string>, done*:boolean, version*:integer, microphone:boolean, notifications:boolean, configured:boolean, completedAt:['string', 'null'] | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login |
| E020 | GET | /api/v1/users/me/export | Bearer | — | 200: profile*:UserProfile, exportedAt*:string, movements*:array<Movement>, goals*:array<Goal>, consents*:array<Consent>, income:union, recurringPayments:array<RecurringPayment>, contributions:array<Contribution> | 400, 401, 403, 404, 429, 500, 503 | cursor+limit | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; cursor opaco; reenviar nextCursor; importes string decimal, nunca float |
| E021 | GET | /api/v1/bootstrap | Bearer | — | 200: profile*:UserProfile, financialSummary*:FinancialSummary, catalogVersion*:string | 400, 401, 403, 404, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login |
| E022 | GET | /api/v1/catalogs/categories | Pública | — | 200: items*:array<Category>, nextCursor:string | 400, 429, 500, 503 | nextCursor (sin parámetro) | No | No | DEPLOYED | Pública: no enviar Authorization; nextCursor puede ser null; no hay parámetro cursor |
| E023 | GET | /api/v1/catalogs/frequencies | Pública | — | 200: items*:array<Frequency>, nextCursor:string | 400, 429, 500, 503 | nextCursor (sin parámetro) | No | No | DEPLOYED | Pública: no enviar Authorization; nextCursor puede ser null; no hay parámetro cursor |
| E024 | GET | /api/v1/income | Bearer | — | 200: amount*:string, currency*:enum[MXN], frequency*:enum[weekly\|fortnightly\|monthly\|bimonthly\|quarterly\|semiannual], version*:integer | 400, 401, 403, 404, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login |
| E025 | PUT | /api/v1/income | Bearer | body: amount*:string, currency*:enum[MXN], frequency*:enum[weekly\|fortnightly\|monthly\|bimonthly\|quarterly\|semiannual] | 200: amount*:string, currency*:enum[MXN], frequency*:enum[weekly\|fortnightly\|monthly\|bimonthly\|quarterly\|semiannual], version*:integer | 400, 401, 403, 404, 409, 412, 422, 428, 429, 500, 503 | — | No | Sí | DEPLOYED | Bearer; 401 -> renovar E003 o login; If-Match obligatorio; manejar 428/412 |
| E026 | GET | /api/v1/financial-summary | Bearer | — | 200: period*:string, currency*:enum[MXN], income*:string, expenses*:string, savings*:string, net*:string, asOf*:string | 400, 401, 403, 404, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login |
| E027 | GET | /api/v1/movements | Bearer | — | 200: items*:array<Movement>, nextCursor:string | 400, 401, 403, 404, 429, 500, 503 | cursor+limit | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; cursor opaco; reenviar nextCursor |
| E028 | POST | /api/v1/movements | Bearer | body: type*:enum[income\|expense\|saving], amount*:string, currency*:enum[MXN], categoryId*:string, description*:string, occurredAt*:string | 201: id*:string, type*:enum[income\|expense\|saving], amount*:string, currency*:enum[MXN], categoryId*:string, description*:string, occurredAt*:string, version*:integer | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | Sí | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; Idempotency-Key obligatoria; reintentar con el mismo cuerpo |
| E029 | GET | /api/v1/movements/{movementId} | Bearer | path: movementId | 200: id*:string, type*:enum[income\|expense\|saving], amount*:string, currency*:enum[MXN], categoryId*:string, description*:string, occurredAt*:string, version*:integer | 400, 401, 403, 404, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login |
| E030 | PATCH | /api/v1/movements/{movementId} | Bearer | body: categoryId:string, description:string, occurredAt:string; path: movementId | 200: id*:string, type*:enum[income\|expense\|saving], amount*:string, currency*:enum[MXN], categoryId*:string, description*:string, occurredAt*:string, version*:integer | 400, 401, 403, 404, 409, 412, 422, 428, 429, 500, 503 | — | No | Sí | DEPLOYED | Bearer; 401 -> renovar E003 o login; If-Match obligatorio; manejar 428/412 |
| E031 | DELETE | /api/v1/movements/{movementId} | Bearer | path: movementId | 204: (sin cuerpo) | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; 204 sin cuerpo: no parsear JSON |
| E032 | GET | /api/v1/recurring-payments | Bearer | — | 200: items*:array<RecurringPayment>, nextCursor:string | 400, 401, 403, 404, 429, 500, 503 | cursor+limit | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; cursor opaco; reenviar nextCursor |
| E033 | POST | /api/v1/recurring-payments | Bearer | body: name*:string, amount*:string, currency*:enum[MXN], frequency*:enum[weekly\|fortnightly\|monthly\|bimonthly\|quarterly\|semiannual], nextDueDate*:string, type*:enum[income\|expense\|saving], startDate*:string, dueDay:['integer', 'null'] | 201: id*:string, name*:string, amount*:string, currency*:enum[MXN], frequency*:enum[weekly\|fortnightly\|monthly\|bimonthly\|quarterly\|semiannual], nextDueDate*:string, active*:boolean, version*:integer | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | Sí | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; Idempotency-Key obligatoria; reintentar con el mismo cuerpo |
| E034 | GET | /api/v1/recurring-payments/{recurringPaymentId} | Bearer | path: recurringPaymentId | 200: id*:string, name*:string, amount*:string, currency*:enum[MXN], frequency*:enum[weekly\|fortnightly\|monthly\|bimonthly\|quarterly\|semiannual], nextDueDate*:string, active*:boolean, version*:integer | 400, 401, 403, 404, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login |
| E035 | PATCH | /api/v1/recurring-payments/{recurringPaymentId} | Bearer | body: name:string, amount:string, active:boolean, nextDueDate:string, type:enum[income\|expense\|saving], startDate:string, dueDay:['integer', 'null']; path: recurringPaymentId | 200: id*:string, name*:string, amount*:string, currency*:enum[MXN], frequency*:enum[weekly\|fortnightly\|monthly\|bimonthly\|quarterly\|semiannual], nextDueDate*:string, active*:boolean, version*:integer | 400, 401, 403, 404, 409, 412, 422, 428, 429, 500, 503 | — | No | Sí | DEPLOYED | Bearer; 401 -> renovar E003 o login; If-Match obligatorio; manejar 428/412 |
| E036 | DELETE | /api/v1/recurring-payments/{recurringPaymentId} | Bearer | path: recurringPaymentId | 204: (sin cuerpo) | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; 204 sin cuerpo: no parsear JSON |
| E037 | POST | /api/v1/recurring-payments/{recurringPaymentId}/payments | Bearer | body: paidAt*:string, amount*:string, currency*:enum[MXN]; path: recurringPaymentId | 200: id*:string, type*:enum[income\|expense\|saving], amount*:string, currency*:enum[MXN], categoryId*:string, description*:string, occurredAt*:string, version*:integer | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | Sí | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; Idempotency-Key obligatoria; reintentar con el mismo cuerpo |
| E038 | GET | /api/v1/goals | Bearer | — | 200: items*:array<Goal>, nextCursor:string, totals:object | 400, 401, 403, 404, 429, 500, 503 | cursor+limit | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; cursor opaco; reenviar nextCursor |
| E039 | POST | /api/v1/goals | Bearer | body: name*:string, targetAmount*:string, currency*:enum[MXN], targetDate*:string, initialSavedAmount:string | 201: id*:string, name*:string, targetAmount*:string, savedAmount*:string, currency*:enum[MXN], targetDate*:string, status*:enum[active\|achieved\|archived], version*:integer | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | Sí | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; Idempotency-Key obligatoria; reintentar con el mismo cuerpo |
| E040 | GET | /api/v1/goals/{goalId} | Bearer | path: goalId | 200: id*:string, name*:string, targetAmount*:string, savedAmount*:string, currency*:enum[MXN], targetDate*:string, status*:enum[active\|achieved\|archived], version*:integer | 400, 401, 403, 404, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login |
| E041 | PATCH | /api/v1/goals/{goalId} | Bearer | body: name:string, targetAmount:string, targetDate:string, status:enum[active\|achieved\|archived]; path: goalId | 200: id*:string, name*:string, targetAmount*:string, savedAmount*:string, currency*:enum[MXN], targetDate*:string, status*:enum[active\|achieved\|archived], version*:integer | 400, 401, 403, 404, 409, 412, 422, 428, 429, 500, 503 | — | No | Sí | DEPLOYED | Bearer; 401 -> renovar E003 o login; If-Match obligatorio; manejar 428/412 |
| E042 | DELETE | /api/v1/goals/{goalId} | Bearer | path: goalId | 204: (sin cuerpo) | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; 204 sin cuerpo: no parsear JSON |
| E043 | POST | /api/v1/goal-contributions/preview | Bearer | body: amount*:string, currency*:enum[MXN], allocations*:array<GoalAllocation> | 200: amount*:string, currency*:enum[MXN], allocations*:array<GoalAllocation>, remaining*:string, canCommit*:boolean | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login |
| E044 | POST | /api/v1/goal-contributions | Bearer | body: amount*:string, currency*:enum[MXN], allocations*:array<GoalAllocation>, occurredAt*:string | 201: id*:string, amount*:string, currency*:enum[MXN], allocations*:array<GoalAllocation>, occurredAt*:string, status*:enum[active\|reversed], version*:integer | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | Sí | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; Idempotency-Key obligatoria; reintentar con el mismo cuerpo |
| E045 | GET | /api/v1/goal-contributions | Bearer | — | 200: items*:array<Contribution>, nextCursor:string | 400, 401, 403, 404, 429, 500, 503 | cursor+limit | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; cursor opaco; reenviar nextCursor |
| E046 | GET | /api/v1/goal-contributions/{contributionId} | Bearer | path: contributionId | 200: id*:string, amount*:string, currency*:enum[MXN], allocations*:array<GoalAllocation>, occurredAt*:string, status*:enum[active\|reversed], version*:integer | 400, 401, 403, 404, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login |
| E047 | POST | /api/v1/goal-contributions/{contributionId}/reverse | Bearer | body: reason*:string; path: contributionId | 200: id*:string, amount*:string, currency*:enum[MXN], allocations*:array<GoalAllocation>, occurredAt*:string, status*:enum[active\|reversed], version*:integer | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | Sí | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; Idempotency-Key obligatoria; reintentar con el mismo cuerpo |
| E048 | GET | /api/v1/budgets | Bearer | — | 200: items*:array<Budget>, nextCursor:string | 400, 401, 403, 404, 429, 500, 503 | cursor+limit | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; cursor opaco; reenviar nextCursor |
| E049 | PUT | /api/v1/budgets | Bearer | body: period*:string, currency*:enum[MXN], budgets*:array<object> | 200: items*:array<Budget>, nextCursor:string | 400, 401, 403, 404, 409, 412, 422, 428, 429, 500, 503 | nextCursor (sin parámetro) | No | Sí | DEPLOYED | Bearer; 401 -> renovar E003 o login; If-Match obligatorio; manejar 428/412; nextCursor puede ser null; no hay parámetro cursor |
| E050 | GET | /api/v1/budgets/usage | Bearer | — | 200: items*:array<BudgetUsage>, nextCursor:string | 400, 401, 403, 404, 429, 500, 503 | nextCursor (sin parámetro) | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; nextCursor puede ser null; no hay parámetro cursor |
| E051 | GET | /api/v1/dashboard | Bearer | — | 200: period*:string, summary*:FinancialSummary, goals*:array<Goal>, latestMovements*:array<Movement>, asOf*:string | 400, 401, 403, 404, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login |
| E052 | GET | /api/v1/analytics/insights | Bearer | — | 200: items*:array<Insight>, enoughData*:boolean, minimumSamples*:integer, nextCursor:string | 400, 401, 403, 404, 429, 500, 503 | nextCursor (sin parámetro) | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; nextCursor puede ser null; no hay parámetro cursor |
| E053 | GET | /api/v1/analytics/categories | Bearer | — | 200: items*:array<CategoryAnalytic>, nextCursor:string | 400, 401, 403, 404, 429, 500, 503 | nextCursor (sin parámetro) | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; nextCursor puede ser null; no hay parámetro cursor |
| E054 | GET | /api/v1/analytics/spending-patterns | Bearer | — | 200: items*:array<SpendingPattern>, nextCursor:string | 400, 401, 403, 404, 429, 500, 503 | nextCursor (sin parámetro) | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; nextCursor puede ser null; no hay parámetro cursor |
| E055 | GET | /api/v1/analytics/recommendations | Bearer | — | 200: items*:array<Recommendation>, hasEnoughData*:boolean, nextCursor:string | 400, 401, 403, 404, 429, 500, 503 | nextCursor (sin parámetro) | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; nextCursor puede ser null; no hay parámetro cursor; hasEnoughData=false + items=[] = historial insuficiente |
| E056 | GET | /api/v1/analytics/savings-streak | Bearer | — | 200: days*:integer, timezone*:string, asOfDate*:string | 400, 401, 403, 404, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login |
| E057 | GET | /api/v1/notification-preferences | Bearer | — | 200: pushEnabled*:boolean, emailEnabled*:boolean, reminderEnabled*:boolean, version*:integer, budgetAlerts:boolean, goalUpdates:boolean, recurringReminders:boolean, streakReminders:boolean | 400, 401, 403, 404, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login |
| E058 | PUT | /api/v1/notification-preferences | Bearer | body: pushEnabled*:boolean, emailEnabled*:boolean, reminderEnabled*:boolean, budgetAlerts:boolean, goalUpdates:boolean, recurringReminders:boolean, streakReminders:boolean, quietHours:['object', 'null'] | 200: pushEnabled*:boolean, emailEnabled*:boolean, reminderEnabled*:boolean, version*:integer, budgetAlerts:boolean, goalUpdates:boolean, recurringReminders:boolean, streakReminders:boolean | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login |
| E059 | POST | /api/v1/devices/push-tokens | Bearer | body: provider*:enum[fcm], token*:string, deviceLabel*:string | 201: id*:string, provider*:enum[fcm], deviceLabel*:string, registeredAt*:string | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | Sí | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; Idempotency-Key obligatoria; reintentar con el mismo cuerpo |
| E060 | DELETE | /api/v1/devices/push-tokens/{deviceRegistrationId} | Bearer | path: deviceRegistrationId | 204: (sin cuerpo) | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; 204 sin cuerpo: no parsear JSON |
| E061 | GET | /api/v1/notifications | Bearer | — | 200: items*:array<Notification>, unreadCount*:integer, nextCursor:string | 400, 401, 403, 404, 429, 500, 503 | cursor+limit | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; cursor opaco; reenviar nextCursor |
| E062 | PATCH | /api/v1/notifications/{notificationId}/read | Bearer | path: notificationId | 200: id*:string, title*:string, message*:string, isRead*:boolean, createdAt*:string, unreadCount:integer | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login |
| E063 | POST | /api/v1/notifications/read-all | Bearer | — | 202: status*:enum[accepted], requestId*:string | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; 202 asíncrono: no asumir efecto inmediato; 202: consultar unreadCount; no asumir lectura inmediata |
| E064 | GET | /api/v1/reminders | Bearer | — | 200: items*:array<Reminder>, nextCursor:string | 400, 401, 403, 404, 429, 500, 503 | cursor+limit | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; cursor opaco; reenviar nextCursor |
| E065 | POST | /api/v1/reminders | Bearer | body: title*:string, dueAt*:string, timezone*:string, frequency:enum[daily\|weekly\|monthly] | 201: id*:string, title*:string, dueAt*:string, timezone*:string, active*:boolean, version*:integer, frequency:enum[daily\|weekly\|monthly\|None] | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | Sí | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; Idempotency-Key obligatoria; reintentar con el mismo cuerpo |
| E066 | PATCH | /api/v1/reminders/{reminderId} | Bearer | body: title:string, dueAt:string, active:boolean, frequency:enum[daily\|weekly\|monthly\|None]; path: reminderId | 200: id*:string, title*:string, dueAt*:string, timezone*:string, active*:boolean, version*:integer, frequency:enum[daily\|weekly\|monthly\|None] | 400, 401, 403, 404, 409, 412, 422, 428, 429, 500, 503 | — | No | Sí | DEPLOYED | Bearer; 401 -> renovar E003 o login; If-Match obligatorio; manejar 428/412 |
| E067 | DELETE | /api/v1/reminders/{reminderId} | Bearer | path: reminderId | 204: (sin cuerpo) | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; 204 sin cuerpo: no parsear JSON |
| E068 | GET | /api/v1/users/me/preferences | Bearer | — | 200: locale*:enum[es-MX\|en-US], timezone*:string, version*:integer, timeZone:string | 400, 401, 403, 404, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login |
| E069 | PATCH | /api/v1/users/me/preferences | Bearer | body: locale:enum[es-MX\|en-US], timezone:string, timeZone:string | 200: locale*:enum[es-MX\|en-US], timezone*:string, version*:integer, timeZone:string | 400, 401, 403, 404, 409, 412, 422, 428, 429, 500, 503 | — | No | Sí | DEPLOYED | Bearer; 401 -> renovar E003 o login; If-Match obligatorio; manejar 428/412 |
| E070 | GET | /api/v1/help/faq | Pública | — | 200: items*:array<Faq>, nextCursor:string | 400, 429, 500, 503 | nextCursor (sin parámetro) | No | No | DEPLOYED | Pública: no enviar Authorization; nextCursor puede ser null; no hay parámetro cursor |
| E071 | GET | /api/v1/education/tips | Pública | — | 200: items*:array<Tip>, nextCursor:string | 400, 429, 500, 503 | nextCursor (sin parámetro) | No | No | DEPLOYED | Pública: no enviar Authorization; nextCursor puede ser null; no hay parámetro cursor |
| E072 | GET | /api/v1/health/live | Pública | — | 200: status*:enum[ok\|degraded], service*:string, timestamp*:string | 500, 503 | — | No | No | DEPLOYED | Pública: no enviar Authorization |
| E073 | GET | /api/v1/health/ready | Pública | — | 200: status*:enum[ok\|degraded], service*:string, timestamp*:string | 500, 503 | — | No | No | DEPLOYED | Pública: no enviar Authorization |
| E074 | GET | /api/v1/demo/bootstrap | Bearer | — | 200: enabled*:boolean, scope*:enum[sandbox] | 400, 401, 403, 404, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; scope=sandbox es literal del demo; NO es SES Sandbox |
| E075 | POST | /api/v1/voice/parse | Bearer | body: text*:string, locale*:enum[es-MX] | 200: intent*:enum[createMovement\|unknown], requiresConfirmation*:boolean, parsedAmount*:string, currency*:enum[MXN] | 400, 401, 403, 404, 409, 422, 429, 500, 503 | — | No | No | DEPLOYED | Bearer; 401 -> renovar E003 o login; solo texto es-MX; no envía audio ni crea movimientos |

## 2. Autenticación, refresh y revocación

- **Bearer obligatorio** salvo las operaciones marcadas `Pública`. El token va en `Authorization: Bearer <accessToken>`; no se envía en query string.
- **Login (E002)** devuelve `accessToken`, `refreshToken`, `tokenType=Bearer`, `expiresIn=900` y `session.id` (alias exacto de `sessionId`). El access token vive 15 minutos.
- **Refresh (E003)** rota el refresh token en una transacción atómica. Reglas Android:
  1. Guardar el refresh **nuevo** y descartar el anterior; el anterior queda consumido.
  2. Un `409` significa replay de un token ya consumido: la familia se revoca. No reintentar con el token viejo; forzar login.
  3. Un `401` en refresh significa token inválido/expirado/revocado o sesión incoherente: borrar credenciales locales y volver a login.
- **Logout (E004)** responde `204` sin cuerpo y revoca la sesión en DynamoDB; el access token deja de servir aunque no haya expirado. Un segundo logout con el mismo token devuelve `401`.
- **Cambio de contraseña (E007)** incrementa la época de sesión y revoca todos los tokens anteriores (incluida la sesión actual). **Restablecimiento (E006)** hace lo mismo.
- **No hay modo invitado** ni endpoints que acepten identidad declarada por el cliente.

## 3. Montos: string decimal, nunca float

- Todos los importes viajan como **string decimal** (`"123.45"`), no como número JSON. El servidor los convierte a **centavos `int64`** y rechaza floats crudos.
- Android debe usar `BigDecimal`/enteros de centavos para sumar, restar y comparar. Nunca `double`/`float` para dinero.
- Moneda: `MXN`; los importes llevan dos decimales. Un `0.00` puede ser rechazado por reglas de negocio (p. ej. E025) con `422`.
- Previews (E043) y cálculos (E026/E050/E051) son del servidor: no recalcular saldos en el cliente ni confiar en totales locales.

## 4. Fechas, horas y zonas IANA

- Timestamps de contrato: **RFC3339 UTC** con sufijo `Z` (p. ej. `2026-11-30T18:04:05Z`).
- Fechas sin hora: `YYYY-MM-DD`; periodos: `YYYY-MM`.
- Zonas horarias: **IANA** (`America/Mexico_City`, `America/New_York`). No enviar offsets sueltos ni abreviaturas (`CST`).
- La racha de ahorro (E056) y los recordatorios (E064–E067) resuelven la zona en servidor; si la zona es inválida, el servidor responde `422` o usa el fallback declarado.
- Para mostrar “hoy”, usar la zona IANA del usuario, no la zona del dispositivo sin validar.

## 5. Códigos HTTP por familia

| Familia | Uso en Nexum |
|---|---|
| `200 OK` | Lectura o mutación con cuerpo. |
| `201 Created` | Alta de recurso (E001, E017, E028, E033, E039, E044). |
| `202 Accepted` | Trabajo asíncrono (E005, E010, E014, E063): **no** implica efecto inmediato. |
| `204 No Content` | Éxito sin cuerpo (E004, E009, E031, E036, E042). No parsear JSON. |
| `400 INVALID_REQUEST` | JSON malformado, campo desconocido, tipo incorrecto, query no permitida. |
| `401 UNAUTHORIZED` | Token ausente/inválido/expirado o sesión revocada. Renovar o login. |
| `403 FORBIDDEN` | Prohibición explícita; no reintentar. |
| `404 NOT_FOUND` | Recurso inexistente o ajeno (no enumerable). |
| `409 CONFLICT` | Idempotencia con payload distinto, replay de refresh o conflicto de estado. |
| `412 PRECONDITION_FAILED` | `If-Match` obsoleto. Releer recurso y reintentar. |
| `422 BUSINESS_RULE_VIOLATION` | Regla de negocio/válido sintácticamente pero no permitido. |
| `428 PRECONDITION_REQUIRED` | Falta `If-Match` en escritura que lo exige. |
| `429 RATE_LIMITED` | Cuota; respetar `Retry-After`. |
| `500 INTERNAL_ERROR` | Error del servidor; no reintentar en bucle. |
| `503 DEPENDENCY_UNAVAILABLE` | Dependencia caída o fail-closed; reintentar con backoff. |

## 6. Reintentos seguros

| Operación | ¿Reintento seguro? | Regla |
|---|---|---|
| `GET`/`HEAD` | Sí | Backoff exponencial + jitter; respetar `429`/`503`. |
| `POST` con `Idempotency-Key` | Sí, con la **misma** clave y el **mismo** cuerpo | Si el cuerpo cambia, el servidor responde `409`. |
| `POST` sin `Idempotency-Key` | No | No existe en operaciones de negocio; no inventar la cabecera. |
| `PUT`/`PATCH` con `If-Match` | Sí, releyendo ETag si `412` | No reutilizar un ETag obsoleto. |
| `DELETE` | Sí, es idempotente por diseño | `204` repetido es éxito; `404` puede ser éxito lógico. |
| Refresh (E003) | **No** con el token consumido | Replay `409` revoca la familia; usar el token nuevo o login. |
| Login/registro | Solo con la misma `Idempotency-Key` | Un `429` exige espera; no paralelizar. |

## 7. Campos opcionales, nullable y estados vacíos

- Los campos no listados como requeridos en `Request (requeridos)` son **opcionales**. `null` solo se envía cuando el contrato lo declare; si no, omitir el campo.
- En respuestas, `items: []` es una lista vacía válida, no un error. `nextCursor` ausente significa fin de página; no inventar un cursor.
- **E055**: `hasEnoughData=false` + `items=[]` = historial insuficiente (menos de 12 movimientos o menos de 2 categorías). `hasEnoughData=true` + `items=[]` = hay datos pero ningún grupo superó el mínimo; no mostrar “sin datos”.
- **E020/E027/E032/E038/E045/E048/E061/E064**: lista vacía = cuenta sin elementos; mostrar estado vacío, no error.
- **E074**: `enabled` es el interruptor `NEXUM_DEMO_ENABLED` (default `false`); `scope` es siempre `sandbox` y **no** significa SES Sandbox. Ver `ANDROID_ESTADOS_VACIOS.md`.

## 8. Semántica E074 y E055 (resumen)

### E074 — `GET /api/v1/demo/bootstrap`

- Requiere Bearer. Respuesta `200 {"enabled": <bool>, "scope": "sandbox"}`; `Cache-Control: private, no-store`.
- `scope="sandbox"` es un **literal del modo demostración**, no un entorno AWS ni SES. No confundir con el sandbox de SES ni con un entorno de staging.
- `enabled=false` (default) significa que la app no debe cargar datos de demostración. `enabled=true` solo si el servidor fue configurado explícitamente para demo.
- El GET no escribe datos, no toca DynamoDB y no devuelve PII. Un método distinto de GET devuelve `400 INVALID_REQUEST`.

### E055 — `GET /api/v1/analytics/recommendations`

- Ventana por defecto: 90 días; `period=YYYY-MM` la acota al mes.
- `hasEnoughData=false` si hay menos de 12 movimientos útiles, menos de 2 categorías o el modelo no tiene estructura. Respuesta `200` con `items=[]`.
- Con datos suficientes, cada ítem incluye `id`, `title`, `reason`, `disclaimer` y `modelVersion`; no hay recomendaciones inventadas ni asesoría financiera profesional.
- Android debe mostrar el `disclaimer` y no ocultar `modelVersion`.

## 9. Trazabilidad

- Fuente: `sdd/03-endpoints/openapi/nexum-api-v1.yaml`.
- Generador: `herramientas/generar_matriz_android.py`.
- Prueba: `herramientas/tests/test_generar_matriz_android.py` (falla si no hay 75 operaciones o falta E001–E075).
- Certificación funcional: `sdd/_control/H08/MATRIZ_CERTIFICACION_75_FINAL.md`; 74/75 PASS, E015 `CONTENT_MISMATCH`.
- Esta matriz no declara aceptación Android, pentest ni certificación formal.
