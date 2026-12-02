# Cierre de controles H09 pendientes (Q3, Q6, Q17, Q19, Q20/Q34, Q21, Q24) — 2026-12-01

Complementa `MATRIZ_AUDITORIA_FINAL_H09.md`. Sin valores sensibles: solo rutas, tamaños, SHA-256 y métricas.

## Alcance de escaneo de secretos del CI (lección operativa)

El job `secretos` ejecuta `gitleaks v8.30.1 detect --source . --config .gitleaks.toml --baseline-path .gitleaks-baseline.json --redact --exit-code 1` con `fetch-depth: 0`. El checkout trae **todas las ramas remotas** (≈ 660 commits), no solo el diff del PR. Para reproducirlo localmente: `--log-opts "--full-history --remotes=origin <merge-ref>"`. Un `origin/main..HEAD` no es equivalente.
Hallazgo del PR de evidencia: falso positivo de `generic-api-key` en la clave `openapi_sha256` (SHA-256 público del contrato; la regla se activa por «api»). Se renombró a `contrato_hash_sha256` sin cambiar el valor. El commit antiguo seguía alcanzable desde la rama remota `docs/h09-cert-75-v0240` (PR #204 cerrado); el borrado de esa rama requiere Gate (el hook `git-push-inseguro` bloquea `git push --delete`).

## Q3 — Mutación (alcance exacto)

CI de `main` `2736ad7c91ad` (run 46657174998): `herramientas/mutacion_go.py --umbral 0.8` → 5 mutantes válidos, 5 muertos, puntuación 1.0, sin supervivientes ni inválidos; `evaluar_mutacion.py` → `MUTACION_REAL_PASS`. **Alcance: únicamente `internal/domain/money/money.go`** con las pruebas de `./tests/unit/domain`; los demás paquetes prioritarios **no se mutan** (limitación declarada, `BLOCKED_TECNICO_MUTACION`). Cobertura de dominio 92.3 % (umbral 90 %). Muestra pequeña (5 mutantes): no se extrapola al backend. Cierre de dos supervivientes previos: `tests/unit/domain/money_mutacion_test.go`.

## Q6 — Custodia: estado y propuesta única de tratamiento

**Hecho:** grupo A (14 archivos de planes históricos no vigentes) borrado 14/14 con Gate (`APRUEBO_LIMPIEZA…`), CSV de ejecución en custodia (`q6-borrado-grupoA-20261201-002846.csv`). Revocación de la credencial Redis expuesta ejecutada (`PasswordCount=1`).
**Pendiente — decisión humana, una sola propuesta.** Todos son planes de Terraform ya aplicados (contienen valores de estado); el estado remoto en S3 es la fuente de verdad y los planes son de un solo uso. **Capacidad de recuperación:** el rollback del release **no** depende de estos archivos (LT29 y bundle v4 existen en AWS); lo que sí se conserva es el contexto vigente (`fase-base-faseD.tfvars`, `release-faseD*.tfvars`, bundles, DPAPI) y los `*.log`/JSON de apply en `evidencias-waf`.

| Grupo | Archivos | Propuesta | Riesgo de borrar | Evidencia que se conserva |
|---|---|---|---|---|
| B1 — rotación Redis (aplicados) | `H09-REDIS-ROT-20261130\`: `faseD-v2`, `faseD-v4`, `faseD-v5`, `faseD-v6-20261130`, `faseD`, `redis-rot-a`, `redis-rot-a2` (`.tfplan`) — SHA-256 en `q6_gate_saneamiento` de la sesión (`a08a5cb2…`, `9d998fe6…`, `bfc53f4e…`, `dff8fd1a…`, `d0523dec…`, `69413a95…`, `7084a9da…`) | Retirar tras copiar a la evidencia sanitizada sus SHA-256 y fecha de aplicación | Bajo (re-plan posible) | SHA-256 + `REDIS_RBAC_2026-11-28.md` + `INCIDENTE_REDIS_CIERRE_H09.md` |
| B2 — release v0.23.0 / LT29 (aplicados) | `H09-RELEASE-v0230-20261130\`: `h09-iam-v4`, `h09-iam-v4b`, `h09-lt29`, `h09-v0230b`, `h09-v0230c` (`.tfplan`) — `891fba42…`, `5eab5555…`, `4d181df1…`, `f3f7e4f7…`, `20d39aaf…` | Retirar tras registrar SHA-256 y el apply vigente de LT29 | Bajo | `CD_ASISTIDO_RELEASE_H09.md`, `memoria.md` |
| C — plan HA histórico | `H09-REDIS-ROT-20261130\ha-redis-20261130.tfplan` — `a8c9b7ef…` (HA pospuesto, no reutilizable) | Retirar | Bajo | `h09-redis-ha-omitido` (decisión de posponer HA) |
| Hoy, release v0.24.0 | `H09-REDIS-ROT-20261130\h09-v0240-lt.tfplan` 302 420 B `349bc1e9534f0eb1e16c19d44f36413b17b6f6f74632edaaddfd50ea90bf1877` (aplicado); `h09-v0240-reconcile.tfplan` 292 560 B `fb8b96ab61799d7100d53629e0ceeb249b87c4b220a727b2df75eff514411780` (No changes) | Retirar al cerrar la auditoría (se necesitan como evidencia hasta entonces) | Bajo | SHA-256 en este documento y en `memoria.md` |
| Export de estado | `dist\h09\state-eb77efa.json` 368 667 B `53979cb2fb5f6a414c0ccc3279967a903c598d5e66304f97afd44465ddb7c15e` (2026-11-29, de la release v0.22.1) | Decisión aparte: redundante con el estado remoto; retirar tras la auditoría o cifrar con DPAPI | Bajo–medio (contiene estado; no es necesario para rollback) | SHA-256 |

**Comprobación previa (2026-12-01):** (1) el rollback de v0.24.0 usa LT29 y el bundle v4 que existen en AWS y **no** lee estos archivos; (2) ningún plan de B1/B2/C es reutilizable (cada uno exige su SHA-256 exacto y el estado remoto ya cambió); (3) la evidencia de cada aplicación se conserva sanitizada: ruta, bytes, SHA-256 y fecha en este documento (Anexo Q6), más los registros de apply de `evidencias-waf`; (4) el contexto vigente, los bundles, DPAPI, los planes de v0.24.0, `state-eb77efa.json` y el estado remoto **quedan fuera** del Gate.
**Gate único de saneamiento B1 + B2 + C (13 archivos): APROBADO y EJECUTADO el 2026-12-01** (frase `APRUEBO_SANEAMIENTO_Q6_B1_B2_C_H09`): 13/13 `BORRADO` con verificación previa de SHA-256; CSV de evidencia en `C:\Nexum-Custodia\H09-INV\q6-borrado-B1B2C-20261201-141538.csv` (custodia, no versionado). **Retenido a propósito (fuera del Gate):** planes de v0.24.0 (`h09-v0240-lt`, `h09-v0240-reconcile`), `state-eb77efa.json`, bundles, contexto vigente, DPAPI y estado remoto. No se declara saneamiento integral: el export de estado y los dos planes de hoy permanecen hasta cerrar la auditoría.
**Condiciones del Gate de saneamiento (si se aprueba):** borrado por rutas exactas con verificación previa de SHA-256 (igual que el grupo A), CSV de ejecución, sin tocar el contexto vigente ni `C:\Nexum-Custodia\H09-CERT-V0240` (cuentas sintéticas DPAPI) ni el bundle v5. No se declara «saneamiento integral».
**Inventario y calendario de rotación:** `sdd/_control/H09/INVENTARIO_SECRETOS_H09.md` (JWT, cursor, clave de push, HMAC de login, sello de recuperación, FCM, Redis; SES sin credencial estática). Fechas de última rotación no registradas salvo Redis (2026-11-30). No se rota nada sin Gate.

## Q17 — Cuotas y XFF

Evidencia en producción durante la certificación: registro 5 solicitudes/15 min por origen (el 6.º → 429), cuota por usuario en E010/E011/E005/E006 (ventana 15 min). Política de IP en `internal/transport/http/clientip.go`: el último elemento de `X-Forwarded-For` lo añade el ALB, el penúltimo CloudFront con la IP del visor, y los elementos anteriores (controlables) nunca se usan.
**Comprobación pasiva intentada (2026-12-01):** 3 `GET` al catálogo público (sin XFF, con `X-Forwarded-For: 203.0.113.77` y con una lista falsa): los tres 200. Los logs de aplicación **no registran la IP** (por privacidad), por lo que no se puede demostrar por esta vía que el valor falso se ignora.
**Prueba activa ejecutada (2026-12-01, Gate `Autorizo prueba XFF`, una sola vez):** 6 `POST /auth/login` fallidos contra un correo sintético inexistente (`@example.invalid`), cada uno con un `X-Forwarded-For` falso distinto. Resultado: intentos 1–5 → **401**, intento 6 → **429** (20:15:44–46Z). El límite por IP (5 por ventana de 1 minuto; el de correo es 10) se aplicó a la IP real a pesar de los `X-Forwarded-For` falsos: el valor falsificable no evita el límite. Efecto: contadores efímeros en Redis y bloqueo de ~60 s de la IP del administrador; sin DynamoDB, cuotas ni runtime modificados. **Limitación:** valida el limitador de login; las demás rutas comparten la política de IP de `clientip.go` pero no se probaron una a una.

## Q19 — Cifrado (hechos reales, 2026-12-01)

| Recurso | Reposo | Tránsito | Tipo de clave | Estado |
|---|---|---|---|---|
| DynamoDB `NEXUM_CORE_H08I` | SSE-KMS | TLS (SDK) | Clave **administrada por AWS** (`KeyManager=AWS`, rotación anual automática, `Enabled`); **no** CMK propia | acreditado (con limitación) |
| ElastiCache Redis `nexum-h08i-redis` | `AtRestEncryptionEnabled=true` | `TransitEncryptionEnabled=true`, modo `required` | sin `KmsKeyId` (clave de servicio) | acreditado; sin HA (Multi-AZ/failover deshabilitados, decisión vigente) |
| S3 artefactos y secretos | SSE `AES256` (SSE-S3) | TLS; Block Public Access | administrada por S3 | acreditado |
| CloudWatch Logs `/nexum/h08i/backend` y `aws-waf-logs-…` | sin KMS; retención 7 d | TLS | — | parcial |
| Borde CloudFront | — | `MinTLS=TLSv1` (sin dominio/ACM) | — | FAIL (Q23) |
No se introduce CMK, rotación ni reinicios solo para puntuar. **Aceptación formal del riesgo residual ratificada** por el administrador el 2026-12-01 (`ACEPTO_RIESGO_RESIDUAL_Q19_CIFRADO_AWS_ADMINISTRADO_H09`, ver `ACEPTACION_RIESGO_Q19_H09.md`): el criterio original admite «CMK con rotación o aceptación formal ratificada»; la clasificación se evalúa en el escenario B. No declara cumplimiento regulatorio.

## Q20 / Q34 — Recuperación ante desastres

| Concepto | Valor | Naturaleza |
|---|---|---|
| Restore PITR ejecutado (tabla temporal) | RTO **observado** ≤ 4 min 45 s | observación única |
| Antigüedad del punto de recuperación | ≈ 7 min | antigüedad del snapshot; **no** equivale a pérdida de datos |
| Tabla temporal | eliminada y verificada | acreditado |
| Integridad del restore | parcial (sin comparación completa de datos) | no declarada completa |
| Objetivos operativos | **RTO ≤ 30 min, RPO ≤ 15 min** | **ratificados** por el administrador el 2026-12-01 (`APRUEBO_OBJETIVOS_RTO_30MIN_RPO_15MIN_H09`); son objetivos, no mediciones |
Evidencia primaria: salida de la ejecución del 2026-12-01 entregada por el administrador (no versionada como archivo; no existe copia en custodia) y procedimiento `DRILL_RESTORE_PITR.md`. **Limitación declarada:** `DRILL_RESTORE_PITR.md` y `MATRIZ_PROTECCION_DATOS.md` conservan el texto histórico «preparado, no ejecutado»; este documento prevalece. Las cifras (RTO ≤ 4 min 45 s, antigüedad ≈ 7 min) provienen de esa salida y no pueden recomprobarse porque la tabla temporal fue eliminada. No se compara integridad, ni se equipara la antigüedad del punto con pérdida de datos.

**Drill de aislamiento (2026-12-02):** ejecutado con Gate; ver `EVIDENCIA_DRILL_AISLAMIENTO_Q34.md` (207 sondeos del cliente de toda la ejecución, todos 200; backend: 253 solicitudes en la ventana, 0 con ≥ 500; drenado 33 s, recuperación 5 s; la recuperación automática del script no es una garantía). Q34 cumple el criterio literal (drill AWS + restore con Gate + RTO/RPO ratificados).

## Q21 — Eliminación de cuenta

Ver `EVIDENCIA_CERT_75_V0240.md`. Resumen: sintética A purgada (`PURGED`, 136 registros, 1 `DELETION_CONTROL` con expiración a 90 días), ≈ 3 min 20 s; reserva EMAIL liberada; colas y punteros limpios; B intacta. Limitaciones: backups/PITR de DynamoDB (35 d) y logs de aplicación (7 d) conservan trazas hasta caducar; el aviso v3 fue aprobado por el administrador sin revisión legal profesional ni atribución de consentimientos históricos.

## Q24 — WAF (ventana de observación)

- WebACL `nexum-h08i-api` (CloudFront, us-east-1): `rate-limit-ip` en `Count`; `common` y `bad-inputs` con `OverrideAction=Count`; acción por defecto `Allow`. **Sin Block.**
- **Cronología verificada:** log group `aws-waf-logs-nexum-h08i` creado **2026-12-01T13:35:13Z** (`creationTime` 1796132113762 ms; una versión previa de este documento indicaba 13:55Z por un error de conversión); primer registro 13:40:53Z (posterior a la creación); último registro de la consulta 19:55:25Z. Retención 7 d, sin KMS. Campos redactados: `QueryString` y 3 cabeceras.
- **Consulta completa** (CloudWatch Logs Insights sobre todo el log group, 660 registros escaneados = todos): 660 `ALLOW` con `terminatingRuleId=Default_Action`; **0** registros con `nonTerminatingMatchingRules` no vacío (verificado con expresión regular sobre el mensaje, que incluye los arreglos por grupo de reglas); los dos grupos administrados y `rate-limit-ip` aparecen evaluados en cada registro, sin coincidencias. Las métricas `AWS/WAFV2` no se usaron (sin datos con las dimensiones consultadas): la afirmación se limita a estos 660 registros.
- Ventana de 24–72 h: **mínimo 2026-12-02T13:35Z** (24 h); máximo de la ventana 2026-12-04T13:35Z (72 h). Aún no cumplida: **no se declara acreditado**. La observación continúa durante la auditoría.
- Block no se activa (impacto potencial en Android y redes CGNAT). El PASS pleno del control exige modo bloqueo; con Count la proyección máxima es PARTIAL.

## Q3, Q21 y Q28 — determinación frente a los criterios originales

| Q | Criterio original (corrección en `AUDITORIA…`/`RUTA…`) | Cumplido | No cumplido / limitación | Clasificación |
|---|---|---|---|---|
| Q3 | mutación real con umbral y presupuesto en CI sobre `internal/domain/money` | `mutacion_go.py` en CI con umbral 0.8: 5/5 mutantes muertos, `MUTACION_REAL_PASS`; cobertura 92.3 % | solo `money.go` y 5 mutantes; resto de paquetes sin mutar (`BLOCKED_TECNICO_MUTACION`); no es `gremlins` | conservador PARTIAL; PASS por criterio literal (escenario B) a juicio del auditor |
| Q21 | re-medir `PURGED`, política de backups, ítems históricos, aviso v3 | `PURGED` medido (≈ 3 min 20 s, 136 registros); sesiones, reserva EMAIL, colas, B intacta | sin política formal de backups/PITR para datos purgados; ítems históricos sin puntero solo caducan por TTL; aviso v3 sin revisión legal profesional | PARTIAL |
| Q28 | aviso v3 publicado con Gate y los 2 escenarios Android pendientes | E015 PASS con SHA-256 aprobado; E059–E063 con FCM real en emulador (push antes de revocar; sin entrega posterior por ADB) | RC≠0 del harness por `PURGED` (E014); E060 sin recibo del receptor FCM automático | conservador PARTIAL; PASS por criterio literal (escenario B) a juicio del auditor |

## Anexo Q6 — rutas, bytes y SHA-256 completos (grupos B1, B2 y C)

Grupo A ya saneado (14/14); se omite. Solo rutas, bytes y hashes; sin valores.

### Grupo B1 — Retirada + vigente: rotacion Redis (planes ya aplicados) (7 archivos)

| Ruta | Bytes | SHA-256 |
|---|---:|---|
| `C:\Nexum-Custodia\H09-REDIS-ROT-20261130\faseD-v2.tfplan` | 278857 | `a08a5cb26a39cfe24138625ce3704ba9e48166f7b374af90f955587157bc3902` |
| `C:\Nexum-Custodia\H09-REDIS-ROT-20261130\faseD-v4.tfplan` | 280243 | `9d998fe674b58f24c83878399f57f66739db189a7bbebffadd28fc9a31352699` |
| `C:\Nexum-Custodia\H09-REDIS-ROT-20261130\faseD-v5.tfplan` | 279557 | `bfc53f4e64253199c23ecfd90435b6840f308206c1803cb57b5c31ae2eb09750` |
| `C:\Nexum-Custodia\H09-REDIS-ROT-20261130\faseD-v6-20261130.tfplan` | 280509 | `dff8fd1ad8b77aa641a47a51372b847ee93b523cc38ee884a6d6699d8056c67b` |
| `C:\Nexum-Custodia\H09-REDIS-ROT-20261130\faseD.tfplan` | 278856 | `d0523decc91133988621a013d94b714a1cba7fc4f3703577acc47950985ec15b` |
| `C:\Nexum-Custodia\H09-REDIS-ROT-20261130\redis-rot-a.tfplan` | 278778 | `69413a9581dc92c41045dde8b332e23257faf0b6209a6ccf0dbe25f40153193a` |
| `C:\Nexum-Custodia\H09-REDIS-ROT-20261130\redis-rot-a2.tfplan` | 279875 | `7084a9da003d565d54f63ab3fe96604a7b1d287a72947881f2fd90e1f8feda7b` |

### Grupo B2 — Retirada + vigente: planes del release v0.23.0 / LT29 (evidencia de apply vigente) (5 archivos)

| Ruta | Bytes | SHA-256 |
|---|---:|---|
| `C:\Nexum-Custodia\H09-RELEASE-v0230-20261130\h09-iam-v4.tfplan` | 281943 | `891fba42cc7a595a835ffde16c988966a9b1834d60c65d1a5d597246c9d44df9` |
| `C:\Nexum-Custodia\H09-RELEASE-v0230-20261130\h09-iam-v4b.tfplan` | 281030 | `5eab5555b28ea0ab4dfcdf65dc41acdaaaa5ce24afc70d81fde99e95b1dc1dfb` |
| `C:\Nexum-Custodia\H09-RELEASE-v0230-20261130\h09-lt29.tfplan` | 291555 | `4d181df125f0d77b1b0da28ee277096b46ed4b2514106e128ae8c5095f52f220` |
| `C:\Nexum-Custodia\H09-RELEASE-v0230-20261130\h09-v0230b.tfplan` | 293015 | `f3f7e4f723c138aba7b3bcd3400bd75d5539eb2950e5a2c3b1d7a81ade729189` |
| `C:\Nexum-Custodia\H09-RELEASE-v0230-20261130\h09-v0230c.tfplan` | 293051 | `20d39aaf1d202f6e571e490f2f9b630000b143fff3395e470537ef0f4b79b240` |

### Grupo C — Vigente solamente: plan HA historico (HA pospuesto, no reutilizable) (1 archivos)

| Ruta | Bytes | SHA-256 |
|---|---:|---|
| `C:\Nexum-Custodia\H09-REDIS-ROT-20261130\ha-redis-20261130.tfplan` | 285706 | `a8c9b7efbaa7d78a7e599bc28a90d9eae304c441fbb64c39128f48e4adb964fa` |
