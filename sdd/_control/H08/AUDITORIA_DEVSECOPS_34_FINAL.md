# Auditoría DevSecOps — 34 preguntas de control (reconstrucción)

| Campo | Valor |
|---|---|
| Documento | `sdd/_control/H08/AUDITORIA_DEVSECOPS_34_FINAL.md` |
| Base | `main` `24cf537605ad3d91f81b30c470ae117c3c4e88ae` (2026-11-30) |
| Release de referencia | `v0.22.1+eb77efa67bcf` (LT28) |
| Puntuación | **74/100** |
| Estados vigentes | **20 PASS · 12 PARTIAL · 2 FAIL** |
| Estados originales | 20 PASS · 11 PARTIAL · 3 FAIL (Q6 pasa de FAIL a PARTIAL) |

> **Naturaleza de este documento.** Las 34 preguntas **no son un documento oficial
> del profesor**: son una **reconstrucción** del cuestionario de control que usó el
> agente auditor DevSecOps en la sesión interna del 2026-11-30. El cuestionario no
> existía como archivo en el repositorio; se recuperó del registro de esa sesión y
> se contrastó con el estado real del repositorio. No se presenta como rúbrica
> oficial, certificación, pentest ni auditoría externa.

## 1. Puntuación por dimensión

| # | Dimensión | Puntos | Máx. | Evidencia principal / deducción |
|---|---|---:|---:|---|
| 1 | SAST / SCA | 9 | 10 | gosec, staticcheck, govulncheck, Semgrep, SBOM, fuzz y cobertura 90 %; resta mutation testing bloqueado |
| 2 | Gestión de secretos | **8** | 10 | gitleaks sobre historial + 23 allowlists acotadas + baseline; **revocación Redis ejecutada** (PasswordCount=1, credencial retirada, plan sin drift); resta limpieza de JSON/tfvars e inventario/calendario |
| 3 | Seguridad IaC / cloud | 8 | 10 | Trivy HIGH/CRITICAL, escáner DevSecOps, 4 excepciones justificadas, plan guard (58 pruebas); sin CloudTrail/GuardDuty/Config ni drift automatizado |
| 4 | Autenticación / sesión | 9 | 10 | Argon2id acotado, RS256 con keyring, replay y revocación de familia verificados en AWS, `sessionEpoch`, logout entre nodos, fail-closed |
| 5 | Validación API | 9 | 10 | Binding estricto, límite de bytes, idempotencia + 409, 404 homogéneo, cuotas por ruta, paridad OpenAPI y breaking changes |
| 6 | Protección de datos | 7 | 10 | SSE, Block Public Access, versionado, deletion protection, E014 `PURGED`, redactor; sin CMK de datos, restore no ejecutado y aviso E015 no conforme |
| 7 | Red / TLS | 4.5 | 10 | Subredes privadas, ALB interno, VPC Origin, sin IPv4 pública/NAT; TLSv1 y WAF en Count sin logging |
| 8 | Pruebas / verificación | 7.5 | 10 | 74/75 certificados, `-race`, integración, fuzz, ~1 500 pruebas; DAST no bloqueante y sin pentest |
| 9 | CI/CD / gobierno | 7 | 10 | 12 jobs, quality gate, acciones por SHA, SBOM+SLSA, ruleset, tag/Release; CD no automatizado y 0 revisores obligatorios |
| 10 | Observabilidad / respuesta | 5 | 10 | 16 alarmas, SNS+KMS con entrega verificada y recepción confirmada; pipeline de logs roto (`logs describe-log-streams=[]`) |
| | **Total** | **74** | **100** | |

### 1.1 Delta frente a 73/100

La medición anterior documentada era **73/100** con la distribución
`D1 9 · D2 6 · D3 8 · D4 9 · D5 9 · D6 7 · D7 4 · D8 8 · D9 7 · D10 6`.
La auditoría propia de esta sesión partió de **72/100** (D7 4.5, D8 7.5, D10 5).
Con la **revocación de la credencial Redis ejecutada el 2026-11-30**:

- **D2 Secretos: 6 -> 8 (+2)**. Ya no hay una credencial comprometida activa:
  `PasswordCount=1`, la contraseña anterior fue retirada y el plan
  `-detailed-exitcode=0` no muestra drift; la app sigue funcional. Quedan tareas
  de higiene (borrar los JSON de planes y el tfvars histórico) e inventario/
  calendario de rotación para JWT, cursor, SES y FCM.
- **D7 Red/TLS: 4 -> 4.5 (+0.5)** por la WAF aplicada y asociada, aunque sus tres
  reglas siguen en `Count` y sin logging.
- **D8 Pruebas: 8 -> 7.5 (−0.5)** porque DAST no es required check y no tiene
  evidencia de run verde; E015 sigue `CONTENT_MISMATCH`.
- **D10 Observabilidad: 6 -> 5 (−1)** porque la entrega SNS está verificada, pero
  el pipeline de logs sigue roto: no hay streams de las EC2 y
  `nexum-h08i-logs-sin-eventos` está en `ALARM`.

Resultado: **73 + 2 + 0.5 − 0.5 − 1 = 74/100**. La cifra 84/100 no es
reproducible: contaba TLS sin comprobar que el mínimo real era TLSv1, WAF como
control cuando era una excepción, alertas sin entrega y es anterior a los defectos
D-429/E026/E047/E050/E051.

## 2. Las 34 preguntas

Convención: **PASS** = control ejecutado y evidencia localizable; **PARTIAL** =
control existe pero falta una condición; **FAIL** = control exigible no cumplido.
No se otorgan puntos por documentación sin control verificable.

### D1 — SAST / SCA

| # | Pregunta | Estado | Evidencia verificable | Qué falta para PASS |
|---|---|---|---|---|
| Q1 | ¿El pipeline bloquea el merge ante hallazgos SAST/SCA? | **PASS** | `.github/workflows/go-backend.yml`: jobs `seguridad` (gosec v2.30.0, staticcheck v0.8.2, govulncheck v1.9.0) y `sast-semgrep` (Semgrep 1.184.0 con `--error`), `quality-gate` depende de ambos y `ci-success` de `quality-gate`. | — |
| Q2 | ¿Hay pruebas negativas que demuestren que los escáneres detectan? | **PASS** | `tests/fixtures/security/gosecinseguro` + `herramientas/verificar_fixture_gosec.py`; `herramientas/semgrep/fixtures/inseguro` + `verificar_fixture_semgrep.py`; `tests/fixtures/iac/inseguro` + `verificar_fixture_iac.py`. | — |
| Q3 | ¿Se cubre fuzz/mutación/cobertura como control de seguridad? | **PARTIAL** | Fuzz 20 s (`FuzzBindJSON`), cobertura de dominio 90 % (`cobertura_dominio.py`); mutación **`BLOCKED_TECNICO_MUTACION`** documentada. | Mutation testing real o cobertura orientada a seguridad; no solo cobertura de negocio. |

### D2 — Gestión de secretos

| # | Pregunta | Estado | Evidencia verificable | Qué falta para PASS |
|---|---|---|---|---|
| Q4 | ¿Escaneo de secretos sobre árbol e historial con fallo bloqueante? | **PASS** | Job `secretos`: gitleaks v8.30.1, `fetch-depth: 0`, `--baseline-path`, `--redact`, `--exit-code 1`; corre con `if: !cancelled()`. | — |
| Q5 | ¿Las excepciones están acotadas y probadas para no ocultar credenciales nuevas? | **PASS** | `.gitleaks.toml`: allowlists dentro de la regla, `condition="AND"`, ruta + valor exactos; baseline revisado; `herramientas/tests/test_gitleaks_config.py` (19 pruebas). Reserva: 23 allowlists son deuda de mantenimiento. | — |
| Q6 | ¿Existe inventario, rotación y revocación de secretos, y se rotó el secreto expuesto? | **PARTIAL** (era **FAIL**) | **2026-11-30:** revocación Redis ejecutada; `PasswordCount=1`; credencial comprometida retirada; `terraform plan -detailed-exitcode=0` sin drift; app funcional. Contención previa: Git sin coincidencias, custodia con herencia bloqueada. | Borrar los 5 JSON de planes y el `fase-base.tfvars` histórico; inventario con dueño/fecha; rotación programada de JWT, cursor, SES y FCM; dejar el incidente formalmente cerrado. |

### D3 — Seguridad IaC / cloud

| # | Pregunta | Estado | Evidencia verificable | Qué falta para PASS |
|---|---|---|---|---|
| Q7 | ¿Escaneo IaC bloqueante con excepciones justificadas y prueba negativa? | **PASS** | Trivy 0.76.2 HIGH/CRITICAL en el job `iac`; `.trivyignore.yaml` con 4 excepciones (AWS-0054 D2; AWS-0132 ×3 SSE-S3); `verificar_iac_devsecops.py` (SG/IAM/S3/state); fixture negativo. | — |
| Q8 | ¿Un plan destructivo o incompleto se detecta antes del apply? | **PARTIAL** | `herramientas/verificar_plan_h09.py`, fallo cerrado, 58 pruebas; detectó el plan que habría destruido la CMK; exige dos var-files, SHA y plan. | Conectarlo a un wrapper único de apply (p. ej. `nexum_apply.ps1`) y prohibir `terraform apply` directo; hoy su uso depende del operador. |
| Q9 | ¿IAM de mínimo privilegio y sin wildcards, con condiciones? | **PASS** | `infra/terraform/modules/iam/main.tf`: DynamoDB sin `Scan`, `LeadingKeys` + `Null:false`, validaciones `!strcontains(arn,"*")`; SES `identity/*` con `ses:FromAddress`. | — |

### D4 — Autenticación / sesión

| # | Pregunta | Estado | Evidencia verificable | Qué falta para PASS |
|---|---|---|---|---|
| Q10 | ¿Hashing de contraseñas robusto y acotado contra DoS? | **PASS** | `internal/infrastructure/security/hasher.go`: Argon2id m=64 MiB, t=3, p=2, sal 16 B; límites 8–256 MiB y 1–10 iteraciones; corrección G115. | — |
| Q11 | ¿JWT asimétrico con validación estricta? | **PASS** | RS256, keyring por `kid`, validación `iss/aud/exp/iat/nbf`, rechazo de `alg=none` y firma manipulada; pruebas unitarias de seguridad. | — |
| Q12 | ¿Rotación de refresh con detección de replay y revocación de familia? | **PASS** | `TestRefreshTokenReplayFamilyRevocation`; E003 verificado por HTTPS real en AWS: replay 409, familia revocada 401, aislamiento 200. | — |
| Q13 | ¿Logout/revocación global y consistente entre nodos? | **PASS** | E004 204 + 401 verificado; `sessionEpoch`/claim `epo` en `token.go`; middleware valida sesión; `ConditionCheck` atómico; prueba de dos nodos lógicos. | — |

### D5 — Validación API

| # | Pregunta | Estado | Evidencia verificable | Qué falta para PASS |
|---|---|---|---|---|
| Q14 | ¿Binding estricto (campos desconocidos, tamaño, tipos)? | **PASS** | `internal/transport/http/binding.go`: `DisallowUnknownFields`, `MaxBytesReader`; pruebas de campo desconocido y cuerpo >1 MB. | — |
| Q15 | ¿Idempotencia en mutaciones y conflicto si cambia el payload? | **PASS** | A-070; `RequireIdempotencyKey`; pruebas de concurrencia y 409 con payload distinto; E028/E033/E039/E044 verificados. | — |
| Q16 | ¿Autorización por recurso e imposibilidad de enumeración (IDOR)? | **PASS** | 404 homogéneo, pruebas adversariales, aislamiento A/B en E028/E029/E038/E046; usuario B intacto. | — |
| Q17 | ¿Cuotas por usuario/IP distribuidas, fail-closed en auth y XFF no falsificable? | **PARTIAL** | `LimitadorRuta` + Redis; D-429 corregido; `clientip.go` con política XFF desplegada en v0.22.1. | El `middleware.RateLimiter` heredado sigue sin cablear (D-100-01/02); falta verificar XFF de extremo a extremo en AWS. |
| Q18 | ¿Contrato OpenAPI validado, paridad y breaking changes bloqueantes? | **PASS** | Job `contratos`: `validar_h06.py` (75 operaciones), paridad YAML/JSON, `comparar_contrato_api.py` contra `origin/main` con excepciones solo por RFC aprobada. | — |

### D6 — Protección de datos

| # | Pregunta | Estado | Evidencia verificable | Qué falta para PASS |
|---|---|---|---|---|
| Q19 | ¿Cifrado en reposo con claves gestionadas/CMK y rotación? | **PARTIAL** | DynamoDB SSE AWS-managed; S3 AES256 en secretos/artefactos; CMK solo para alertas; 4 excepciones Trivy AWS-0132 justificadas. | CMK para datos con rotación (coste) o aceptación formal ratificada. |
| Q20 | ¿Backups/PITR y restauración comprobada? | **PARTIAL** | PITR `true` por defecto, deletion protection aplicada; `RTO_RPO_PENDING_HUMAN_APPROVAL`; restore AWS `NOT_RUN`. | Drill de restore real, medición RTO/RPO y ratificación humana. |
| Q21 | ¿Borrado de cuenta con revocación y purga verificable? | **PARTIAL** | E014 `PURGED` 42/42 histórico; tombstone + `sessionEpoch`; 401 posterior; purga asíncrona verificada. | Re-medir `PURGED` tras #145; política de backups; ítems históricos sin puntero solo caducan por TTL; aviso v3 legal. |
| Q22 | ¿Minimización/redacción y datos sensibles fuera de logs? | **PASS** | `redactor.go` (Bearer/JWT/tarjeta/claves), pruebas de logs sin secretos, respuestas no ecoan contraseña; email en claro solo en perfil (dato necesario). | — |

### D7 — Red / TLS

| # | Pregunta | Estado | Evidencia verificable | Qué falta para PASS |
|---|---|---|---|---|
| Q23 | ¿TLS 1.2+ en el borde? | **FAIL** | `WAF_TLS_H09_DECISION.md` §4.1: CloudFront `MinTLS=TLSv1`; sin ACM (`[]`) ni Route53 (`[]`); TLS 1.2 **NO VIABLE** sin comprar dominio. | Dominio propio + certificado ACM us-east-1 + `TLSv1.2_2021` + verificación empírica; requiere decisión de gasto. |
| Q24 | ¿WAF/perímetro en modo bloqueo con logging? | **PARTIAL** | WebACL aplicada y asociada; 3 reglas en `Count`; `waf_rate_limit_bloquea=false`; sin logging WAF; 0 `CountedRequests`. | Tráfico base + transición a Block por regla con rollback + logging WAF con redacción `authorization`. |
| Q25 | ¿Segmentación, origen privado y ausencia de exposición? | **PASS** | Subredes privadas, ALB interno, prefijo CloudFront `pl-b6a144df`, VPC Origin, sin IPv4 pública ni NAT, SG en cadena; Redis solo desde backend. | — |

### D8 — Pruebas / verificación

| # | Pregunta | Estado | Evidencia verificable | Qué falta para PASS |
|---|---|---|---|---|
| Q26 | ¿Pruebas unitarias/integración/seguridad con `-race` y fuzz en CI? | **PASS** | Job `calidad`: `go test ./...`, `-race` en cmd/unit/security, fuzz 20 s; job `integracion`: capas reales con `-race` y binario sondado por TCP. | — |
| Q27 | ¿DAST real y bloqueante? | **PARTIAL** | `.github/workflows/dast.yml`: ZAP 2.17.0 fijado por SHA, harness loopback, JWT sintético, falla cerrado ante riesgo alto. | No es required check y no hay evidencia de un run verde; añadirlo a los checks obligatorios tras el primer PASS. |
| Q28 | ¿Certificación HTTP real de los 75 endpoints? | **PARTIAL** | `MATRIZ_CERTIFICACION_75_FINAL.md`: 74/75 PASS; E015 `CONTENT_MISMATCH`; evidencia productiva v0.21.2/v0.21.1. | Publicar aviso v3 con Gate legal y certificar los 2 escenarios Android pendientes (push real y dispositivo revocado). |

### D9 — CI/CD / gobierno

| # | Pregunta | Estado | Evidencia verificable | Qué falta para PASS |
|---|---|---|---|---|
| Q29 | ¿Pipeline fail-closed con acciones fijadas, permisos mínimos, SBOM y procedencia? | **PASS** | `go-backend.yml`: 45 `uses` fijados por SHA, `permissions: contents:read + actions:read`, quality gate, SBOM syft, atestación SLSA en dos jobs. | — |
| Q30 | ¿Protección de rama sin bypass y release trazable? | **PASS** | Ruleset `main-protegida-h09` (id 28272257), `bypass_actors=[]`, 13 checks, `strict=true`, conversaciones resueltas; tag anotado `v0.22.1+eb77efa67bcf` y GitHub Release con 4 assets y SHA-256. Reserva: 0 revisiones obligatorias (gobierno unipersonal) y sin firmas. | — |
| Q31 | ¿CD automatizado con OIDC/entorno protegido? | **FAIL** | `cd-backend.yml` existe pero `CD_HABILITADO` pendiente; sin entorno `aws-deploy`; `iam:CreateOpenIDConnectProvider` denegado por SCP `p-ys0pa0u8`; despliegue asistido manual. | Proveedor OIDC (bloqueado por SCP) o pipeline asistido documentado, auditado y con Gate por SHA como sustituto formal. |

### D10 — Observabilidad / respuesta

| # | Pregunta | Estado | Evidencia verificable | Qué falta para PASS |
|---|---|---|---|---|
| Q32 | ¿Alarmas con acciones y entrega verificada? | **PASS** | 16 alarmas; SNS+KMS; `describe-alarm-history` con `Successfully executed action`, `actionState=Succeeded`, `error=null`; recepción Gmail confirmada por el responsable (`CONFIRMO_RECEPCION_CORREO_SNS_H09`). | — |
| Q33 | ¿Logs/métricas/trazas operativos y sin PII? | **PARTIAL** | Redacción PII PASS; 4 metric filters y dashboard; **pero** `logs describe-log-streams=[]`, `logs-sin-eventos` en ALARM, sin WAF logging; agente journald implementado pero no desplegado. | Apply del Launch Template con agente CloudWatch + instance refresh + verificar streams de ambas EC2. |
| Q34 | ¿Runbooks, rollback y drills ejecutados? | **PARTIAL** | 12 runbooks (I-140), plan de rollback, 12 drills: 6 `LOCAL_PASS`, 5 `NOT_RUN_AWS`, 1 `BLOCKED_DEPENDENCY`; sin drill AWS ni restore. | Ejecutar al menos un drill AWS (aislar instancia) y el restore con Gate; ratificar RTO/RPO. |

## 3. Los 3 FAIL originales y los 11 PARTIAL originales

### 3.1 FAIL originales

| # | Tema | Estado 2026-11-30 | Qué falta |
|---|---|---|---|
| Q6 | Rotación/revocación de secretos | **PARTIAL** (revocación Redis ejecutada) | Borrar JSON/tfvars históricos; inventario/calendario; rotar JWT/cursor/SES/FCM; cierre formal del incidente. |
| Q23 | TLS 1.2+ | **FAIL** | Dominio + ACM + `TLSv1.2_2021`; decisión de gasto. |
| Q31 | CD con OIDC/entorno | **FAIL** | OIDC (bloqueado por SCP) o CD asistido formalizado. |

**Estado vigente: 2 FAIL (Q23, Q31) y 12 PARTIAL (los 11 originales + Q6).**

### 3.2 PARTIAL originales

Q3 (mutation real), Q8 (wrapper de apply), Q17 (limitador heredado/XFF), Q19
(CMK de datos), Q20 (restore/RTO), Q21 (purga histórica/backups/aviso v3), Q24
(WAF Block/logging), Q27 (DAST required + run verde), Q28 (E015 y Android),
Q33 (streams de logs), Q34 (drills AWS/restore). Q6 se suma tras bajar de FAIL.

## 4. Límites y veracidad

- **No** se declara certificación PCI, ISO 27001, SOC 2, banca ni pentest.
- **No** se declara aceptación Android: el equipo móvil no ha certificado push
  real ni dispositivo revocado.
- **No** se declara `AWS_DEPLOYED` para los cambios de H09-2/H09-1 pendientes de
  apply; la release productiva es `v0.22.1+eb77efa67bcf`.
- La evidencia de la revocación Redis es la reportada por el responsable en esta
  sesión (2026-11-30), no una lectura AWS ejecutada por este documento.
- Las 34 preguntas son una **reconstrucción** del cuestionario interno, no una
  rúbrica oficial del profesor.

## 5. Referencias

- `memoria.md` (H09, H09-90, H09-90+).
- `sdd/_control/H08/WAF_TLS_H09_DECISION.md`.
- `sdd/_control/H08/H09_3_SNS_KMS_ALARMAS.md`.
- `sdd/_control/H08/H09_90_CIERRE_CONTROLES.md`.
- `sdd/_control/H08/MATRIZ_CERTIFICACION_75_FINAL.md`.
- `sdd/_control/H08/MATRIZ_ESCANEOS.md`.
- `.github/workflows/go-backend.yml`, `.github/workflows/dast.yml`.
- `tests/security/`, `herramientas/tests/`, `infra/terraform/`.
