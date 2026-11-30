# RUTA A 90/100 — Matriz operativa de los 34 controles (H09 FINAL)

| Campo | Valor |
|---|---|
| Documento | `sdd/_control/H08/RUTA_90_H09F.md` |
| Base | `main` `e81882c90a94351bc6949ff4766920ded5b535a2` (2026-11-30) |
| Release productiva | `v0.23.0+db129eaa9b99` · LT29 · ASG 2/2/2 · 2 AZ |
| Rúbrica fuente | `sdd/_control/H08/AUDITORIA_DEVSECOPS_34_FINAL.md` (74/100) |
| Puntuación de partida | **74/100** |
| Estados de partida | 20 PASS · 12 PARTIAL · 2 FAIL (Q23, Q31) |

> **Naturaleza.** Instrumento de ejecución, no una auditoría nueva. Conserva las 34 preguntas,
> las 10 dimensiones y las ponderaciones de la auditoría original. No se elimina ninguna
> pregunta, no se cambia ningún peso y no se reclasifica un incumplimiento.

## 1. Modelo de cálculo (reproducible)

- Puntos por pregunta = `10 / nº de preguntas de la dimensión`.
- `PASS` = 100 % · `PARTIAL` = 50 % · `FAIL` = 0 %.
- El total así calculado sobre el estado de partida es **75.25**, frente a los **74** de la
  auditoría. La diferencia (−1.25) es un sesgo conservador de la auditoría, concentrado en
  D7 (−0.5) y D10 (−1.67). Por eso:
  - **Baseline autoritativo = 74** (cifra de la auditoría, más estricta).
  - **Delta de cada control = valor PASS − valor PARTIAL de esa pregunta**, topado al máximo
    de la dimensión. Los deltas no dependen del sesgo, solo de la pregunta.
- Un control solo pasa a `PASS` si existe **evidencia ejecutada y localizable**. Documentación,
  propuestas y código no desplegado no puntúan cuando el control exige producción.

## 2. Matriz de los 34 controles

Columnas: `Máx` = puntos de la pregunta · `Acred` = puntos acreditados hoy · `Recup` = puntos
recuperables · `Riesgo` = riesgo de ejecución (B bajo / M medio / A alto) · `Bloqueo` = qué
impide el PASS.

### D1 — SAST / SCA (3 preguntas · 3.33 cada una)

| # | Pregunta | Máx | Acred | Recup | Evidencia actual | Brecha | Corrección | Riesgo | Bloqueo |
|---|---|---:|---:|---:|---|---|---|---|---|
| Q1 | Pipeline bloquea SAST/SCA | 3.33 | 3.33 | 0 | jobs `seguridad` + `sast-semgrep` + `quality-gate` | — | — | — | — |
| Q2 | Pruebas negativas de escáneres | 3.33 | 3.33 | 0 | fixtures gosec / semgrep / iac + verificadores | — | — | — | — |
| Q3 | Fuzz / mutación / cobertura | 3.33 | 2.33 | **1.00** | fuzz 20 s, cobertura dominio 90 %, mutación `BLOCKED_TECNICO_MUTACION` | no hay mutación real | adoptar `gremlins` sobre `internal/domain/money` con umbral y presupuesto de tiempo en CI | B | ninguno técnico |

### D2 — Gestión de secretos (3 · 3.33)

| # | Pregunta | Máx | Acred | Recup | Evidencia actual | Brecha | Corrección | Riesgo | Bloqueo |
|---|---|---:|---:|---:|---|---|---|---|---|
| Q4 | Escaneo árbol + historial bloqueante | 3.33 | 3.33 | 0 | gitleaks 8.30.1, `fetch-depth: 0`, `--exit-code 1` | — | — | — | — |
| Q5 | Excepciones acotadas y probadas | 3.33 | 3.33 | 0 | allowlists dentro de regla, AND, ruta+valor; 19 pruebas | deuda de mantenimiento (no resta) | — | — | — |
| Q6 | Inventario, rotación y revocación | 3.33 | 1.67 | **1.66** | revocación Redis ejecutada (PasswordCount=1, plan sin drift) | 5 JSON de planes + tfvars histórico; sin inventario/calendario; JWT/cursor/SES/FCM sin programar | borrado autorizado + `INVENTARIO_SECRETOS_H09F.md` con dueño/fecha/periodicidad + calendario | B | permiso de borrado |

### D3 — Seguridad IaC / cloud (3 · 3.33)

| # | Pregunta | Máx | Acred | Recup | Evidencia actual | Brecha | Corrección | Riesgo | Bloqueo |
|---|---|---:|---:|---:|---|---|---|---|---|
| Q7 | Escaneo IaC bloqueante + prueba negativa | 3.33 | 3.33 | 0 | Trivy 0.76.2, 4 excepciones, escáner DevSecOps, fixture | — | — | — | — |
| Q8 | Plan destructivo detectado antes del apply | 3.33 | 1.67 | **1.66** | `verificar_plan_h09.py`, 58 pruebas, detectó el plan que destruía la CMK | la guardia depende del operador; no hay wrapper único | `herramientas/nexum_apply.ps1` que verifica hash + guardia y prohíbe `apply` directo | B | ninguno |
| Q9 | IAM mínimo privilegio sin wildcards | 3.33 | 3.33 | 0 | DynamoDB sin `Scan`, `LeadingKeys`+`Null`, SES `identity/*`+`FromAddress` | — | — | — | — |

### D4 — Autenticación / sesión (4 · 2.50)

| # | Pregunta | Máx | Acred | Recup | Evidencia actual | Brecha | Corrección | Riesgo | Bloqueo |
|---|---|---:|---:|---:|---|---|---|---|---|
| Q10 | Hashing robusto y acotado | 2.50 | 2.50 | 0 | Argon2id 64 MiB/t=3/p=2, límites, G115 | — | — | — | — |
| Q11 | JWT asimétrico con validación estricta | 2.50 | 2.50 | 0 | RS256, keyring, `iss/aud/exp/iat/nbf`, `alg=none` rechazado | — | — | — | — |
| Q12 | Rotación de refresh + replay + familia | 2.50 | 2.50 | 0 | E003 HTTPS real: 200/409/401/aislamiento | — | — | — | — |
| Q13 | Logout/revocación global multi-nodo | 2.50 | 2.50 | 0 | E004 204/401, `sessionEpoch`, `epo`, prueba 2 nodos lógicos | — | — | — | — |

### D5 — Validación API (5 · 2.00)

| # | Pregunta | Máx | Acred | Recup | Evidencia actual | Brecha | Corrección | Riesgo | Bloqueo |
|---|---|---:|---:|---:|---|---|---|---|---|
| Q14 | Binding estricto | 2.00 | 2.00 | 0 | `DisallowUnknownFields`, `MaxBytesReader`, pruebas | — | — | — | — |
| Q15 | Idempotencia + conflicto de payload | 2.00 | 2.00 | 0 | A-070, 409, E028/E033/E039/E044 | — | — | — | — |
| Q16 | Autorización por recurso / IDOR | 2.00 | 2.00 | 0 | 404 homogéneo, aislamiento A/B, #183 | — | — | — | — |
| Q17 | Cuotas distribuidas + XFF no falsificable | 2.00 | 1.00 | **1.00** | `LimitadorRuta`+Redis, D-429 corregido, `clientip.go` en v0.22.1 | limiter heredado sin cablear; XFF sin verificar E2E en AWS | matriz de cobertura de las 75 rutas + prueba E2E de XFF falsificado contra producción | M | — |
| Q18 | OpenAPI validado y breaking changes | 2.00 | 2.00 | 0 | 75 operaciones, paridad, comparador con excepciones por RFC | — | — | — | — |

### D6 — Protección de datos (4 · 2.50)

| # | Pregunta | Máx | Acred | Recup | Evidencia actual | Brecha | Corrección | Riesgo | Bloqueo |
|---|---|---:|---:|---:|---|---|---|---|---|
| Q19 | Cifrado con CMK y rotación | 2.50 | 1.25 | **1.25** | SSE AWS-managed, S3 AES256, CMK de alertas | sin CMK de datos | CMK para DynamoDB (o S3 secretos) con key policy y `kms:Decrypt` en runtime | A | coste ~1 USD/mes + Gate |
| Q20 | Backups/PITR y restore comprobado | 2.50 | 1.25 | **1.25** | PITR activo, deletion protection, `RTO_RPO_PENDING` | restore nunca ejecutado | drill de restore a `NEXUM_CORE_RESTORE_*`, medir RTO/RPO, verificar integridad, borrar temporal | M | Gate + coste de almacenamiento temporal |
| Q21 | Borrado de cuenta con purga verificable | 2.50 | 1.25 | **1.25** | E014 `PURGED` 42/42 histórico, tombstone+época | sin re-medición post-#145; aviso v3 sin Gate legal | re-medir `PURGED` con cuenta sintética; política de backups | M | Gate (mutación con borrado) |
| Q22 | Minimización y redacción | 2.50 | 2.50 | 0 | `redactor.go`, pruebas sin secretos | — | — | — | — |

### D7 — Red / TLS (3 · 3.33)

| # | Pregunta | Máx | Acred | Recup | Evidencia actual | Brecha | Corrección | Riesgo | Bloqueo |
|---|---|---:|---:|---:|---|---|---|---|---|
| Q23 | TLS 1.2+ en el borde | 3.33 | 0 | **0** | sonda .NET: el borde **acepta TLS 1.0, 1.1, 1.2 y 1.3** | CloudFront con certificado por defecto no permite `TLSv1.2_2021` | dominio + ACM us-east-1 + `TLSv1.2_2021` | A | coste de dominio y riesgo de romper la URL Android |
| Q24 | WAF en bloqueo con logging | 3.33 | 1.67 | **1.66** | WebACL asociada, 3 reglas en `Count`, sin logging | sin logging y sin ninguna regla en Block | logging WAF con redacción + `known-bad-inputs` a Block tras validar tráfico propio | M | Gate de activación |
| Q25 | Segmentación y origen privado | 3.33 | 3.33 | 0 | subredes privadas, ALB interno, VPC Origin, sin IPv4/NAT | — | — | — | — |

### D8 — Pruebas / verificación (3 · 3.33)

| # | Pregunta | Máx | Acred | Recup | Evidencia actual | Brecha | Corrección | Riesgo | Bloqueo |
|---|---|---:|---:|---:|---|---|---|---|---|
| Q26 | Unitarias/integración/`-race`/fuzz en CI | 3.33 | 3.33 | 0 | job `calidad` + `-race` + fuzz + `integracion` | — | — | — | — |
| Q27 | DAST real y bloqueante | 3.33 | **3.33** | **0** | `dast.yml` ZAP 2.17.0 por SHA; run verde 4m29s en PR #185; **`DAST ZAP (harness loopback)` ya está entre los 14 required checks del ruleset 28272257** (`enforcement=active`, `strict=true`, `bypass_actors=[]`) | — | — | — | — |
| Q28 | Certificación HTTP de los 75 | 3.33 | 1.67 | **0** | 74/75 PASS; E015 `CONTENT_MISMATCH` | aviso v3 sin Gate legal + 2 escenarios Android | aprobación legal E015 + push real/dispositivo revocado | A | decisión legal y equipo Android |

### D9 — CI/CD / gobierno (3 · 3.33)

| # | Pregunta | Máx | Acred | Recup | Evidencia actual | Brecha | Corrección | Riesgo | Bloqueo |
|---|---|---:|---:|---:|---|---|---|---|---|
| Q29 | Pipeline fail-closed, acciones por SHA, SBOM | 3.33 | 3.33 | 0 | 45 `uses` por SHA, `permissions` mínimo, SBOM, atestación | — | — | — | — |
| Q30 | Protección de rama sin bypass y release trazable | 3.33 | 3.33 | 0 | ruleset 28272257, `bypass=[]`, `strict=true`, tag+Release 4 assets | 0 revisores (gobierno unipersonal, declarado) | — | — | — |
| Q31 | CD con OIDC/entorno protegido | 3.33 | 0 | **1.66** | `cd-backend.yml` existe; despliegue asistido manual documentado | OIDC denegado por SCP `p-ys0pa0u8` | formalizar CD asistido: evidencia verificable de toda la cadena + guardia | B | SCP (PASS inalcanzable) |

### D10 — Observabilidad / respuesta (3 · 3.33)

| # | Pregunta | Máx | Acred | Recup | Evidencia actual | Brecha | Corrección | Riesgo | Bloqueo |
|---|---|---:|---:|---:|---|---|---|---|---|
| Q32 | Alarmas con acciones y entrega verificada | 3.33 | 3.33 | 0 | 16 alarmas, SNS+KMS, `actionState=Succeeded`, recepción confirmada | — | — | — | — |
| Q33 | Logs/métricas/trazas operativos sin PII | 3.33 | **3.33** | **0** | streams de AMBAS EC2 (977 y 964 eventos leídos), JSON estructurado con `traceId`/`requestId` en 427/415 eventos, heartbeats `worker`/`scheduler` (360/180 por nodo), 0 ERROR, 0 5xx, latencia p95 0.19 s, retención 7 d, 16 alarmas en OK | muestreo de primeras/últimas páginas, no barrido de 7 d (declarado) | — | — | — |
| Q34 | Runbooks, rollback y drills ejecutados | 3.33 | 1.67 | **1.66** | 12 runbooks, plan de rollback, 12 drills (6 local) | sin drill AWS | drill controlado de retirada/reañadido de un target o restore | M | Gate |

## 3. Agregados (corregido con la rúbrica original)

| Escenario | Puntuación | Composición |
|---|---:|---|
| Auditoría original | **74.00** | 20 PASS · 12 PARTIAL · 2 FAIL |
| Re-medido al 2026-11-30 (Q27 y Q33 ya PASS) | **77.32** | 74.00 + 1.66 (Q27) + 1.66 (Q33) |
| Techo si solo Q23 sigue FAIL | **96.67** | todo PASS salvo Q23 (D7 = 6.67) |
| Techo si Q23 FAIL y Q28 sigue PARTIAL (legal) | **95.00** | D7 6.67 · D8 9.17 |
| Techo si además Q31 queda PARTIAL (SCP) | **94.50** | D7 6.67 · D8 9.17 · D9 8.67 |
| **Techo si además Q19, Q20 y Q21 no se ejecutan** | **89.76** | D6 6.25 · D7 6.67 · D8 9.17 · D9 8.67 |
| **Techo si además Q6 sigue diferido** | **88.10** | ídem con D2 = 8.00 |

**Conclusión matemática (corregida).** Q23 y Q31 no son el único límite:

- Con Q19/Q20/Q21 diferidos, el techo es **89.76 < 90**. Alcanzar 90 exige ejecutar **al menos uno**
  de esos tres controles de datos.
- Si además Q6 (higiene de custodia) sigue diferido, el techo baja a **88.10** y 90 se vuelve
  inalcanzable con las restricciones actuales.

Es decir: **Q6 no es opcional**. Sin él, ni siquiera ejecutando todo lo demás se llega a 90.

## 4. Combinación mínima hacia 90 (corregida)

| # | Control | Ganancia | Riesgo | Estado |
|---|---|---:|---|---|
| 1 | Q8 wrapper de apply | +1.66 | B | implementado, pendiente de publicar |
| 2 | Q31 CD asistido formalizado | +1.66 | B | implementado, pendiente de publicar |
| 3 | Q24 logging WAF + `known-bad-inputs` Block | +1.66 | M | en ejecución |
| 4 | Q34 drill AWS controlado | +1.66 | M | pendiente de Gate |
| 5 | Q6 inventario + saneamiento de custodia | +1.66 | B | **diferido: corregir 10 defectos y pedir Gate nuevo** |
| 6 | Q20 drill de restore con RTO/RPO | +1.25 | M | pendiente de Gate |
| 7 | Q19 CMK de datos | +1.25 | A | pendiente de Gate |
| 8 | Q21 re-medición de purga | +1.25 | M | pendiente de Gate |
| 9 | Q17 matriz de limitadores + XFF | +1.00 | M | implementado, pendiente de verificar y publicar |
| 10 | Q3 mutación real (gremlins) | +1.00 | B | pendiente |
| | **Suma de 1-10** | **+14.05** | | **91.37** |
| | **Sin Q6 (1-4, 6-10)** | **+12.39** | | **89.71** |

**Lectura operativa:** con los diez controles se llega a **91.37**, con 1.37 de margen. Ese margen
permite renunciar a **uno** de los controles de 1.25 (Q19, Q20 o Q21) y aún quedar en 90.12. No
permite renunciar a Q6: sin él el máximo es **89.71**, a 0.29 del objetivo.

## 5. Lo que NO se puede comprar con documentación

- Q23 requiere dominio + certificado y arriesga la URL que consume Android. **No se ejecuta.**
- Q28 requiere aprobación legal del aviso v3 y certificación del equipo Android. **No depende del backend.**
- Q31 exige OIDC, denegado por SCP. **No se reintenta.**

Estos tres quedan documentados como límite externo, con su efecto exacto sobre la puntuación.

## 7. Re-medición al cierre (2026-11-30)

Solo se recalcula lo que cambió con evidencia ejecutada. Base: 74.00.

| Pregunta | Cambio | Delta | Evidencia |
|---|---|---:|---|
| Q27 | PARTIAL → **PASS** | +1.66 | ruleset 28272257: 14 required checks con `DAST ZAP (harness loopback)`, `strict=true`, `bypass=[]`, `enforcement=active`; run verde 4m29s |
| Q33 | PARTIAL → **PASS** | +1.66 | streams de ambas EC2 (977/964 eventos), `traceId`/`requestId`, heartbeats, 0 ERROR, 0 5xx, 16 alarmas OK |
| Q8 | PARTIAL → **PASS** | +1.66 | `nexum_apply.ps1` + 14 pruebas (pendiente de merge) |
| Q17 | PARTIAL → **PASS** | +1.00 | 75/75 rutas con control; 18 corregidas; suite Go completa PASS (pendiente de merge) |
| Q31 | FAIL → **PASS** (sustituto formal) | +3.00 | CD asistido documentado + `verificar_cd_asistido.py` (15 pruebas) con autorización por SHA; OIDC denegado por SCP y no reintentado |
| | **Subtotal verificado** | **+8.98** | **82.98** |

**Pendiente y su valor exacto:**

| Control | Delta | Estado real |
|---|---:|---|
| Q6 saneamiento de custodia | +1.66 | inventario y evidencia listos; **borrado denegado por permisos** → comando manual |
| Q24 activación de logging WAF | +1.66 | código y pruebas listos; **apply no ejecutado** |
| Q20 drill de restore | +1.25 | preflight OK; **restore denegado por permisos** → comando manual |
| Q34 drill AWS | +1.66 | depende de Q20 |
| Q3 mutación real | +1.00 | no ejecutado |
| Q19 CMK / Q21 purga | +1.25 c/u | requieren Gate y mutación |

**Conclusión de cierre (corregida por decisión humana):**

- **Q31 no puede pasar de FAIL a PASS** mediante CD asistido: el criterio original exige CD
  automático con OIDC. Se acredita como **PARTIAL** (+1.67) por el sustituto formal documentado y
  verificado, no como PASS.
- **Q17 no se acredita como desplegado** mientras producción siga en `v0.23.0+db129eaa9b99`: el
  código está fusionado pero el control productivo no cambió. Se mantiene **PARTIAL** (delta 0).
- **Q6 no se declara PASS** mientras queden artefactos relevantes sin verificar (17 `.tfplan`).

| Concepto | Puntuación |
|---|---:|
| Auditoría original | 74.00 |
| Q27 PARTIAL → PASS | +1.66 |
| Q33 PARTIAL → PASS | +1.66 |
| Q8 PARTIAL → PASS (fusionado en `cab9ef5`) | +1.66 |
| Q31 FAIL → **PARTIAL** (no PASS) | +1.67 |
| Q17 (código fusionado, **no desplegado**) | +0.00 |
| **Acreditado verificado** | **80.65** |
| + Q20 drill de restore (manual) | +1.25 |
| + Q34 drill AWS (manual, mismo acto) | +1.66 |
| + Q24 activación de logging WAF (apply) | +1.66 |
| + Q3 mutación real | +1.00 |
| + Q6 saneamiento (manual) | +1.66 |
| **Techo con todas las acciones manuales** | **87.88** |
| + Q19 CMK **y** Q21 purga (ambos) | +2.50 → **90.38** |

**Declaración:** acreditado **80.65/100**. Para 90 hacen falta **todas** las acciones manuales
(Q6, Q20, Q34, Q24, Q3) **más Q19 y Q21**. Sin Q19 y Q21 el techo es **87.88**. No se declara 90.

Q23 (TLS) sigue **FAIL**: el borde acepta TLS 1.0/1.1 (sonda .NET sobre el dominio productivo).
Q28 sigue **PARTIAL** por aprobación legal de E015 y certificación del equipo Android.



