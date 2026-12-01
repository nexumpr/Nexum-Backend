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

**Condiciones del Gate de saneamiento (si se aprueba):** borrado por rutas exactas con verificación previa de SHA-256 (igual que el grupo A), CSV de ejecución, sin tocar el contexto vigente ni `C:\Nexum-Custodia\H09-CERT-V0240` (cuentas sintéticas DPAPI) ni el bundle v5. No se declara «saneamiento integral».
**Inventario/calendario de secretos pendiente de formalizar:** JWT, cursor, SES, FCM (dueño, fecha de rotación). No se rota nada sin Gate.

## Q17 — Cuotas

Evidencia en producción durante la certificación: registro 5 solicitudes/15 min por origen (el 6.º → 429), cuota por usuario en E010/E011/E005/E006 (ventana 15 min). Brecha residual: prueba E2E de `X-Forwarded-For` falsificado contra AWS (no ejecutada).

## Q19 — Cifrado (hechos reales, 2026-12-01)

| Recurso | Reposo | Tránsito | Tipo de clave | Estado |
|---|---|---|---|---|
| DynamoDB `NEXUM_CORE_H08I` | SSE-KMS | TLS (SDK) | Clave **administrada por AWS** (`KeyManager=AWS`, rotación anual automática, `Enabled`); **no** CMK propia | acreditado (con limitación) |
| ElastiCache Redis `nexum-h08i-redis` | `AtRestEncryptionEnabled=true` | `TransitEncryptionEnabled=true`, modo `required` | sin `KmsKeyId` (clave de servicio) | acreditado; sin HA (Multi-AZ/failover deshabilitados, decisión vigente) |
| S3 artefactos y secretos | SSE `AES256` (SSE-S3) | TLS; Block Public Access | administrada por S3 | acreditado |
| CloudWatch Logs `/nexum/h08i/backend` y `aws-waf-logs-…` | sin KMS; retención 7 d | TLS | — | parcial |
| Borde CloudFront | — | `MinTLS=TLSv1` (sin dominio/ACM) | — | FAIL (Q23) |
No se introduce CMK, rotación ni reinicios solo para puntuar; requiere aceptación formal o decisión de coste.

## Q20 / Q34 — Recuperación ante desastres

| Concepto | Valor | Naturaleza |
|---|---|---|
| Restore PITR ejecutado (tabla temporal) | RTO **observado** ≤ 4 min 45 s | observación única |
| Antigüedad del punto de recuperación | ≈ 7 min | antigüedad del snapshot; **no** equivale a pérdida de datos |
| Tabla temporal | eliminada y verificada | acreditado |
| Integridad del restore | parcial (sin comparación completa de datos) | no declarada completa |
| Objetivos propuestos | **RTO ≤ 30 min, RPO ≤ 15 min** | propuesta; **pendiente de ratificación humana (Gate)** |
Evidencia primaria: salida de la ejecución del 2026-12-01 (sesión) y procedimiento `DRILL_RESTORE_PITR.md`; falta una copia sanitizada versionada de la salida del restore.

## Q21 — Eliminación de cuenta

Ver `EVIDENCIA_CERT_75_V0240.md`. Resumen: sintética A purgada (`PURGED`, 136 registros, 1 `DELETION_CONTROL` con expiración a 90 días), ≈ 3 min 20 s; reserva EMAIL liberada; colas y punteros limpios; B intacta. Limitaciones: backups/PITR de DynamoDB (35 d) y logs de aplicación (7 d) conservan trazas hasta caducar; el aviso v3 fue aprobado por el administrador sin revisión legal profesional ni atribución de consentimientos históricos.

## Q24 — WAF (ventana de observación)

- WebACL `nexum-h08i-api` (CloudFront, us-east-1): `rate-limit-ip` en `Count`; `common` y `bad-inputs` con `OverrideAction=Count`; acción por defecto `Allow`. **Sin Block.**
- Logging activo desde **2026-12-01T13:55:13Z** (creación del log group `aws-waf-logs-nexum-h08i`, retención 7 d, sin KMS); campos redactados: `QueryString` y 3 cabeceras.
- Acumulado hasta 19:35Z (≈ 5 h 40 min): **635 peticiones**, todas `ALLOW`; **0** coincidencias de reglas Count (`nonTerminatingMatchingRules`); primera petición registrada 13:40Z.
- Ventana de 24–72 h: **mínimo 2026-12-02T13:55Z** (24 h); máximo de la ventana 2026-12-04T13:55Z (72 h). Aún no cumplida: **no se declara acreditado**.
- Block no se activa automáticamente (impacto potencial en Android y redes CGNAT). El PASS pleno del control exige modo bloqueo; con Count la proyección máxima es PARTIAL.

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
