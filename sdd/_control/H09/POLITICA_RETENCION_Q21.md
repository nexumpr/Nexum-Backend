# Política de retención y borrado de datos — Q21 (H09)

| Campo | Valor |
|---|---|
| Documento | `sdd/_control/H09/POLITICA_RETENCION_Q21.md` |
| Fecha de redacción | 2026-12-01 |
| Alcance | Retención y eliminación de datos personales y de evidencias del Backend Nexum (`NEXUM_CORE_H08I`, CloudWatch Logs, S3, custodia local) |
| Estado | **RATIFICADA por nexumpr el 2026-12-02** como política operativa, aceptando expresamente el residuo por TTL de los ítems históricos sin puntero (sin backfill). Los plazos marcados `PROPUESTA` de revisión periódica quedan ratificados con ella. **No concede PASS a Q21**: siguen pendientes los puntos de la sección 8 (backups on-demand, revisión legal del aviso v3, reconciliación real tras restauración). |
| Naturaleza | Consolida **solo evidencia ya existente** en el repositorio (`sdd/_control/H08`, `sdd/_control/H09`) y en la memoria del proyecto. No modifica retenciones AWS, avisos, backups ni datos; no re-ejecuta E014. |

> **Lo que este documento NO es.** No es una certificación legal ni una revisión jurídica: el aviso de
> privacidad v3 fue aprobado por el administrador **sin revisión legal profesional** y sin atribuir
> consentimientos históricos. Tampoco afirma que todas las copias de un dato borrado desaparezcan de
> inmediato: los datos eliminados **persisten en copias de recuperación y en logs hasta caducar** (§4).

## 1. Estados que no se mezclan

| Estado | Significado en este documento |
|---|---|
| `VERIFIED_AWS` / medido | Observado con una lectura o ejecución real registrada en el repositorio (se cita el documento). |
| `DESIGN_ONLY` | Existe en código, IaC o documentación; no se ha observado en AWS. |
| `NOT_VERIFIED` | No hay evidencia suficiente; no se acredita. |
| `PROPUESTA` | Regla que este documento propone y que el administrador debe ratificar. |

## 2. Qué borra E014 y qué no

Fuente: `RESIDUOS_E014_FAMILIAS.md` (análisis por familia de claves), `EVIDENCIA_CERT_75_V0240.md` §Q21 y `CIERRE_CONTROLES_H09.md` §Q21.

**Mecanismo.** E014 acepta la solicitud (HTTP 202), marca `DELETION_PENDING`, revoca las sesiones de forma inmediata (`sessionEpoch`, 401 posterior) y un worker asíncrono purga por fases `COLLECT → EXTERNAL → PARTITION → VERIFY → TERMINAL`. El estado `PURGED` solo se escribe tras la verificación. No usa `Scan`: localiza por `Query` sobre la partición `USER#<id>` y por punteros del titular hacia ítems globales.

**Medición real (cuenta sintética A, 2026-12-01).** `PURGED` ≈ 3 min 20 s tras la solicitud; **136 registros** borrados (`deletedCount=136`); queda **1 ítem** (`DELETION#…`, `entityType=DELETION_CONTROL`, `catalogVersion=e014.v1`) con `expiresAt` a **90 días**; reserva `EMAIL#<hash>/OWNER` liberada; colas `QUEUE#DELETION`, `QUEUE#PWRESET`, `QUEUE#READALL`, `OUTBOX#GLOBAL` y `SCHEDULE#GLOBAL` sin ítems de A; cuenta B intacta. La atestación del `PURGED` es del administrador (el harness lo comprueba en la misma llamada, antes de que actúe el worker). Esta medición es **de una sola cuenta sintética**, no una garantía estadística.

**Tombstone (`DELETION_CONTROL`, 90 días).** Conserva únicamente el identificador interno de la cuenta (`USER#<id>`) y el identificador de la solicitud, el estado, el contador y las fechas; **no** conserva correo, nombre, tokens ni datos financieros (texto del aviso v3). Finalidad: impedir la reactivación de la cuenta y dar trazabilidad de la eliminación. Los 90 días son el vencimiento lógico declarado; la **eliminación física** depende del TTL asíncrono de DynamoDB y no se promete plazo exacto.

| Familia | ¿La borra E014? | Nota |
|---|---|---|
| Partición `USER#<id>` (perfil, preferencias, consentimientos, movimientos, metas, aportaciones, recordatorios, dispositivos, sesiones, idempotencia, bandeja) | Sí | Por `Query` acotada; `VERIFY` reexplora antes de `PURGED`. |
| `DELETION#<requestId>` (control) | **No, a propósito** | Tombstone 90 d. |
| `EMAIL#<hash>/OWNER`, `REFRESH#<digest>/SESSION` de las sesiones vigentes | Sí | Derivados del control y de cada sesión recogida. |
| `RESET#`/`ONE_USE#`, `OUTBOX#GLOBAL`, `SCHEDULE#GLOBAL`, `QUEUE#READALL` con puntero del titular | Sí | Global primero, puntero después. |
| Ítems globales **sin puntero** (localizadores históricos de rotación ya consumidos, `OUTBOX#GLOBAL/IDEM#…` anteriores a `DELIVERYPTR`, `RESET#`/`ONE_USE#` sin `TOKENPTR`, entradas `QUEUE#PWRESET` sin titular) | **No** | Solo caducan por TTL (30 min para tokens de reset/verificación; **90 d** para el dedupe de entrega). Riesgos abiertos R-E014-01/02/03 en `RESIDUOS_E014_FAMILIAS.md`. |
| Copias PITR de DynamoDB | **No** | Caducan solas (§4). |
| Logs de aplicación y WAF en CloudWatch | **No** | Caducan por retención (§3). |
| Datos fuera de AWS (correos ya entregados por SES, notificaciones FCM entregadas al dispositivo, capturas/evidencias de terceros) | **No** | Fuera del alcance técnico de E014. |

## 3. Tabla maestra: dato → ubicación → retención → borrado → ejecutor → limitaciones

| # | Dato | Ubicación | Retención | Mecanismo de borrado | Quién lo ejecuta | Limitaciones |
|---|---|---|---|---|---|---|
| 1 | Datos activos de la cuenta (perfil, finanzas, sesiones, consentimientos, etc.) | DynamoDB `NEXUM_CORE_H08I` (SSE con clave administrada por AWS; deletion protection activa) | Mientras la cuenta esté activa | E014: purga asíncrona por fases hasta `PURGED` (§2) | El propio titular solicita (E014); ejecuta el worker de purga del backend | Medido en una cuenta sintética; ítems globales sin puntero solo caducan por TTL. |
| 2 | Tombstone `DELETION_CONTROL` | DynamoDB `USER#<id>/DELETION#<requestId>` | **90 días** (vencimiento lógico) | TTL de DynamoDB (asíncrono) | DynamoDB (automático) | No hay plazo exacto de borrado físico; contiene el id interno de la cuenta y de la solicitud. |
| 3 | Dedupe de entrega push histórico sin `DELIVERYPTR` | `OUTBOX#GLOBAL/IDEM#…` | 90 d (TTL) | TTL de DynamoDB | DynamoDB (automático) | Contiene `userID`, `eventId`, `notificationID`; no alcanzable por E014 sin puntero. Backfill de punteros propuesto en `RESIDUOS_E014_FAMILIAS.md` §5.2 está `NOT_IMPLEMENTED`/`NOT_RUN`. |
| 4 | Tokens de reset/verificación sin puntero | `RESET#`/`ONE_USE#` | 30 min (TTL) | TTL de DynamoDB | DynamoDB (automático) | Imposible localizarlos sin el token en claro (por diseño). |
| 5 | Copias de recuperación PITR | DynamoDB (PITR habilitado, `VERIFIED_AWS_SM` 2026-11-28) | **35 días** (máximo del servicio; la API no devuelve el número) | AWS descarta automáticamente los puntos más antiguos | AWS (automático) | **Los datos borrados siguen en PITR hasta 35 d.** No hay mecanismo para purgar selectivamente una cuenta en PITR; restaurar una copia antigua no debe reactivar cuentas ni sesiones (regla de `POLITICA_PRIVACIDAD_BACKUPS.md`, verificada por pruebas locales; reconciliación real `DESIGN_ONLY`). |
| 6 | Backups on-demand de DynamoDB | — | Retención declarada 30 d en `MATRIZ_RETENCION.md`; **no caducan solos** | Borrado autorizado (procedimiento fuera de Terraform) | Administrador (con Gate) | **`VERIFIED_AWS` (ausencia, alcance acotado), 2026-12-02T19:24Z:** `aws dynamodb list-backups --backup-type ALL` (perfil `nexum`, `us-east-2`, tabla `NEXUM_CORE_H08I`) devolvió `BackupSummaries` vacío: 0 backups on-demand en ese alcance. No se inventarió AWS Backup, otras tablas, regiones ni cuentas: acredita ausencia en el alcance consultado, no inexistencia universal. Lo declarado como 30 d en `MATRIZ_RETENCION.md` queda sin objeto mientras no se cree ninguno; si se creara, aplica la fila (no caducan solos, borrado con Gate). |
| 7 | Restauración PITR temporal del drill (2026-12-01) | Tabla temporal `NEXUM_CORE_RESTORE_…` | Existió solo durante el drill (RTO observado ≤ 4 min 45 s) | Eliminada con Gate y **verificada su eliminación** (`CIERRE_CONTROLES_H09.md` §Q20/Q34) | Administrador | Evidencia primaria no versionada; el contenido restaurado reflejaba el punto de recuperación (≈ 7 min de antigüedad), por lo que pudo incluir datos aún no purgados en ese instante. |
| 8 | Logs de aplicación | CloudWatch Logs `/nexum/h08i/backend` (sin KMS) | **7 días** (`Retention=7`, `VERIFIED_AWS_HOY` 2026-11-28) | Caducidad por retención del grupo | AWS (automático) | Los logs no registran contraseñas, tokens, JWT, `Authorization`, correos completos ni importes innecesarios (`POLITICA_LOGS.md`); aun así pueden contener identificadores técnicos (`requestId`, `traceId`, ruta) hasta 7 d. |
| 9 | Logs WAF | CloudWatch Logs `aws-waf-logs-nexum-h08i` (sin KMS; creado 2026-12-01T13:35:13Z) | **7 días** | Caducidad por retención del grupo | AWS (automático) | Campos redactados: `QueryString` y 3 cabeceras; incluyen IP de origen y URI hasta 7 d. |
| 10 | Artefactos, bundle de secretos y estado Terraform | S3 `nexum-h08i-artefactos-…`, `-secretos-…`, `-tfstate-…` (versionado `Enabled`, SSE-S3, PAB 4/4) | Versionado sin límite declarado; `MATRIZ_RETENCION.md` propone lifecycle de 30 d para versiones no actuales del state | Borrado de versiones con Gate | Administrador | No hay object lock ni WORM. El bundle no contiene datos de usuarios finales; el state puede contener metadatos de infraestructura. |
| 11 | Evidencias y planes en custodia local | `C:\Nexum-Custodia` (no versionada; valores protegidos con DPAPI) | Sin plazo fijo: mientras sean necesarias para auditoría y rollback; los planes de un solo uso se retiran al cerrar la auditoría | Saneamiento por rutas exactas con verificación previa de SHA-256 y CSV de ejecución, bajo Gate `Saneamiento` | Administrador + dirección técnica autorizan; ejecuta el administrador | Saneamiento parcial: 14/14 (grupo A) y 13/13 (B1+B2+C) ejecutados el 2026-12-01; **no** se declara saneamiento integral (contexto vigente, bundles, DPAPI, planes de v0.24.0 y export de estado retenidos a propósito). Los valores de secretos no se leen ni se citan. |
| 12 | Evidencias sanitizadas en el repositorio | `sdd/_control/H08`, `sdd/_control/H09` (Git) | Permanente (historial de Git) | No aplica borrado; solo se versionan evidencias **sin** datos personales ni secretos | Dirección técnica | Un dato sensible comprometido en Git exigiría reescritura de historial (fuera de esta política; sin force-push sin Gate). |
| 13 | Historial de consentimientos | `CONSENT#<versión>` en la partición del titular | Mientras la cuenta esté activa; se borra con E014 | E014 | Titular / worker | La atribución de consentimientos históricos al aviso v3 no está resuelta (aprobación sin revisión legal profesional). |

## 4. Retención residual tras el borrado

Después de `PURGED`, el dato eliminado **puede seguir existiendo** en:

1. **PITR de DynamoDB: hasta 35 días.** Es el máximo del servicio y no se altera. No hay borrado selectivo.
2. **Logs de aplicación y WAF: hasta 7 días** (identificadores técnicos y datos de red, sin credenciales).
3. **Tombstone `DELETION_CONTROL`: 90 días** (solo id interno y de solicitud).
4. **Ítems globales sin puntero:** 30 min (tokens) o 90 días (dedupe de entrega).
5. **Backups on-demand:** no hay ninguno en el alcance consultado (lectura real 2026-12-02, ver fila 6 de §3); si se crearan, no caducan solos. La ausencia es coherente con PITR de 35 d como único mecanismo de recuperación vigente. Estado de PITR en la misma lectura (`describe-continuous-backups`): `ContinuousBackupsStatus` y `PointInTimeRecoveryStatus` `ENABLED`, `RecoveryPeriodInDays` 35, restaurable desde 2026-11-10T20:18:36-06:00 hasta 2026-12-02T13:19:24-06:00.
6. **Restauraciones:** una restauración PITR crea una tabla nueva con el contenido del punto elegido. El drill de 2026-12-01 creó y eliminó una tabla temporal; no hay otra restauración registrada. **Regla (`PROPUESTA`, coherente con `POLITICA_PRIVACIDAD_BACKUPS.md`):** toda restauración debe reaplicar las eliminaciones y revocaciones posteriores al punto de recuperación antes de exponer datos, y la tabla restaurada debe eliminarse con Gate al terminar. La reconciliación real con datos de producción es `DESIGN_ONLY`.

**Plazo máximo de persistencia residual (cota superior documentada):** 35 días para copias PITR; 90 días para el tombstone (solo identificadores internos). La eliminación física por TTL es asíncrona y **no** se promete en una fecha exacta. No se afirma borrado inmediato de todas las copias.

## 5. Responsables

| Rol | Responsabilidad |
|---|---|
| Administrador | Ratificar esta política; ejecutar o autorizar operaciones AWS y de custodia; ejecutar saneamientos con Gate; decidir sobre aviso v3 y revisión legal. |
| Dirección técnica | Autorizar los Gates junto con el administrador (Merge, Terraform apply, Deploy, AWS, Saneamiento); mantener esta política alineada con el código (`internal/domain/deletion/keys.go`, `purge.go`). |
| Titular de la cuenta | Solicitar la eliminación (E014); recibir en el aviso la descripción de la conservación residual. |
| Agentes (Claude Code / OpenCode) | Sin permisos para modificar retenciones, backups ni datos; no ejecutan mutaciones sobre datos de usuarios. |

## 6. Restricciones de acceso

- Acceso a AWS solo con el perfil `nexum`, región `us-east-2`; lecturas sensibles las ejecuta el administrador; las mutaciones requieren Gate específico mediante chat (ninguna aprobación se simula con archivos).
- Los agentes no leen ni imprimen `.env*`, `*.tfstate*`, `*.tfvars`, `*.tfplan`, claves, DPAPI, `.aws/`, `.ssh/`, bundles ni el directorio de custodia.
- Los logs no deben contener credenciales ni datos personales no necesarios; los hallazgos contrarios se tratan como incidentes.
- La custodia local (`C:\Nexum-Custodia`) es exclusiva del administrador; DPAPI protege los valores y solo se versionan SHA-256, rutas y fechas.
- Las evidencias versionadas se sanitizan (cuentas, ARNs completos, tokens e IPs privadas innecesarias).

## 7. Procedimiento de revisión periódica

| Frecuencia | Revisión | Salida |
|---|---|---|
| Antes de cada release | Confirmar que el código de purga (`purge.go`, `keys.go`, `deletion_store.go`) sigue alineado con la tabla §3 y que no se añadieron familias de claves sin puntero; ejecutar la suite E014 (`tests/unit/application/e014_deletion_test.go`, `tests/unit/dynamo/e014_*`). | Nota en la evidencia de la release. |
| Trimestral (propuesto) | Leer (administrador) `aws dynamodb describe-continuous-backups`, `aws dynamodb list-backups` y `aws logs describe-log-groups` para comprobar PITR habilitado, ausencia de backups on-demand no previstos y retención 7 d. | Registro sanitizado en `sdd/_control/H09`. |
| Semestral (propuesto) | Revisar con asesoría legal profesional el aviso de privacidad y los plazos (90 d de tombstone, 35 d PITR, 7 d logs). | Acta de ratificación o corrección. |
| Ante cambio de retención en AWS o de aviso | Actualizar esta política con RFC y Gate; el cambio de retención se aplica con el procedimiento Terraform autorizado. | RFC aprobada y Gate registrado. |
| Tras cualquier restauración | Verificar eliminación de la tabla restaurada y reaplicación de eliminaciones/revocaciones. | Evidencia sanitizada. |

## 8. Pendiente para que Q21 pueda pasar a PASS

Q21 está en **PARTIAL** en la rúbrica (`AUDITORIA_DEVSECOPS_34_FINAL.md`, línea de Q21: «Re-medir `PURGED`…; política de backups; ítems históricos sin puntero solo caducan por TTL; aviso v3 legal»; `MATRIZ_AUDITORIA_FINAL_H09.md`: «Política de retención de backups»). **Este documento no concede PASS**: el evaluador decide. Con este documento queda cubierta únicamente la parte documental de «política de retención de backups»; permanece pendiente:

1. **Ratificación del administrador** de esta política: **concedida por `nexumpr` el 2026-12-02** (ver Estado). Q21 permanece **PARTIAL**; la ratificación no es revisión legal ni cumplimiento normativo, y mantiene abiertos los puntos 3 a 7.
2. **Verificación de backups on-demand:** **realizada** el 2026-12-02 (`list-backups` vacío; PITR `ENABLED`, 35 d; fila 6 de §3). Alcance: tabla `NEXUM_CORE_H08I`, `us-east-2`; sin AWS Backup ni otras cuentas/regiones. Cierra este punto solo en ese alcance.
3. **Ítems históricos sin puntero:** decidir si se implementa/ejecuta el backfill de `DELIVERYPTR` (`NOT_IMPLEMENTED`; exige Gate de AWS) o se acepta formalmente el residuo con TTL de 90 d; decidir el margen de TTL del puntero (R-E014-03) y la corrección de R-E014-01/02 (requieren Gate propio).
4. **Aviso v3:** revisión legal profesional (no realizada) y resolución de la atribución de consentimientos históricos; hasta entonces no se declara cumplimiento legal.
5. **Reconciliación tras restauración con datos reales:** hoy `DESIGN_ONLY`; la regla de §4.6 no se ha ejercitado fuera de pruebas locales.
6. **Repetición de la medición de `PURGED`** si el evaluador exige más de una cuenta o la verificación en la misma llamada del harness (el harness actual no la hace).
7. **Datos fuera de DynamoDB:** logs (7 d) y copias PITR (35 d) persisten por diseño; el evaluador debe aceptar la retención documentada como suficiente o exigir otro mecanismo (por ejemplo, retención menor de PITR, lo cual no se propone aquí).

## 9. Limitaciones declaradas de este documento

- No modifica retenciones AWS, avisos, backups ni datos; no se ejecutó ninguna lectura ni mutación AWS al redactarlo (`AWS_NOT_RUN`); la única lectura AWS posterior es la de backups/PITR del 2026-12-02 registrada en la fila 6 de §3.
- Los hechos medidos provienen de documentos existentes (citados); no se recomprobaron en esta sesión.
- No es asesoría legal ni afirma cumplimiento normativo.
- Los plazos marcados como `PROPUESTA` (revisión trimestral/semestral, regla de reconciliación tras restauración) no están ratificados.
