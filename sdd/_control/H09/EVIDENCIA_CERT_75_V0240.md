# Evidencia de certificación 75/75 sobre v0.24.0 (2026-12-01)

Release certificada: `v0.24.0+2736ad7c91ad` (ASG LT30, bundle de secretos v5). Origen: `https://d2lpmqy5w6x9es.cloudfront.net`.
Cuentas sintéticas A/B nuevas (alias de un buzón de pruebas del administrador); sin cuentas reales ni de Android. Credenciales en DPAPI (no versionadas, no impresas).
Resultados por escenario (sin datos sensibles): `CERT_75_V0240_RESULTADOS.json`. Ningún PASS se hereda de releases anteriores: todo se ejecutó el 2026-12-01 sobre esta release (fase1b → fase11, reanudaciones del mismo harness).

## Resultado

| Estado | Cantidad |
|---|---|
| PASS | 74 |
| BLOCKED_EXTERNAL | 1 (E014, solo la comprobación `PURGED verificado`) |
| FAIL / CONTRACT_MISMATCH / CONTENT_MISMATCH | 0 |

**E014: HTTP PASS (202, `sessionsRevoked=true`, login 401, access 401). PURGED verificado fuera del harness** (el harness lo comprueba en la misma llamada, antes de que el worker actúe, y exige un `requestId` imposible de conocer de antemano). No se modificó el certificador para forzar un PASS. Atestación humana: el administrador atestiguó en el chat (2026-12-01) el PURGED de A con la evidencia de la sección Q21 (requestId `998763e1-0fe7-4b99-a6dc-f295b0e2fb67`). Estado consolidado: **75/75 con E014 cerrado por verificación externa atestada** (harness: 74 PASS + 1 BLOCKED_EXTERNAL; **RC≠0**, no es un RC=0 puro).

## E015 (aviso v3)

SHA-256 completo del `content` servido = embebido = aprobado: `5799dc9d59a89411a217d7ef500f47fc360b18310d214d81bb8f4ef3982aab73` (15 684 bytes UTF-8 / 15 445 caracteres; sin CR). `effectiveAt=2026-12-01T15:00:00Z`. Versión `2026-11-v3`. La discrepancia señalada (prefijo `c9986037…`) no se reproduce: no es el hash del campo `content`; el hash del cuerpo JSON completo es otro valor y no representa el aviso.

## Correos (SES)

Cuentas A/B por alias. Los tres envíos de las 17:03Z no registraron `Delivery`; la nueva solicitud de verificación de A (17:20:53Z) sí (`Send=1`, `Delivery=1`, sin Bounce/Reject/Complaint, sin supresión). Los códigos se introdujeron en terminal protegida; no constan en logs ni evidencias. Causa de los envíos sin entrega: no determinada (sin evidencia de rebote ni supresión).

## FCM (E059–E063) y E060

Token FCM real aportado por el administrador (emulador Android `emulator-5554`, aplicación `com.nexum.nexum`); no se inventaron tokens ni recibos. Fase 9 (UTC): registro de dispositivo 18:22:18Z (201) → push recibido en el emulador 18:23:31Z (`mUpdateTimeMs` de la notificación, correlacionada con el tick del scheduler 18:23:21Z) → revocación 204 a las 18:23:54Z. La notificación llegó **antes** de revocar.
Observación posterior a la revocación de fase9: recordatorio creado 18:26:14Z, procesado por el scheduler 18:27:02Z (`enc=1 comp=1`), emulador observado hasta 18:31:47Z sin nuevas entregas (la notificación no se actualizó tras 18:23:31Z). Limitación: el archivo de recibos del harness (JSONL) se lee en el instante de la revocación y es estructuralmente vacío; la evidencia de no-entrega es la observación por ADB, no ese archivo.
Entrega efectiva al dispositivo verificada con captura y ADB (aceptación del proveedor ≠ entrega).

## Q21 — E014 sobre la cuenta sintética A

Gate humano del administrador, solo cuenta A. Línea base (18:39Z): A = 134 ítems en `USER#A` (137 justo antes de la solicitud válida, por las sesiones de login añadidas), B = 55 ítems.
Primer intento (18:41Z): HTTP 400, **sin eliminación**: el contrato exige el cuerpo `{confirmation:"DELETE_MY_ACCOUNT", currentPassword}` y el harness no lo enviaba. Se corrigió el harness (no la API).
Ejecución válida (UTC): solicitud 19:11:11–13Z → 202. Observación de la partición `USER#A`: 137 ítems hasta 19:12:53Z → 13 a las 19:13:09Z → 1 ítem (`DELETION#…`) a las 19:14:48Z. Control: `state=PURGED`, `entityType=DELETION_CONTROL`, `catalogVersion=e014.v1`, `deletedCount=136`, `completedAt=2026-12-01T19:14:32Z` (≈3 min 20 s tras la solicitud), `expiresAt` = 90 días. Cola `QUEUE#DELETION` vacía; sin ítems de A en `QUEUE#PWRESET`, `QUEUE#READALL`, `OUTBOX#GLOBAL`, `SCHEDULE#GLOBAL`. Reserva `EMAIL#<hash>/OWNER` de A ausente (control del método: la de B presente). Sesiones: login posterior 401 y access posterior 401 en el harness.
B: mismo `userId`, `emailVerified=true`, `version=2`; 55 ítems (+1 sesión por el login de verificación). Aislamiento conservado.
No verificado: purga de backups/PITR (retención de DynamoDB PITR 35 días no se altera) y datos fuera de DynamoDB (logs de aplicación, retención 7 días). Conservación del tombstone/control 90 días por diseño.

## Cambios del certificador (sin tocar runtime)

`herramientas/certificacion/escenarios.py`: E062/E063 dejan de enviar cuerpo `{}` (el contrato no declara requestBody; la validación endurecida lo marcaba CONTRACT_MISMATCH) y E014 envía el cuerpo contractual. Pruebas del harness: 36 OK.
E001: PASS formal con A/B preexistentes (límite de 5 registros/15 min impide que el harness registre A y B juntas: 3 llamadas por cuenta); la secuencia completa 201/replay/409 consta para A (fase1b) y para una B descartable fresca (fase5).
