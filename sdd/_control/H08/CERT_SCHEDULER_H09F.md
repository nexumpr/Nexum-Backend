# Certificación del scheduler y de notificaciones (Q17 / evidencia funcional)

| Campo | Valor |
|---|---|
| Documento | `sdd/_control/H08/CERT_SCHEDULER_H09F.md` |
| Endpoint implicado | E065 `POST /api/v1/reminders` |
| Cadena | scheduler → `OUTBOX#GLOBAL` → worker FCM → bandeja (`NOTIFICATION#`) |

## 1. Contrato real de E065

- `Idempotency-Key` **obligatoria** (16–128 caracteres).
- Campos: título y `dueAt` en RFC3339 con zona; `timezone` IANA opcional (fallback aprobado
  `America/Mexico_City`); `frequency` opcional (`daily|weekly|monthly`); ausente = disparo único.
- Persistencia: `USER#<sub>/REMINDER#<dueAt>#<id>` + satélite `IDEM#REMINDER#<hash>`.
- Respuesta `201` con el recordatorio creado y `ETag`.

## 2. Causa raíz demostrada del “recordatorio sin notificación”

Por lectura de código (no por suposición):

1. El **scheduler no escribe la bandeja**. Solo encola en `OUTBOX#GLOBAL`
   (`internal/application/reminders/scheduler.go:35-39, 330-341`).
2. La fila de bandeja la escribe **solo** el worker FCM
   (`internal/application/pushoutbox/service.go:360-371`), y únicamente después de:
   - `pushEnabled = true` (`service.go:487-489`) — **el default de E057 es `false`**;
   - al menos un token de dispositivo activo; si no hay, el trabajo se marca
     `revoked = SIN_DISPOSITIVOS` y **no se crea bandeja** (`service.go:341-344`);
   - sink de bandeja disponible.
3. El scheduler solo reclama ocurrencias con `DueAt <= now` y lease vencido
   (`scheduler.go:285`, `Ocurrencia.Disponible`).

**Conclusión:** la prueba anterior usó una cuenta sintética **sin `pushEnabled=true`** y/o **sin
dispositivo registrado por E059**, por lo que el trabajo terminó `revoked` sin entrada de bandeja.
No es un defecto del endpoint: es una precondición de la cadena. La alternativa (recordatorio con
`dueAt` en el futuro) también explica la ausencia de notificación.

## 3. Prueba determinista ejecutada

`tests/unit/reminders/scheduler_eligibility_test.go` con reloj fijo `2026-11-30T12:00:10Z` y dobles
propios:

- ocurrencia **vencida y disponible** → **exactamente un** `Encolar` con
  `EventID = reminder:rem-1:2026-11-30T12:00:05.123456789Z`;
- **no elegible** (lease vigente o `dueAt` futuro) → **cero** `Encolar`;
- replay (`creado=false`) no duplica;
- fallo del productor libera el lease sin completar.

**Resultado: PASS.**

## 4. Procedimiento de prueba controlada en AWS (no ejecutado)

1. Cuenta sintética con E001 y login E002.
2. `PUT /notification-preferences` con `pushEnabled=true` y `quietHours` desactivado.
3. `POST /devices/push-tokens` (E059) con token de prueba; verificar `201`.
4. `POST /reminders` (E065) con `dueAt = ahora + 60 s` y `timezone` válida; guardar `Idempotency-Key`.
5. Esperar ≥ 2 intervalos de scheduler y consultar `GET /notifications` (E061): debe aparecer una
   notificación de recordatorio.
6. Si no aparece: revisar `pushEnabled`, existencia de token activo y `dueAt`; **no** repetir
   solicitudes aleatorias.

## 5. Límite declarado

La cadena completa está acreditada **por pruebas deterministas** y por el código desplegado. La
ejecución del procedimiento §4 contra producción queda **pendiente de Gate** (crea un recordatorio y
un token sintéticos). No se declara entrega push física: depende del dispositivo Android.
