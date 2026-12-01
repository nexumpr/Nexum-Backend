# Drill de restore — SUSTITUIDO POR el procedimiento único H09 (Q20/Q34)

| Campo | Valor |
|---|---|
| Documento | `sdd/_control/H08/RESTORE_DRILL_H09F.md` |
| Estado | **SUSTITUIDO POR** `sdd/_control/H09/DRILL_RESTORE_PITR.md` (procedimiento único vigente) |
| Vigente | tabla destino generada `NEXUM_CORE_RESTORE_h09_<yyyyMMddHHmmss>`; Gate `APRUEBO_DRILL_RESTORE_PITR_H09_20261201`; limpieza con Gate `APRUEBO_LIMPIEZA_RESTORE_PITR_H09_20261201`; ventana 2026-12-01 02:00–04:00 UTC |

> Este archivo se conserva solo como historial. **No usar sus comandos.** Discrepancias que el documento único
> resuelve: destino fijo distinto, punto `now − 10 min` en lugar de leer `describe-continuous-backups`, `$punto` sin
> comprobación de rango, RPO definido como "último ítem escrito", ausencia de Gate de limpieza y de preflight de
> cifrado/destino, y espera con `wait table-exists` sin separar RTO observado del objetivo RTO.

## Historial (contenido original, no vigente)

| Campo | Valor |
|---|---|
| Documento | `sdd/_control/H08/RESTORE_DRILL_H09F.md` |
| Estado | **PREPARADO — NO EJECUTADO** |
| Tabla origen | `NEXUM_CORE_H08I` (PITR activo, deletion protection activa) |
| Objetivo | medir RTO/RPO reales y verificar integridad de una restauración |

> Este documento **no** declara un restore realizado. Ejecutarlo exige Gate humano específico por
> el identificador exacto de la operación y la ventana.

## 1. Procedimiento exacto

```powershell
# 1. Fijar el instante de recuperación (UTC, dentro de la ventana PITR de 35 días).
$punto = (Get-Date).ToUniversalTime().AddMinutes(-10).ToString("yyyy-MM-ddTHH:mm:ssZ")
$inicio = Get-Date

# 2. Restaurar SOLO a una tabla nueva con el patron autorizado.
aws dynamodb restore-table-to-point-in-time `
  --source-table-name NEXUM_CORE_H08I `
  --target-table-name NEXUM_CORE_RESTORE_h09f `
  --restore-date-time $punto `
  --billing-mode-override PAY_PER_REQUEST `
  --region us-east-2

# 3. Esperar ACTIVE y registrar el tiempo (RTO medido).
aws dynamodb wait table-exists --table-name NEXUM_CORE_RESTORE_h09f --region us-east-2
$fin = Get-Date

# 4. Verificar integridad con el verificador existente (16 codigos).
py -3 herramientas/verificar_backup_restore.py verificar-restore `
  --tabla NEXUM_CORE_RESTORE_h09f --punto $punto

# 5. Borrar la tabla temporal (unica destruccion permitida del drill).
aws dynamodb delete-table --table-name NEXUM_CORE_RESTORE_h09f --region us-east-2
```

`NEXUM_CORE_RESTORE_h09f` cumple el patrón `^NEXUM_CORE_RESTORE_[a-z0-9]{4,20}$` que ya valida
`herramientas/verificar_backup_restore.py`; **nunca** se restaura sobre la tabla activa.

## 2. Evidencia a registrar

| Campo | Contenido |
|---|---|
| `operation_id` | salida de `restore-table-to-point-in-time` |
| `punto_recuperacion` | `$punto` (UTC) |
| `rto_segundos` | `$fin - $inicio` |
| `rpo_segundos` | diferencia entre el último ítem escrito y `$punto` |
| `filas_restauradas` | conteo por partición `USER#*` |
| `integridad` | salida de `verificar-restore` (debe ser `INTEGRIDAD_OK`) |
| `tabla_eliminada` | confirmación `DELETED` |
| `coste` | almacenamiento de la tabla temporal × horas retenidas |

## 3. Coste y riesgo

- **Coste**: almacenamiento on-demand del tamaño restaurado (≈1 500 ítems, pocos MB) durante
  minutos; del orden de centavos. No se crea capacidad provisionada.
- **Riesgo de disponibilidad**: **nulo sobre la tabla activa**; la restauración es a una tabla
  nueva y PITR no bloquea lecturas ni escrituras.
- **Riesgo operativo**: consumir la ventana PITR mientras la copia se materializa (no afecta a la
  producción) y dejar una tabla temporal si el drill se interrumpe.

## 4. Condiciones de parada

1. Si `$punto` cae fuera de la ventana PITR → abortar y recalcular.
2. Si la tabla destino ya existe → abortar (no se sobrescribe).
3. Si `verificar-restore` devuelve algo distinto de `INTEGRIDAD_OK` → **no** borrar la tabla
   temporal hasta preservar la evidencia.
4. Si el tiempo supera 4 h (RTO objetivo) → registrar el incumplimiento; no ocultarlo.
5. La frase `RTO_RPO_PENDING_HUMAN_APPROVAL` sigue vigente hasta que el responsable ratifique los
   objetivos medidos.

## 5. Qué acredita y qué no

- **Acredita** si se ejecuta: que PITR restaura datos íntegros, en un tiempo medido, sin tocar
  producción.
- **No acredita**: borrado de copias históricas, política de retención legal ni el aviso E015.
  Esos siguen en Q21/Q28.
