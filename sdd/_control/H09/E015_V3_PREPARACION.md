# E015 — Preparación del aviso 2026-11-v3 (NO activado)

| Campo | Valor |
|---|---|
| Estado | **PROPUESTA_PREPARADA_NO_APROBADA** |
| Archivo | `internal/application/privacy/aviso_2026_11_v3.txt` |
| Tamaño | **15 684 bytes** |
| SHA-256 | **`5799dc9d59a89411a217d7ef500f47fc360b18310d214d81bb8f4ef3982aab73`** |
| Versión propuesta | `2026-11-v3` |
| `effectiveAt` propuesto | `2026-12-02T00:00:00Z` (no publicado) |
| Versión activa | `2026-11-v2`; `VersionAviso` **no se tocó** |
| Fecha de preparación | 2026-11-28 |

> Este documento no aprueba el aviso ni lo activa. El texto sigue en el archivo de propuesta y el endpoint
> continúa sirviendo `2026-11-v2`. La publicación requiere el Gate final de la release consolidada.

## 1. Condiciones humanas → evidencia → estado

| # | Condición | Evidencia | Estado |
|---|---|---|---|
| a | FCM redactado de forma factual, sin afirmar entrega E2E verificada | El aviso afirma que Nexum usa **Firebase Cloud Messaging (Google)** para entregar push a dispositivos que las habilitan, con token cifrado en reposo y salida de red configurada; añade que la entrega efectiva se verifica en la operación. Evidencia: `rtb-0a9656d3e473a7f4a` (subredes privadas de la aplicación `subnet-07773fedf3b74e518` y `subnet-073a7408c84371c6b`) tiene `0.0.0.0/0 → nat-04d1a1d3ef4fafa25` y el NAT está `available`; el SG del backend permite 443 a FCM/OAuth; el worker y scheduler están en el commit productivo `5bef784`. **Reserva:** no hay streams de CloudWatch (`describe-log-streams` → `[]`) ni prueba E2E; la entrega efectiva es `NOT_VERIFIED`. | **CUMPLIDA_CON_RESERVA** |
| b | PITR de DynamoDB 35 días y retención de CloudWatch 7 días cuando estén implementados | PITR: lectura del Scrum Master 2026-11-28 `describe-continuous-backups` → `ContinuousBackupsStatus=ENABLED`, `PointInTimeRecoveryStatus=ENABLED`; la API no devuelve días y se documenta la ventana de **35 días por servicio**. IaC `point_in_time_recovery { enabled = true }`. CloudWatch: lectura propia `aws logs describe-log-groups` → `/nexum/h08i/backend`, `Retention=7`, `MetricFilterCount=4`; `describe-log-streams` → `[]`. El aviso afirma ambos valores. | **CUMPLIDA** |
| c | Eliminación de cuenta y conservación coinciden con E014 (tombstone, PURGED, TTL, backups) | `internal/application/account/purge.go` y `internal/adapters/dynamo/deletion_store.go`: `DELETION_PENDING` inmediato, revocación de sesiones, fases `COLLECT/EXTERNAL/PARTITION/VERIFY/TERMINAL`, `PURGED` solo tras verificación, reintentos y `SLOW_RETRY`. `internal/domain/deletion/keys.go`: retención lógica del tombstone **90 días**. El tombstone conserva la PK `USER#<id>` y el `DELETION#<requestId>`; el aviso ahora dice “identificador interno de la cuenta y el identificador de la solicitud”, sin correo, nombre, tokens ni datos financieros. Pruebas: `TestE014PurgaCompletaTombstone`, `TestE014PurgaParcialRetryNoPurged`, `TestE014VerificacionBloqueaPurged`, `TestE014ReintentosAgotadosSlowRetry`, `TestE014RevocacionEfectivaDosNodos`. PITR 35 d puede conservar datos suprimidos y el aviso lo dice. | **CUMPLIDA** |
| d | Consentimiento expreso para datos financieros verificado contra E017/registro | `internal/application/identity/register.go` exige `privacy.accepted=true` y escribe `CONSENT#<version>` con `acceptedAt` del servidor; `internal/adapters/dynamo/registration_store.go` persiste `entityType=USER_CONSENT`, `noticeVersion`, `acceptedAt`, `acceptedByServer`. E017 (`consents_write.go`) admite `privacyNotice`, `notifications` y `analytics`, **no** un propósito `financialData`. El aviso ahora declara que el backend **no registra** un consentimiento separado de “datos financieros” y que no se presumirá por silencio. Si la normativa exige una base adicional, queda **PENDIENTE_CONFIRMACION_LEGAL**; no se inventa. | **PENDIENTE** |
| e | Datos del responsable y domicilio correctos y autorizados para publicación | El texto de la sección 1 **no se modificó**. No se puede verificar por el agente la exactitud o autorización de datos personales; se deja **PENDIENTE_CONFIRMACION_HUMANA**. No se añadió ningún correo nuevo ni datos del SNS. | **PENDIENTE** |
| f | Contrato Android y consentimientos históricos conservados | No se modificó OpenAPI, `notice.go`, `notice_test.go` (salvo la prueba de no activación), `aviso_2026_11_v2.txt`, E016/E017 ni el historial de consentimientos. `VersionAviso` sigue `2026-11-v2`. El aviso v3 es un archivo de propuesta embebido solo en pruebas. | **CUMPLIDA** |
| g | Pruebas de contenido, versionado y compatibilidad | `go test ./internal/application/privacy -count=1 -v` → **PASS** (11 pruebas). `aviso_v3_test.go` cubre hash, tamaño, versión, 17 secciones, FCM factual, PITR 35 d, CloudWatch 7 d, E014/PURGED/90 d, consentimiento sin “datos financieros”, `effectiveAt` propuesto y no activación. `notice_test.go` añade la comprobación de que la v2 sigue vigente y con su hash. No se tocó H06/OpenAPI, por lo que no hay paridad contractual que recalcular. | **CUMPLIDA** |
| h | Nuevo SHA-256 calculado y no presentado como aprobado | SHA-256 **`5799dc9d59a89411a217d7ef500f47fc360b18310d214d81bb8f4ef3982aab73`**, 15 684 bytes. `notice.go` no se activó; `VersionAviso` sigue `2026-11-v2`. El texto se presenta como propuesta, no como aprobado. | **CUMPLIDA** |

## 2. FCM: mecanismo y red verificados, entrega E2E pendiente

La evidencia disponible permite afirmar el mecanismo y la red, pero **no** la entrega de extremo a extremo:

- **Código:** `cmd/server/fcm_oleada4.go`, `cmd/server/main.go` (arranque del outbox) y
  `cmd/server/scheduler_oleada5.go` existen en el commit productivo `5bef784`.
- **Red:** la tabla de rutas `rtb-0a9656d3e473a7f4a` de las subredes privadas de la aplicación
  (`subnet-07773fedf3b74e518`, `subnet-073a7408c84371c6b`) tiene `0.0.0.0/0 → nat-04d1a1d3ef4fafa25` y el
  NAT está `available`; el SG del backend permite TCP 443 a `0.0.0.0/0` para FCM/OAuth.
- **No observado:** el log group `/nexum/h08i/backend` no tiene streams (`describe-log-streams` → `[]`) y no
  se ejecutó un envío real ni una prueba E2E. La entrega efectiva es `NOT_VERIFIED`.
- **Conclusión:** `FCM_MECANISMO=VERIFICADO`; `FCM_ENTREGA_E2E=NOT_VERIFIED`. El aviso afirma el uso de FCM,
  el token cifrado y la salida de red, y deja la entrega efectiva a la operación; no dice que esté verificada.

## 3. Texto definitivo no aprobado

El texto íntegro está en `internal/application/privacy/aviso_2026_11_v3.txt` con el SHA indicado. Los cambios
sustantivos de esta preparación son:

1. **FCM (§4.5 y §7):** Nexum usa Firebase Cloud Messaging (Google) para entregar push a dispositivos que las
   habilitan, con token cifrado en reposo y salida de red configurada; la entrega efectiva se verifica en la
   operación. No se afirma una entrega E2E comprobada.
2. **Conservación (§9 y §13):** PITR de DynamoDB 35 días, CloudWatch 7 días y vencimiento lógico del registro
   mínimo de eliminación 90 días; se distingue el vencimiento lógico de la eliminación física por TTL.
3. **Eliminación (§10):** `PURGED` solo tras la verificación de que no quedan datos localizables en la partición,
   los localizadores de renovación y las colas; reintento si no se puede verificar. El registro mínimo conserva
   el identificador interno de la cuenta y el identificador de la solicitud, sin correo, nombre, tokens ni datos
   financieros.
4. **Consentimiento (§6):** el alta registra la aceptación del aviso con versión y fecha; las decisiones de
   privacidad/notificaciones/análisis se registran por separado con versión, finalidad, decisión y fecha. El
   backend no registra un consentimiento separado de “datos financieros”; no se presume por silencio.
5. **Datos del responsable (§1):** sin cambios; pendiente de confirmación humana.

## 4. Qué falta para activar

1. Aprobación humana del texto y del `effectiveAt` propuesto.
2. Confirmación legal sobre la base para datos financieros (`PENDIENTE_CONFIRMACION_LEGAL`).
3. Confirmación humana de los datos del responsable y su domicilio (`PENDIENTE_CONFIRMACION_HUMANA`).
4. Gate final de la release consolidada; después, cambiar `VersionAviso` y el archivo embebido en `notice.go`.
5. Publicar la nueva versión y verificar `GET /api/v1/privacy/notices/current` con el `effectiveAt` del bundle.

Sin esos pasos, el aviso v3 **no se publica, no se activa y no se declara aprobado**.

## 5. Verificación del mecanismo de aceptación (E016/E017) — 2026-11-30

Alcance: solo código y especificaciones pertinentes (`register.go`, `registration_store.go`, `consents.go`,
`consents_write.go`, specs E016/E017). No es dictamen jurídico.

- **Existe y es suficiente técnicamente para acreditar un acto expreso y versionado:** el alta exige
  `privacy.accepted=true` (casilla obligatoria, `must_be_true`) y `privacy.noticeVersion`; el servidor escribe de
  forma atómica `CONSENT#<versión>` con `acceptedAt` UTC del servidor y `privacyNoticeVersion` en el perfil.
  E017 permite registrar/revocar decisiones posteriores (`privacyNotice`, `notifications`, `analytics`), E016 lista
  el historial y E020 lo exporta.
- **Brecha 1 (demostrada):** el servidor no comprueba que `noticeVersion` sea una versión publicada ni liga la
  aceptación al contenido (sin hash): solo valida no vacío, longitud y caracteres de control. "Informado" depende de
  que la aplicación envíe la versión servida por E015.
- **Brecha 2 (diseño):** el enum `purpose` es cerrado (`privacyNotice`, `notifications`, `analytics`); no hay
  propósito "datos financieros". La aceptación del aviso es un acto único que cubre lo descrito en §3.2. Añadir un
  propósito cambia el contrato (no autorizado).
- **Brecha 3:** `requiresAcceptance` es informativo; el servidor no obliga a reaceptar cuando cambia la versión.
- **Redacción:** §6 ajustada para reflejar exactamente lo anterior (SHA-256 vigente de este documento arriba).
- **Corrección mínima compatible, NO implementada (requiere decisión):** validar `noticeVersion` contra el conjunto
  publicado {`2026-11-v2`, `2026-11-v3`} en el alta y en E017 (422 si desconocida), sin cambio de DTO ni de rutas;
  efecto: un cliente que envíe otra cadena recibiría 422; durante el despliegue gradual las instancias antiguas no
  validan.

**Implementación (H09, sin cambio de contrato):** el servidor valida `noticeVersion` del alta y de E017 contra {`2026-11-v2`, `2026-11-v3`} (coincidencia exacta; otra cadena produce el mismo 422 de validación que ya usaban esos campos) y registra en `CONSENT#...` los atributos internos `noticeSha256` y `scope` (v2: `account,base-income`, porque su texto solo cubre ingreso base; v3: `account,financial-data`, §3.2), sin exponerlos en E016/E017/E020. **Reaceptación sin bloqueo:** ninguna ruta bloquea a un usuario con consentimiento v2 tras activarse v3. Protocolo del cliente (no es un cambio de contrato): comparar la versión más reciente aceptada de `privacyNotice` en E016 con `version` de E015; si difiere, pedir aceptación y enviar `POST` E017 con `purpose` `privacyNotice` y la versión de E015; el historial conserva v2 y v3. Las instancias antiguas durante el despliegue gradual no validan la versión.

**Alias legado transitorio «2026-11» (política y límites):** además de v2 y v3, el alta y E017 admiten la cadena EXACTA `2026-11` (ejemplo del OpenAPI/E001) para no romper clientes existentes. Se conserva tal como se recibe (no se normaliza a v2) y NO se atribuye al texto v2: el item `CONSENT#...` no recibe `noticeSha256` ni `scope`, sino el atributo interno `noticeAlias=legacy` (no expuesto por la API), que deja constancia de que la versión no está ligada a un texto verificado. Cualquier otra cadena (`2026-11 `, `2026-11-V2`, `2026-11-v4`, `2026-1`) sigue dando el 422 existente. v3 se acepta por pertenecer al conjunto publicado y conserva `noticeSha256` y `scope`. La reaceptación de v3 vía E017 tras v2 o el alias conserva todas las filas del historial; E016 devuelve el mismo DTO. El alias es transitorio y su retiro requiere decisión posterior. Aviso v3 vigente de este documento: 15 684 bytes, SHA-256 `5799dc9d59a89411a217d7ef500f47fc360b18310d214d81bb8f4ef3982aab73` (§6 describe el alias).
