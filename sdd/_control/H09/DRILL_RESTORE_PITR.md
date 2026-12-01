# Drill de restauración PITR aislada — procedimiento ÚNICO vigente (Q20 + Q34)

> **Actualización 2026-12-01:** el restore PITR **sí se ejecutó** con Gate del administrador (RTO observado ≤ 4 min 45 s; punto de recuperación de ≈ 7 min de antigüedad; tabla temporal eliminada; integridad solo parcial). Los objetivos RTO ≤ 30 min y RPO ≤ 15 min fueron **ratificados** (`APRUEBO_OBJETIVOS_RTO_30MIN_RPO_15MIN_H09`). El texto siguiente es histórico (preparación); el resultado consolidado está en `CIERRE_CONTROLES_H09.md`.

| Campo | Valor |
|---|---|
| Estado | **PREPARADO_NO_EJECUTADO** (drill NO EJECUTADO en AWS) |
| Documento único | este archivo; **sustituye** a `sdd/_control/H08/RESTORE_DRILL_H09F.md` y a la sección 2 de `COMANDOS_MANUALES_H09F.md` |
| Tabla origen | `NEXUM_CORE_H08I` (producción, solo lectura; PITR y protección de eliminación activos) |
| Tabla destino | `NEXUM_CORE_RESTORE_h09_<yyyyMMddHHmmss>` (UTC), **generado por el comando de preflight**; nunca fijo |
| Región / perfil | `us-east-2` / `nexum` (cuenta `713797602090`, verificada con `sts get-caller-identity`) |
| Ventana | 2026-12-01 02:00–04:00 UTC (máximo 120 min); el bloque de ejecución aborta fuera de ella |
| Instante restaurado | **no fijo**: `LatestRestorableDateTime` − 120 s, leído de `describe-continuous-backups` |
| Gate de restore (única frase) | `APRUEBO_DRILL_RESTORE_PITR_H09_20261201` (incluye el coste máximo de 1.00 USD) |
| Gate de limpieza (separado) | `APRUEBO_LIMPIEZA_RESTORE_PITR_H09_20261201` |
| Coste | 0.15 USD conservador; máximo autorizado 1.00 USD (ver sección 6) |
| RTO/RPO | `RTO_RPO_PENDING_HUMAN_APPROVAL`; objetivos propuestos 4 h / 24 h (`MATRIZ_RTO_RPO.md`); **no medidos** |

> Este documento no restaura nada: no se ejecuta ningún comando mutante sin el Gate de restore, y la limpieza
> exige su propio Gate. La tabla destino nunca es la tabla activa.

## 1. Por qué este drill

`DYN-PITR-35D` está verificado como configuración, pero **no se ha demostrado una restauración real**. Sin ella no
se puede afirmar RTO, RPO, integridad recuperada ni que el runbook de I-130 funciona. El drill no cambia la tabla
de producción ni el tráfico de la aplicación. Reemplaza los procedimientos previos divergentes (destino `h09f`,
punto `now-10 min`, destino con fecha fija, `Scan`).

## 2. Precondiciones y aislamiento

1. PITR `ENABLED` y el instante elegido dentro de `[EarliestRestorableDateTime, LatestRestorableDateTime]`.
2. Ventana autorizada; sin `instance refresh`, despliegue ni Terraform durante el drill.
3. Destino con patrón `^NEXUM_CORE_RESTORE_[a-z0-9][a-z0-9_-]{3,40}$`, distinto de `NEXUM_CORE_H08I`.
4. Etiqueta `nexum:purpose=restore-verification` sobre el destino (tag-resource posterior; el restore no admite etiquetas).
5. El destino no se conecta a la aplicación, ALB, CloudFront, DNS ni al runtime.
6. Identidad temporal del administrador (perfil `nexum`); no se leen secretos ni claves estáticas.
7. Una partición **sintética** acordada (`USER#<id sintético>`) en `$env:NEXUM_PK_SINTETICA`; nunca datos reales.
8. Evidencia sanitizada: sin correos, tokens, claves, IDs de usuario reales ni datos financieros.

## 3. Procedimiento (el administrador ejecuta; tres bloques copiables)

Los bloques están en `bloque_restore.ps1` (entregado al administrador/OpenCode; PowerShell con
`$ErrorActionPreference='Stop'`, comprobación de `$LASTEXITCODE` y salidas sanitizadas). Las evidencias se
guardan **fuera del repo** en `%USERPROFILE%\NexumEvidencia\restore\` con marca de tiempo y sin sobrescribir.

### 3.1 BLOQUE-RESTORE-PREFLIGHT (solo lectura, sin Gate de mutación)

1. `sts get-caller-identity` → la cuenta debe coincidir (no se vuelca el ID).
2. `dynamodb describe-continuous-backups` (origen) → `PointInTimeRecoveryStatus=ENABLED`, `EarliestRestorableDateTime`,
   `LatestRestorableDateTime`. Instante = `Latest − 120 s` (margen documentado; garantiza `Earliest ≤ instante ≤ Latest`).
3. `dynamodb describe-table` (origen) → `TableStatus`, `ItemCount`, `TableSizeBytes`, `DeletionProtectionEnabled`,
   `SSEDescription` (si el origen usa la clave propiedad de AWS por defecto, `SSEDescription` puede venir vacío).
4. Genera `NEXUM_CORE_RESTORE_h09_<yyyyMMddHHmmss>` y comprueba que **no existe** (solo `ResourceNotFoundException`
   es aceptable; cualquier otro error aborta como no concluyente).
5. Opcional: `Query --select COUNT` sobre la partición sintética del origen (nunca `Scan`).
6. Guarda `preflight_<sello>.json` (`-NoClobber`).

### 3.2 BLOQUE-RESTORE-EJECUTAR (mutación; solo tras el Gate)

Aborta sin mutar si `$env:NEXUM_GATE_RESTORE` no es exactamente `APRUEBO_DRILL_RESTORE_PITR_H09_20261201`, si falta
`$env:NEXUM_PK_SINTETICA`, si la hora UTC está fuera de la ventana, si el preflight tiene más de 30 min o si el
instante ya no cae dentro del rango PITR. Luego:

```text
aws dynamodb restore-table-to-point-in-time --source-table-name NEXUM_CORE_H08I --target-table-name <DESTINO>
  --restore-date-time <INSTANTE> --billing-mode-override PAY_PER_REQUEST
  --sse-specification-override Enabled=true,SSEType=KMS --region us-east-2 --profile nexum --output json
```

- **Sintaxis `NOT_VERIFIED` localmente:** `aws dynamodb restore-table-to-point-in-time help` está bloqueado por el hook
  del agente y no se elude. Los flags `--billing-mode-override` y `--sse-specification-override` son los de AWS CLI v2
  (`tests/infra/respaldo/test_drill_restore_h09.py` impide `--billing-mode` y `--sse-specification-enabled`).
  `--use-latest-restorable-time` **no consta en el repo** y no se usa; se prefiere el instante explícito porque permite
  medir el RPO. El administrador debe contrastar la sintaxis con la ayuda local antes de pegar el bloque.
- Si `SSEType=KMS` exige permisos KMS que el perfil no tiene, el restore falla sin crear tabla (`NOT_VERIFIED`);
  la clave por defecto es la administrada `aws/dynamodb`. No se crean claves ni se modifica IAM en este drill.

Tras lanzar el restore se registra `restore_<sello>.json` (destino, instante, inicio) para que la limpieza lo encuentre
aunque el bloque falle. Después:

1. **Espera `ACTIVE`** (cada 15 s, máximo 60 min). **RTO observado = inicio del restore → `ACTIVE`**, en segundos,
   con marcas UTC. El **objetivo RTO** (4 h propuesto) se anota aparte; el cumplimiento del objetivo no se deduce
   de la medición hasta que el responsable ratifique `RTO_RPO_PENDING_HUMAN_APPROVAL`.
2. `tag-resource` sobre el ARN del destino: `nexum:purpose=restore-verification`, `nexum:drill=h09-restore`.
3. **SSE/KMS:** `describe-table` del destino → `SSEDescription.Status=ENABLED` y `SSEType=KMS`; se registra también
   `DeletionProtectionEnabled` del destino (si la restauración no la copia, es un hallazgo `NOT_VERIFIED`).
4. **Integridad sin Scan:** `Query --select COUNT --consistent-read --return-consumed-capacity TOTAL` sobre la
   partición sintética en destino y en origen (el CLI v2 pagina solo). Resultado `COINCIDE` / `DIFIERE` /
   `INCONCLUSA_PARTICION_VACIA`; solo comparable si la partición no recibió escrituras tras el instante restaurado.
   `ItemCount` y `TableSizeBytes` se refrescan ~cada 6 h: son indicativos, no prueba de integridad.
5. **Origen intacto:** `describe-table`/`describe-continuous-backups` antes y después (estado, protección, PITR).
6. **RPO observado:** `rpo_observado_s` = hora de inicio del restore − instante restaurado; `rpo_lag_latest_s` = hora de
   inicio − `LatestRestorableDateTime` (el retraso real de PITR). Se compara con el objetivo propuesto de 24 h.
7. Guarda `resultado_<sello>.json` y deja la tabla temporal **existente** a la espera del Gate de limpieza.

### 3.3 BLOQUE-LIMPIEZA (paso separado, Gate propio)

Exige `$env:NEXUM_GATE_LIMPIEZA = 'APRUEBO_LIMPIEZA_RESTORE_PITR_H09_20261201'` y
`$env:NEXUM_DESTINO_LIMPIEZA` igual al nombre exacto del destino registrado. Verifica: patrón del nombre, que el
destino **no** es `NEXUM_CORE_H08I`, cuenta, ARN `arn:aws:dynamodb:us-east-2:<cuenta>:table/<destino>` y etiqueta
`nexum:purpose=restore-verification`. Si el destino tiene **protección de eliminación**, la desactiva únicamente sobre
el destino exacto (`update-table --no-deletion-protection-enabled`, cubierto por este Gate) y ejecuta `delete-table`
sobre ese destino; confirma `ResourceNotFoundException` (hasta 10 min) y que el origen sigue `ACTIVE` con protección.
Guarda `limpieza_<sello>.json`. **Nunca** se elimina, modifica ni restaura sobre `NEXUM_CORE_H08I`.

## 4. Rutas y recursos exactos que cada Gate debe nombrar

| Gate | Recursos/rutas exactos |
|---|---|
| Restore | origen `NEXUM_CORE_H08I`; destino generado `NEXUM_CORE_RESTORE_h09_<sello>` (se informa tras el preflight); `us-east-2`/`nexum`; ventana 2026-12-01 02:00–04:00Z; evidencia en `%USERPROFILE%\NexumEvidencia\restore\{preflight,restore,resultado}_<sello>.json`; coste máx. 1.00 USD; SHA-256 de este documento y del plan |
| Limpieza | solo el destino registrado en `restore_<sello>.json` (nombre exacto dado en `NEXUM_DESTINO_LIMPIEZA`); acciones: `update-table --no-deletion-protection-enabled` (si aplica) y `delete-table` sobre ese destino; evidencia `limpieza_<sello>.json` |

## 5. Plantilla de evidencia sanitizada (entregar a OpenCode)

```text
DRILL_RESTORE_H09 | sello=<yyyyMMddHHmmss> | destino=<NEXUM_CORE_RESTORE_h09_sello> | region=us-east-2
PITR: status=<ENABLED> earliest=<UTC> latest=<UTC> instante=<UTC> margen_s=120
RTO_observado_s=<n> (inicio=<UTC> active=<UTC>) | objetivo_propuesto_s=14400 | ratificado=NO
RPO_observado_s=<n> | rpo_lag_latest_s=<n> | objetivo_propuesto_s=86400 | ratificado=NO
SSE destino: status=<ENABLED> type=<KMS> | deletion_protection_destino=<true|false>
Integridad: count_origen=<n> count_destino=<n> rcu_origen=<n> rcu_destino=<n> resultado=<COINCIDE|DIFIERE|INCONCLUSA> scan_usado=false
Origen intacto: <true|false> (items/bytes antes→después, PITR ENABLED, protección activa)
Limpieza: ResourceNotFound=<true|false> hora=<UTC> | origen_status=<ACTIVE>
Coste: estimado 0.15 USD | observado NOT_VERIFIED (sin Cost Explorer; 0.01 USD por consulta)
Hallazgos: <texto sin datos de usuarios>
```

Prohibido incluir IDs de cuenta, ARN completos, IDs de usuario, valores de ítems, tokens o claves.

## 6. Coste (fuente: `infra/finops/MATRIZ_COSTOS_SERVICIOS_I000.md`, fila “DynamoDB restore” 0.15 USD/GB, `USE2-RestoreDataSize-Bytes`)

| Concepto | Valor | Estado |
|---|---|---|
| Tamaño origen | 668 786 bytes ≈ 0.000638 GB (`describe-table` 2026-11-28) | verificado ese día |
| Precio de restauración | 0.15 USD/GB | documentado en finops; **no revalidado hoy** (`NOT_VERIFIED`) |
| Presupuesto conservador | 1 GB × 0.15 = **0.15 USD** | supuesto, no un mínimo de AWS afirmado |
| Si se factura por GB real | ≈ 0.000096 USD | cálculo a mano |
| Máximo autorizado | **1.00 USD** | incluye almacenamiento temporal y desviaciones menores |
| Coste real | `NOT_VERIFIED` | no se consulta Cost Explorer; se registra al cerrar |

Si el coste supera 1.00 USD se detiene y se escala. No se modifica el plan Free ni se activa AWS Paid.

## 7. Criterio de éxito

1. Destino `ACTIVE`, con SSE `ENABLED`/`KMS`.
2. RTO observado (inicio→`ACTIVE`) y RPO observado registrados con marcas UTC; objetivos propuestos anotados aparte.
3. Query COUNT de la partición sintética coincide entre origen y destino (sin `Scan`); `INCONCLUSA` no es PASS.
4. Origen intacto (estado, protección, PITR).
5. Etiqueta aplicada; destino eliminado con su Gate y `ResourceNotFoundException` confirmado.
6. Coste observado registrado (o `NOT_VERIFIED` explícito); sin datos personales.
7. Si falla cualquier punto, el drill es `FAIL`; no se convierte en `PASS` por haber creado la tabla.

## 8. Cleanup y aborto

- **Cleanup normal:** BLOQUE-LIMPIEZA con su Gate, solo sobre el destino exacto.
- **Aborto:** si el destino no alcanza `ACTIVE` en 60 min, el coste supera 1.00 USD o se detecta acceso a datos reales,
  se detiene la validación, se ejecuta la limpieza (con Gate) y se registra `FAIL`/`ABORTADO`.
- Una tabla temporal olvidada genera coste de almacenamiento: la limpieza debe ejecutarse el mismo día.

## 9. Qué acredita y qué NO (Q20 y Q34)

Filas citadas de `sdd/_control/H08/AUDITORIA_DEVSECOPS_34_FINAL.md`:

- **Q20** (línea 114): *“Backups/PITR y restauración comprobada”*, `PARTIAL`; falta: *“Drill de restore real, medición RTO/RPO y ratificación humana”*.
- **Q34** (línea 148): *“Runbooks, rollback y drills ejecutados”*, `PARTIAL`; falta: *“Ejecutar al menos un drill AWS (aislar instancia) y el restore con Gate; ratificar RTO/RPO”*.
- `sdd/_control/H08/RUTA_90_H09F.md`: Q20 (línea 83, +1.25) y Q34 (línea 117, +1.66); la línea 212 indica que Q34 se acredita en el mismo acto que Q20 (“drill AWS (manual, mismo acto)”).

| Criterio | Lo satisface una ejecución completa | Lo que NO satisface |
|---|---|---|
| Q20: restore real comprobado | sí (restore a tabla aislada, `ACTIVE`, integridad por Query COUNT, limpieza) | disponibilidad integral: no prueba aplicación, ALB, secretos ni RTO/RPO del servicio completo |
| Q20: medición RTO/RPO | sí, como medición observada de **este** restore | **ratificación humana** (`RTO_RPO_PENDING_HUMAN_APPROVAL`): sigue abierta hasta decisión del responsable |
| Q34: “al menos un drill AWS” | sí, este restore es un drill AWS ejecutado y limpiado, en el mismo acto que Q20 | los otros drills `NOT_RUN_AWS` (aislar instancia, retirada/reañadido de target) siguen sin ejecutarse; un restore de tabla aislada no acredita rollback ni disponibilidad integral |

Q20 y Q34 siguen **abiertos** hasta ejecutar el drill con Gate y registrar evidencia real; los 16 códigos de
`verificar_backup_restore.py` y `medir-recuperacion` (solo `CUMPLE_SIMULADO`) son fixtures y no acreditan nada.
La plantilla de 13 fases está en `drill_restore_pitr_plan.json` (`medicion_rto_rpo`), con duraciones en cero a propósito.
No acredita Q21/Q28 (retención legal, borrado de copias históricas).

## 10. Evidencia previa y brecha

- **Satisfecho:** preflight de solo lectura 2026-11-30 (cuenta `713797602090`, PITR `ENABLED`, ventana 2026-11-10 a
  2026-11-30, destino inexistente); contrato local del drill.
- **Falta:** ningún restore AWS ejecutado; RTO/RPO no medidos; integridad y limpieza no demostradas; sintaxis CLI
  `NOT_VERIFIED` contra `help` local; existencia de la partición sintética `NOT_VERIFIED`.
- Este documento sustituye al procedimiento con `Scan` de `COMANDOS_MANUALES_H09F.md` y de `CIERRE_H09F.md` (H08).

## 11. Gate solicitado

El orquestador solicita al Scrum Master, por separado:

```text
APRUEBO_DRILL_RESTORE_PITR_H09_20261201      (restore; incluye coste máximo 1.00 USD)
APRUEBO_LIMPIEZA_RESTORE_PITR_H09_20261201   (limpieza; solo tras revisar la evidencia del restore)
```

Sin la primera frase este documento permanece `PREPARADO_NO_EJECUTADO` y no se ejecuta ningún comando mutante.
