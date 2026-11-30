# Drill de restauración PITR aislada — preparado, no ejecutado

| Campo | Valor |
|---|---|
| Estado | **PREPARADO_NO_EJECUTADO** |
| Tabla origen | `NEXUM_CORE_H08I` (producción, solo lectura) |
| Tabla destino | `NEXUM_CORE_RESTORE_h09_20261201` (aislada) |
| Región / perfil | `us-east-2` / `nexum` |
| Cuenta | `713797602090` |
| Ventana propuesta | 2026-12-01 02:00–04:00 UTC (máximo 120 min) |
| Gate solicitado | `APRUEBO_DRILL_RESTORE_PITR_H09_20261201` |
| Coste estimado | 0.15 USD conservador; máximo autorizado 1.00 USD |
| RTO/RPO | `RTO_RPO_PENDING_HUMAN_APPROVAL`; no medidos |

> Este documento no restaura nada. Los comandos son la secuencia exacta que se ejecutará **solo** tras el Gate
> humano y la ventana autorizada. La tabla destino nunca es la tabla activa.

## 1. Por qué este drill

`DYN-PITR-35D` está verificado como configuración (PITR habilitado, ventana de 35 días), pero **no se ha
demostrado una restauración real**. Sin una restauración aislada no se puede afirmar RTO, RPO, integridad
financiera recuperada ni que el runbook de I-130 funciona. El drill no cambia la tabla de producción ni el
tráfico de la aplicación.

## 2. Precondiciones y aislamiento

1. PITR habilitado y punto elegido dentro de los últimos 35 días (verificado por el Scrum Master el 2026-11-28).
2. Ventana de mantenimiento autorizada; sin `instance refresh`, sin despliegue y sin cambios de Terraform.
3. Tabla destino con nombre que cumple `^NEXUM_CORE_RESTORE_[a-z0-9][a-z0-9_-]{3,40}$`, distinto de
   `NEXUM_CORE_H08I` y de cualquier tabla del inventario activo.
4. Etiqueta `nexum:purpose=restore-verification` en la tabla destino.
5. La tabla destino **no** se conecta a la aplicación, ALB, CloudFront, DNS ni al runtime.
6. Identidad temporal del operador; no se usan claves estáticas ni se leen secretos.
7. Gate humano registrado y coste aprobado.
8. Evidencia saneada: sin correos, tokens, claves ni datos financieros de usuarios reales.

## 3. Comandos exactos (solo tras el Gate)

```powershell
$env:AWS_CONFIG_FILE = "$env:USERPROFILE\.aws\config"
$ORIGEN  = "NEXUM_CORE_H08I"
$DESTINO = "NEXUM_CORE_RESTORE_h09_20261201"
$REGION  = "us-east-2"
$PERFIL  = "nexum"

# 1. Identidad y preflight de solo lectura
aws sts get-caller-identity --region $REGION --profile $PERFIL --output json
aws dynamodb describe-continuous-backups --table-name $ORIGEN --region $REGION --profile $PERFIL --output json
aws dynamodb describe-table --table-name $ORIGEN --region $REGION --profile $PERFIL --output json `
  --query "Table.{Status:TableStatus,Size:TableSizeBytes,Items:ItemCount}"

# 2. Restauración a una tabla NUEVA (no sobrescribe nada)
aws dynamodb restore-table-to-point-in-time `
  --source-table-name $ORIGEN `
  --target-table-name $DESTINO `
  --restore-date-time "2026-12-01T02:00:00Z" `
  --billing-mode-override PAY_PER_REQUEST `
  --sse-specification-override Enabled=true,SSEType=KMS `
  --region $REGION --profile $PERFIL --output json
# Sintaxis AWS CLI v2: --billing-mode-override y --sse-specification-override (NO existen --billing-mode ni
# --sse-specification-enabled en este comando). Antes de ejecutar, el administrador confirma con la ayuda local
# `aws dynamodb restore-table-to-point-in-time help` (solo lectura). Punto valido solo si se ejecuta >= 02:05Z.
# restore-table-to-point-in-time no admite etiquetas: se aplican despues sobre la tabla DESTINO:
$ARN = aws dynamodb describe-table --table-name $DESTINO --region $REGION --profile $PERFIL --query Table.TableArn --output text
aws dynamodb tag-resource --resource-arn $ARN --tags Key=nexum:purpose,Value=restore-verification --region $REGION --profile $PERFIL

# 3. Esperar ACTIVE (repetir cada 30 s; registrar hora de inicio y fin)
aws dynamodb describe-table --table-name $DESTINO --region $REGION --profile $PERFIL --output json `
  --query "Table.{Status:TableStatus,Items:ItemCount,Size:TableSizeBytes,SSE:SSEDescription.Status}"

# 4. Integridad por partición sintética: Query con COUNT, nunca Scan. El CLI v2 pagina solo (suma Count de
#    todas las páginas; no usar --no-paginate) y se registra el consumo de capacidad.
aws dynamodb query --table-name $DESTINO `
  --key-condition-expression "PK = :pk" `
  --expression-attribute-values '{":pk":{"S":"USER#<synthetic-user-id>"}}' `
  --select COUNT --consistent-read --return-consumed-capacity TOTAL --region $REGION --profile $PERFIL --output json
# Misma Query (solo lectura, misma partición sintética) sobre $ORIGEN; los conteos solo se comparan si esa
# partición no recibió escrituras entre el punto restaurado y la consulta. ItemCount de describe-table se
# refresca ~cada 6 h: es indicativo, no prueba de integridad.

# 5. Confirmar que la tabla origen no cambió
aws dynamodb describe-table --table-name $ORIGEN --region $REGION --profile $PERFIL --output json `
  --query "Table.{Status:TableStatus,Size:TableSizeBytes,Items:ItemCount}"

# 6. Limpieza: SOLO la tabla destino
aws dynamodb delete-table --table-name $DESTINO --region $REGION --profile $PERFIL --output json
aws dynamodb describe-table --table-name $DESTINO --region $REGION --profile $PERFIL --output json
# La segunda orden debe devolver ResourceNotFound; se registra como prueba de limpieza.
```

**Nota de ejecución:** `<synthetic-user-id>` es un marcador, no un ID real; se reemplaza por un identificador
sintético acordado antes del drill. Si el shell tiene problemas con comillas, se usa un archivo JSON de valores
con `file://`. En ningún caso se usa `Scan` ni se consultan datos de usuarios reales.

## 4. Coste

| Concepto | Valor | Origen |
|---|---|---|
| Tamaño de la tabla origen | 668 786 bytes ≈ 0.000638 GB | `describe-table` 2026-11-28 |
| Precio de restauración | 0.15 USD/GB | `MATRIZ_FINOPS_130.md` (I-130), documentado; no revalidado hoy |
| GB presupuestados | 1 GB conservador | Supuesto de presupuesto, no un mínimo de AWS afirmado |
| Coste estimado conservador | **0.15 USD** | 1 × 0.15 |
| Coste si se factura por GB real | ≈ **0.000096 USD** | 0.000638 × 0.15 |
| Máximo autorizado | **1.00 USD** | Incluye almacenamiento temporal y desviaciones menores |

No se incluye Cost Explorer (0.01 USD por consulta) ni transferencia entre regiones. El coste real se registra
al cerrar; si supera 1.00 USD, se detiene y se escala. No se modifica el plan Free.

## 5. Criterio de éxito

1. La tabla destino alcanza `ACTIVE` y usa SSE.
2. `ItemCount` y `TableSizeBytes` son coherentes con el punto de restauración.
3. Las consultas por particiones sintéticas devuelven los conteos esperados sin `Scan`.
4. La tabla origen conserva sus conteos y tamaño antes/después.
5. Se registra la duración real desde el Gate hasta la validación (RTO).
6. Se registra la diferencia entre el último punto restaurable y el punto elegido (RPO).
7. La tabla destino se elimina y `describe-table` devuelve `ResourceNotFound`.
8. Se registra el coste observado y no se publican datos personales.
9. El runbook `RUNBOOK_RESTAURACION.md` se recorre en sus 13 fases.

Si falla cualquier punto, el drill es `FAIL`; no se convierte en `PASS` por haber creado la tabla.

## 6. Medición RTO/RPO con las 13 fases

La plantilla está en `drill_restore_pitr_plan.json` (`medicion_rto_rpo.solicitud`). Las duraciones están en cero
a propósito: son un esquema, no una medición. Durante el drill se sustituyen por minutos reales y se ejecuta:

```powershell
py -3 herramientas/verificar_recuperacion.py medir-recuperacion --solicitud fases.json
```

| Fase | Evidencia que se registra |
|---|---|
| `incidente` | Hora de detección y motivo del drill. |
| `contencion` | Confirmación de que no se toca producción. |
| `pausa_escrituras` | No aplica al drill de lectura; se documenta la decisión. |
| `identificacion_respaldo` | `LatestRestorableDateTime` y punto elegido. |
| `verificacion` | Estado de PITR y ventana de 35 días. |
| `revision_finops` | Coste estimado y créditos. |
| `gate_humano` | Frase y SHA del plan. |
| `restore_aislado` | Comando y hora de inicio/fin. |
| `validacion_financiera` | Conteos/checksums e invariantes sobre datos sintéticos. |
| `reconciliacion` | Comparación con la tabla origen. |
| `reanudacion` | No hay servicio que reanudar; se documenta. |
| `monitoreo` | Salud de producción sin cambios. |
| `cierre` | Limpieza, coste y evidencia. |

`medir-recuperacion` solo emite `CUMPLE_SIMULADO`; **no** acredita RTO/RPO reales. La ratificación humana y el
resultado del drill siguen pendientes.

## 7. Cleanup y aborto

- **Cleanup normal:** eliminar solo `NEXUM_CORE_RESTORE_h09_20261201`, confirmar `ResourceNotFound`, registrar
  hora y coste.
- **Aborto:** si la restauración no alcanza `ACTIVE` en 60 min, si el coste supera 1.00 USD o si se detecta
  cualquier acceso a datos reales, se detiene la validación, se elimina la tabla destino con el mismo
  procedimiento y se registra `FAIL`/`ABORTADO`.
- **Nunca** se elimina, modifica o restaura sobre `NEXUM_CORE_H08I`.

## 7.1 Evidencia previa y brecha (Q20/Q34)

- **Satisfecho:** preflight de solo lectura 2026-11-30 (cuenta `713797602090`, PITR `ENABLED`, ventana
  2026-11-10 a 2026-11-30, destino inexistente); contrato local del drill y restore sintético de 16 códigos
  (`verificar_backup_restore.py`), que son fixtures y **no** una restauración real.
- **Falta:** ningún restore AWS ejecutado; RTO/RPO no medidos; integridad de la tabla restaurada y limpieza no
  demostradas; la sintaxis CLI de este documento está `NOT_VERIFIED` contra `help` local. Q20 y Q34 siguen
  abiertos hasta ejecutar este drill con Gate. `medir-recuperacion` solo emite `CUMPLE_SIMULADO`.
- Este documento sustituye al procedimiento con `Scan` de `COMANDOS_MANUALES_H09F.md` (H08).

## 8. Gate solicitado

El orquestador debe solicitar al Scrum Master:

```text
APRUEBO_DRILL_RESTORE_PITR_H09_20261201
APRUEBO_COSTE_RESTORE_H09_0_15_USD
```

Sin ambas frases, este documento permanece `PREPARADO_NO_EJECUTADO` y no se ejecuta ningún comando mutante.
