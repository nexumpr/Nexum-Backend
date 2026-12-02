# Matriz final para la auditoría independiente DevSecOps (34 controles) — H09

| Campo | Valor |
|---|---|
| Documento | `sdd/_control/H09/MATRIZ_AUDITORIA_FINAL_H09.md` |
| Fecha | 2026-12-01 (tarde, UTC-6) |
| Release productiva | `v0.24.0+2736ad7c91ad` · LT30 · ASG 2/2/2 · bundle de secretos v5 |
| Rúbrica y modelo | `sdd/_control/H08/AUDITORIA_DEVSECOPS_34_FINAL.md` y `sdd/_control/H08/RUTA_90_H09F.md` (sin cambios de preguntas, dimensiones ni pesos) |
| Naturaleza | Proyección **no oficial** preparada por Claude Code. La puntuación oficial la emite OpenCode/DeepSeek. |

**Modelo (de `RUTA_90_H09F.md`):** puntos por pregunta = 10 / nº de preguntas de la dimensión; PASS = 100 %, PARTIAL = 50 %, FAIL = 0 %. Un control solo es PASS con evidencia ejecutada y localizable.
**Límites:** no se declara cumplimiento bancario, PCI, ISO 27001, SOC 2 ni pentest. Una puntuación alta no implica cumplimiento regulatorio.

## Puntuación proyectada

Desglose conservador (actualizado tras el drill Q34 del 2026-12-02): **25 PASS · 8 PARTIAL · 1 FAIL** (34 preguntas). Q34 pasa a PASS por evidencia ejecutada (`EVIDENCIA_DRILL_AISLAMIENTO_Q34.md`, +1.67) y Q17 ya lo era desde el 2026-12-01 (+1.00).

| Escenario | Total | Criterio |
|---|---:|---|
| **A. Conservadora (la que se sostiene hoy)** | **84.57 / 100** | PASS solo con evidencia completa y sin dudas de alcance; PARTIAL: Q3, Q6, Q19, Q20, Q21, Q24, Q28, Q31; FAIL: Q23 |
| A con el sesgo de la rúbrica original (−1.25) | 83.32 | la auditoría original puntuaba 1.25 por debajo del modelo |
| **B. Criterios originales cumplidos hoy** (A + Q3 +1.67, Q6 +1.67, Q19 +1.25, Q20 +1.25, Q28 +1.67) | **92.08** | cada pregunta contra la corrección literal de `AUDITORIA_DEVSECOPS_34_FINAL.md`/`RUTA_90_H09F.md`: Q3 mutación real con umbral en CI (5 mutantes, solo `money.go`); Q6 planes retirados + inventario/calendario (calendario propuesto, sin rotar; retenidos `state-eb77efa.json` y los 2 planes de v0.24.0); Q19 aceptación formal ratificada (sin CMK); Q20 restore real + RTO/RPO medidos y ratificados (integridad parcial); Q28 certificación con E014 y E060 por verificación externa |

**El 92.08 depende íntegramente de que el auditor acepte los cinco criterios literales de B**; la puntuación sostenible sin esa aceptación es la A (84.57, brecha de 5.43 a 90). Q21 (sin política formal de backups/PITR; aviso v3 sin revisión legal profesional), Q24 (el PASS exige Block; no se activa), Q23 (dominio + ACM) y Q31 (OIDC bloqueado por SCP) **no se cierran** y no se cuentan. No se modificó metodología, ponderaciones ni criterios.

## Cálculo por dimensión (conservador)

| Dim | Preguntas | PASS | PARTIAL | FAIL | Puntos |
|---|---|---:|---:|---:|---:|
| D1 SAST/SCA | Q1–Q3 | 2 | 1 (Q3) | 0 | 8.33 |
| D2 Secretos | Q4–Q6 | 2 | 1 (Q6) | 0 | 8.33 |
| D3 IaC/cloud | Q7–Q9 | 3 | 0 | 0 | 10.00 |
| D4 Autenticación | Q10–Q13 | 4 | 0 | 0 | 10.00 |
| D5 API | Q14–Q18 | 5 | 0 | 0 | 10.00 |
| D6 Datos | Q19–Q22 | 1 (Q22) | 3 (Q19, Q20, Q21) | 0 | 6.25 |
| D7 Red/TLS | Q23–Q25 | 1 (Q25) | 1 (Q24) | 1 (Q23) | 5.00 |
| D8 Pruebas | Q26–Q28 | 2 | 1 (Q28) | 0 | 8.33 |
| D9 CI/CD | Q29–Q31 | 2 | 1 (Q31) | 0 | 8.33 |
| D10 Observabilidad | Q32–Q34 | 3 | 0 | 0 | 10.00 |
| **Total** | 34 | **25** | **8** | **1** | **84.57** |

## Matriz de controles

Leyenda de ubicaciones: `AUD` = `sdd/_control/H08/AUDITORIA_DEVSECOPS_34_FINAL.md`; `RUTA` = `sdd/_control/H08/RUTA_90_H09F.md`; `CIERRE` = `sdd/_control/H09/CIERRE_CONTROLES_H09.md`; `CERT` = `sdd/_control/H09/EVIDENCIA_CERT_75_V0240.md`.

| Q | Requisito | Estado real | Evidencia verificable | Ubicación | Pts | Limitación / riesgo residual | Acción pendiente |
|---|---|---|---|---|---:|---|---|
| Q1 | CI bloquea SAST/SCA | PASS | jobs `seguridad`, `sast-semgrep`, quality gate; ruleset con 14 checks, `strict=true`, `bypass=[]` | `.github/workflows/go-backend.yml`, AUD | 3.33 | — | — |
| Q2 | Pruebas negativas de escáneres | PASS | fixtures gosec/semgrep/iac y verificadores | AUD, `tests/fixtures/security` | 3.33 | — | — |
| Q3 | Fuzz/mutación/cobertura | PARTIAL (conservador) | CI main 46657174998: `MUTACION_REAL_PASS` 5/5 mutantes muertos, umbral 0.8; cobertura de dominio 92.3 % (umbral 90); fuzz 21 s | `herramientas/mutacion_go.py`, `tests/unit/domain/money_mutacion_test.go`, CIERRE §Q3 | 1.67 | Mutación **solo** `internal/domain/money/money.go` (5 mutantes); los demás paquetes no se mutan (`BLOCKED_TECNICO_MUTACION`). No representa todo el backend | Ampliar alcance si se desea PASS pleno |
| Q4 | Secretos en árbol e historial | PASS | job `secretos`: gitleaks v8.30.1, `fetch-depth: 0`, todas las ramas remotas | `.github/workflows/go-backend.yml`, AUD | 3.33 | CI analiza TODAS las ramas remotas: un commit con falso positivo en una rama basta para fallar | Ver CIERRE §PR |
| Q5 | Excepciones acotadas | PASS | `.gitleaks.toml` allowlists por regla+ruta+valor (AND), baseline, pruebas | `.gitleaks.toml`, AUD | 3.33 | No se añadieron excepciones en este cierre | — |
| Q6 | Inventario, rotación, revocación | PARTIAL (conservador) · PASS por criterios originales (escenario B) | Revocación Redis ejecutada; planes retirados 27/27 (grupo A 14 + B1/B2/C 13, SHA-256 verificado, CSV en custodia); `INVENTARIO_SECRETOS_H09.md` con dueño, impacto y calendario | CIERRE §Q6, `INVENTARIO_SECRETOS_H09.md` | 1.67 | Retenidos a propósito `state-eb77efa.json` y los 2 planes de v0.24.0; fechas de última rotación de JWT/cursor/push/FCM «no constan»; calendario **propuesto, sin rotar** ni ratificar | Retirar lo retenido al cerrar la auditoría; ratificar el calendario |
| Q7 | IaC bloqueante | PASS | Trivy 0.76.2 HIGH/CRITICAL, 4 excepciones justificadas, escáner DevSecOps | AUD | 3.33 | — | — |
| Q8 | Plan destructivo detectado antes del apply | PASS | `herramientas/verificar_plan_h09.py` + `nexum_apply.ps1`: aplicaciones reales de hoy (LT30, WAF logging) con SHA-256, `PLAN_ACEPTADO`, sin `-auto-approve`/`-target`; plan de reconciliación `No changes` (138 no-op) | `herramientas/nexum_apply.ps1`, CERT, memoria.md CHECKPOINT | 3.33 | La ejecución depende del operador (mitigado por Gate de SHA) | — |
| Q9 | IAM mínimo privilegio | PASS | DynamoDB sin `Scan`, `LeadingKeys`+`Null`, ARN exactos de objetos S3 por release (+2 ARN en LT30) | `infra/terraform/modules/iam`, AUD | 3.33 | Rol de operador con privilegios elevados (hooks/Gates como defensa adicional) | — |
| Q10 | Hash de contraseñas | PASS | Argon2id 64 MiB/t=3/p=2 | AUD | 2.50 | — | — |
| Q11 | JWT asimétrico | PASS | RS256, keyring por `kid`, claims validados, `alg=none` rechazado | AUD | 2.50 | — | — |
| Q12 | Rotación de refresh + replay | PASS | E003 en v0.24.0 (replay 409, tokens nuevos) | CERT | 2.50 | — | — |
| Q13 | Revocación global | PASS | E004 y E014 en v0.24.0: access/refresh posteriores 401; `sessionEpoch` | CERT | 2.50 | — | — |
| Q14 | Binding estricto | PASS | `DisallowUnknownFields`, `MaxBytesReader`; E014 rechaza cuerpo ausente con 400 | AUD, CERT | 2.00 | — | — |
| Q15 | Idempotencia | PASS | E001/E010/E059/E065 con replay y 409 en v0.24.0 | CERT | 2.00 | — | — |
| Q16 | Autorización por recurso / IDOR | PASS | aislamiento A/B en E009, E060, E061, E014 (B intacta) | CERT | 2.00 | — | — |
| Q17 | Cuotas distribuidas, fail-closed, XFF | PASS | Cuotas reales en producción (registro 5/15 min → 429; E010/E011/E005/E006); 75/75 rutas con control; prueba activa del 2026-12-01: 5 × 401 y el 6.º **429** con `X-Forwarded-For` falsos distintos (el límite por IP se aplicó a la IP real); política de `clientip.go` | CIERRE §Q17, CERT | 2.00 | Probado el limitador de login; las demás rutas comparten la política pero no se probaron una a una | — |
| Q18 | OpenAPI y breaking changes | PASS | 75 operaciones (62 Bearer, 13 públicas); `validar_sdd_integral` PASS; certificación sin CONTRACT_MISMATCH | CERT | 2.00 | E062/E063/E014: el harness (no la API) divergía del contrato; corregido | — |
| Q19 | Cifrado en reposo con CMK y rotación | PARTIAL (conservador) · PASS por criterio original (escenario B) | DynamoDB con clave **administrada por AWS** (`KeyManager=AWS`, rotación anual automática), PITR y deletion protection; Redis cifrado en reposo y en tránsito (`required`) sin CMK; S3 SSE `AES256`; logs sin KMS (7 d); **aceptación formal ratificada** (2026-12-01) | CIERRE §Q19, `ACEPTACION_RIESGO_Q19_H09.md` | 1.25 | No hay CMK propia; la aceptación no declara cumplimiento regulatorio | Reevaluar a los 180 días o ante exigencia regulatoria |
| Q20 | Backups/PITR y restauración comprobada | PARTIAL (conservador) · PASS por criterios originales (escenario B) | Restore PITR real ejecutado (RTO observado ≤ 4 min 45 s; punto de recuperación de ≈ 7 min de antigüedad), tabla temporal eliminada; objetivos **ratificados** (`APRUEBO_OBJETIVOS_RTO_30MIN_RPO_15MIN_H09`: RTO ≤ 30 min, RPO ≤ 15 min) | CIERRE §Q20/Q34, `DRILL_RESTORE_PITR.md` | 1.25 | Integridad del restore **solo parcial** (sin comparación completa de datos); la antigüedad del punto no equivale a pérdida de datos; las observaciones no son los objetivos; la salida primaria del restore no tiene copia versionada | Copia sanitizada de la salida; comparación de integridad si se repite el drill |
| Q21 | Borrado de cuenta con purga verificable | PARTIAL (conservador) | E014 real sobre sintética A: 202, `sessionsRevoked`, login/access 401; `PURGED` a ≈ 3 min 20 s; 136 registros borrados, 1 `DELETION_CONTROL` restante (90 d); reserva EMAIL liberada; colas limpias; B intacta; atestación del administrador | CERT §Q21, CIERRE §Q21 | 1.25 | Backups/PITR y logs históricos no purgados; el harness no verifica `PURGED` en la misma llamada; aviso v3 aprobado por el administrador sin revisión legal profesional | Política de retención de backups |
| Q22 | Minimización/redacción | PASS | `redactor.go`; sin tokens/correos/contraseñas en evidencias | AUD, CERT | 2.50 | — | — |
| Q23 | TLS 1.2+ en el borde | **FAIL** | CloudFront con `MinTLS=TLSv1` (sin dominio propio/ACM) | AUD, `WAF_TLS_H09_DECISION` | 0 | Requiere dominio + ACM us-east-1 + decisión de gasto | Decisión de gasto |
| Q24 | WAF en bloqueo con logging | PARTIAL | Logging WAF activo: log group creado 2026-12-01T13:35:13Z, primera petición registrada 13:40:53Z; 660 peticiones, todas `ALLOW` por la acción por defecto, 0 con `nonTerminatingMatchingRules` no vacío (consulta de todo el log, no parcial); campos redactados (`QueryString`, 3 cabeceras); reglas en Count | CIERRE §Q24 | 1.67 | **Modo Block no activado** por decisión del administrador (CGNAT/Android); ventana 24–72 h aún no cumplida | Observación ≥ 24 h (mín. 2026-12-02T13:35Z); el PASS pleno exige Block |
| Q25 | Segmentación/origen privado | PASS | subredes privadas, ALB interno, VPC Origin, sin IPv4 pública | AUD | 3.33 | — | — |
| Q26 | Pruebas con `-race` y fuzz | PASS | CI `calidad`/`integracion` en main | `.github/workflows/go-backend.yml` | 3.33 | — | — |
| Q27 | DAST real y bloqueante | PASS | DAST ZAP en los 14 checks obligatorios del ruleset | ruleset `main-protegida-h09`, `.github/workflows/dast.yml` | 3.33 | Harness loopback, no pentest externo | — |
| Q28 | Certificación HTTP real de 75 endpoints | PARTIAL (conservador) | 74 PASS automáticos + E014 por HTTP y verificación externa atestada; 0 FAIL/CONTRACT_MISMATCH/CONTENT_MISMATCH; FCM real en emulador | CERT, `CERT_75_V0240_RESULTADOS.json` | 1.67 | Harness con RC≠0 (limitación de diseño); E060 por observación ADB, no por el JSONL del harness | — |
| Q29 | Pipeline fail-closed, SBOM, procedencia | PASS | acciones fijadas por SHA, permisos mínimos, SBOM, atestación | AUD | 3.33 | — | — |
| Q30 | Protección de rama sin bypass | PASS | ruleset 28272257, `bypass_actors=[]`, `strict=true` | AUD | 3.33 | 0 revisiones obligatorias (gobierno unipersonal) | — |
| Q31 | CD automatizado con OIDC | PARTIAL | `cd-backend.yml` solo `workflow_dispatch`; despliegue asistido real y gradual de v0.24.0 con Gates (refresh `e8e9071c…`). **E1 (2026-12-02):** proveedor OIDC creado en AWS (la SCP no lo bloquea) y environment `aws-deploy` configurado (revisor único `nexumpr`, solo `main`). **E2 (en PR):** workflow corregido, prueba OIDC de solo lectura aislada y verificadores con pruebas; CD **no ejecutado** y `CD_HABILITADO=false` | `CD_ASISTIDO_RELEASE_H09.md`, `CD_E2_PREPARACION.md` | 1.67 | Aprobación humana unipersonal (no cuatro ojos); sin rol de despliegue ni ejecución real; el CD completo solo se acreditaría promoviendo una release nueva | Gates IAM, prueba OIDC de solo lectura y promoción real |
| Q32 | Alarmas con entrega verificada | PASS | 16 alarmas, SNS+KMS, recepción confirmada | AUD | 3.33 | — | — |
| Q33 | Logs/métricas sin PII | PASS | logs estructurados, heartbeats de workers (`scheduler`, `purge`, `fcm_outbox`, `readall`) y trazas en las dos EC2; WAF logs activos | `sdd/_control/H08/CIERRE_H09F.md`, CIERRE §Q24 | 3.33 | Retención de logs de 7 d | — |
| Q34 | Runbooks, rollback y drills | PASS | Drill AWS de aislamiento de instancia (2026-12-02, con Gate): una instancia fuera del target group 151 s; 207 sondeos del cliente de toda la ejecución (línea base, aislamiento y recuperación) todos 200; en el backend, 253 solicitudes en la ventana, todas 200 y 0 con ≥ 500, y durante el aislamiento 183 de 186 las atendió la instancia restante (las 3 restantes, en los primeros 5 s de drenado); drenado 33 s, recuperación a `healthy` en 5 s; restore PITR real con Gate; RTO/RPO **ratificados**; despliegue gradual v0.24.0 con rollback preparado (LT29, bundle v4) | `EVIDENCIA_DRILL_AISLAMIENTO_Q34.md`, `CD_ASISTIDO_RELEASE_H09.md`, `DRILL_RESTORE_PITR.md` | 3.33 | Tráfico bajo; sondeos y latencia del cliente no separables por fase; la parada y re-registro automáticos del script no son una garantía (umbral de 2 fallos acumulados, sin cobertura ante terminación abrupta) y no se ejercitaron; no simula fallo de AZ ni terminación; rollback a v0.23.0 con riesgo de colisión de hash declarado | — |

## Recálculo del cierre definitivo (2026-12-02) — autoevaluación provisional

Misma rúbrica y fórmula (`RUTA_90_H09F.md` §1: 10 / nº de preguntas de la dimensión; PASS 100 %, PARTIAL 50 %, FAIL 0 %). No se cambian preguntas, dimensiones ni pesos. **El 84.57 anterior no es una medición nueva; esta sección lo recalcula control por control con la evidencia añadida.** La puntuación oficial la emite OpenCode/DeepSeek.

**Evidencia nueva y qué control toca**

| Evidencia nueva (todo ejecutado el 2026-12-02 salvo indicación) | Controles que toca | Efecto sobre el estado |
|---|---|---|
| Seguridad por endpoint 75/75 (`MATRIZ_SEGURIDAD_ENDPOINTS.md`; 2033 subpruebas `TestSeguridad*` en PASS; dos defectos reales corregidos con Gate: E049 y E005, **sin desplegar**) | Q14, Q15, Q16, Q17, Q26 | Ya eran PASS: se refuerza la evidencia, sin cambio de puntos. Q17 sigue sin cuota real contra Redis (N/A declarado) |
| Integración por endpoint 75/75 (`MATRIZ_INTEGRACION_ENDPOINTS.md`; 140 pruebas nuevas en PASS; niveles N1-N3, dependencias simuladas declaradas) | Q26, Q28 | Q26 ya PASS. Q28 (certificación HTTP real) **no** cambia: el nivel N4 no se reejecutó |
| Mutación ampliada (Q3): 190 IDs únicos, 185 válidos + 5 equivalentes justificados; 184/185 en la corrida principal (646 s) + 16/16 en la corrida focalizada de `movements.go`; 16 archivos | Q3 | El criterio literal (mutación real con umbral en CI) ya contaba en el escenario B. El 185/185 es evidencia **consolidada de dos corridas**, no una ejecución global ni un mutation score de todo el repositorio. El perfil `seguridad` es manual/opcional; el CI mantiene el perfil rápido |
| Backups: `list-backups` vacío en `NEXUM_CORE_H08I` (0 on-demand en ese alcance; sin AWS Backup) y PITR activo 35 d; Q21 ratificada por `nexumpr` | Q20, Q21 | Q21: las dos correcciones literales (re-medir `PURGED` y política de backups/retención) están cumplidas; sigue PARTIAL conservador (aviso v3 sin revisión legal profesional; backups/logs históricos no purgados) |
| Política de rotación ratificada **solo documentalmente** (sin la aceptación de cortes JWT) | Q6 | El calendario ya no es solo propuesta, pero no hay rotaciones ejecutadas salvo Redis, quedan retenidos 3 artefactos y las fechas de última rotación de JWT/cursor/push/FCM siguen sin evidencia: Q6 conservador sigue PARTIAL |
| OIDC: claims reales (run 46917553813) y STS con credenciales temporales + lectura del ASG (run 46933194858), rol de solo lectura creado por plan/apply autorizado | Q31 | Sigue PARTIAL: autenticación acreditada, **ningún despliegue por CD**; `CD_HABILITADO=false` |
| Drill Q34 (PR #214), ya contabilizado | Q34 | Sin cambio (PASS) |
| Dependabot **habilitado** (`.github/dependabot.yml`: gomod, github-actions, pip, semanal) con 7 PR abiertos (#207-#213): #210, #212 y #213 con todos los checks en SUCCESS; #207, #208, #209 y #211 con checks en FAILURE (causa no diagnosada en este lote). Ninguno fusionado | Q1 (SCA) | Sin cambio de puntos. La afirmación antigua «sin Dependabot» queda corregida. Un PR abierto de actualización no equivale a una vulnerabilidad crítica; no hay alertas de seguridad consultadas en este lote (`NOT_RUN`) |

**Resultado**

| Escenario | Total | PASS · PARTIAL · FAIL | Qué lo sostiene |
|---|---:|---|---|
| **A. Conservadora (la que se sostiene)** | **84.57 / 100** | 25 · 8 · 1 | Sin cambios: ningún control conservador cambia de estado con la evidencia nueva. PARTIAL: Q3, Q6, Q19, Q20, Q21, Q24, Q28, Q31; FAIL: Q23 |
| **B1. Criterio literal (Q3, Q6, Q19, Q20, Q28)** | **92.08 / 100** | 30 · 3 · 1 | A + 1.67 + 1.67 + 1.25 + 1.25 + 1.67. Depende de que el auditor acepte esos cinco criterios literales, igual que antes |
| **B2. B1 + Q21 literal** | **93.33 / 100** | 31 · 2 · 1 | B1 + 1.25. Q21 es el único control cuyo estado literal cambia por la evidencia de este lote: re-medición de `PURGED` + política de retención ratificada. Depende de aceptar que el aviso v3 aprobado por el administrador cumple la parte legal |

Q24 (el PASS exige Block, no activado), Q23 (dominio + ACM) y Q31 (sin CD ejecutado) no se cuentan en ningún escenario. **No se declara ≥ 90 de forma firme**: la distancia de A a 90 es 5.43 puntos y solo se cierra si el auditor acepta criterios literales que Claude no puede acreditar por sí mismo.

**Límites de las pruebas nuevas (para no sobreinterpretar):** DynamoDB, Redis, SES y FCM son dobles en las suites de seguridad e integración; no se prueba persistencia real, aislamiento contra datos reales ni despliegue; `go test -race` no se pudo ejecutar localmente (sin cgo) y lo ejecuta el CI; los dos defectos corregidos (E049, E005) no están desplegados (producción sigue en v0.24.0). No hay cumplimiento PCI DSS, SOC 2, ISO 27001 ni equivalencia con banca regulada.

**Matrices del lote:** `MATRIZ_PRUEBAS_E001_E075.md` (canónica), `MATRIZ_SEGURIDAD_ENDPOINTS.md`, `MATRIZ_INTEGRACION_ENDPOINTS.md`.

## Documentos que debe revisar OpenCode (rutas exactas)

1. `sdd/_control/H09/MATRIZ_AUDITORIA_FINAL_H09.md` (este documento)
2. `sdd/_control/H09/CIERRE_CONTROLES_H09.md` (Q3, Q6, Q17, Q19, Q20/Q34, Q21, Q24), `sdd/_control/H09/INVENTARIO_SECRETOS_H09.md` y `sdd/_control/H09/ACEPTACION_RIESGO_Q19_H09.md`
3. `sdd/_control/H09/EVIDENCIA_CERT_75_V0240.md` y `sdd/_control/H09/CERT_75_V0240_RESULTADOS.json`
4. `sdd/_control/H09/EVIDENCIA_DRILL_AISLAMIENTO_Q34.md`, `sdd/_control/H09/CD_ASISTIDO_RELEASE_H09.md`, `DRILL_RESTORE_PITR.md`, `E015_V3_PREPARACION.md`, `FINOPS_PROYECCION_H09.md`
5. `sdd/_control/H08/AUDITORIA_DEVSECOPS_34_FINAL.md`, `RUTA_90_H09F.md`, `CIERRE_H09F.md`
6. `memoria.md` (buscar `CHECKPOINT H09 — 2026-12-01`)
7. `herramientas/certificacion/escenarios.py`, `herramientas/mutacion_go.py`, `herramientas/evaluar_mutacion.py`, `herramientas/nexum_apply.ps1`, `herramientas/verificar_plan_h09.py`
