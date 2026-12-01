# Comandos manuales definitivos — Q6 y drill de restore

| Campo | Valor |
|---|---|
| Documento | `sdd/_control/H08/COMANDOS_MANUALES_H09F.md` |
| Motivo | La política de herramientas de la sesión deniega `Remove-Item` y toda mutación AWS (`permission.rejected`) |
| Regla | Cada script valida antes de actuar y **aborta** si algo no coincide. Ningún borrado es incondicional |

## 0. Contexto obligatorio (ambos bloques)

```powershell
$env:AWS_CONFIG_FILE = "$env:USERPROFILE\.aws\config"
$env:AWS_PROFILE      = 'nexum'
$env:AWS_REGION       = 'us-east-2'
$cuenta = aws sts get-caller-identity --query Account --output text
if ($cuenta -ne '713797602090') { throw "CUENTA_INESPERADA: $cuenta" }
Write-Output "Cuenta OK: $cuenta"
```

## 1. Q6 — borrado de los dos planes derivados

Precondiciones: (a) `release-faseD.tfvars` y `v4.secrets.json` legibles y con la **misma**
credencial; (b) hash de cada archivo idéntico al autorizado; (c) el archivo es un
`terraform show -json` de un **plan** (tiene `resource_changes`), no un state.

```powershell
$objetivos = @(
  @{ ruta = 'C:\Nexum-Custodia\H09-90-20261128\plan.json';
     sha  = '40b87c8c1ad2ce6435b53d0255cffc876458fff75e3af508c694a1053ea0d430' },
  @{ ruta = 'C:\Proyectos\Nexum\Nexum-Backend\dist\h09\h09-v0221-plan.json';
     sha  = 'b855112ce2e93c0783554aadef223bbdd178673a6307c6200057b87b2cbb9848' }
)

foreach ($o in $objetivos) {
  if (-not (Test-Path $o.ruta)) { throw "NO_EXISTE: $($o.ruta)" }
  $real = (Get-FileHash $o.ruta -Algorithm SHA256).Hash.ToLower()
  if ($real -ne $o.sha) { throw "SHA_DISTINTO en $($o.ruta): $real" }
  $json = Get-Content $o.ruta -Raw | ConvertFrom-Json -AsHashtable
  if (-not ($json.ContainsKey('resource_changes') -and $json.ContainsKey('planned_values'))) {
    throw "NO_ES_UN_PLAN: $($o.ruta)"
  }
  Write-Output "VERIFICADO: $($o.ruta)"
}

# Solo si TODOS pasaron la verificacion:
foreach ($o in $objetivos) { Remove-Item -LiteralPath $o.ruta -ErrorAction Stop }
Write-Output 'BORRADO_OK'
```

**Condiciones de parada:** cuenta distinta, archivo ausente, hash distinto, JSON que no sea un plan,
o error de permisos. En cualquiera, **no borrar**.

**No autorizado:** los 17 `.tfplan`, `state-eb77efa.json` (export de state), `v3/v4.secrets.json`,
`*.dpapi`, `fase-base-faseD.tfvars`, `release-faseD*.tfvars`, cualquier `tfstate`.

## 2. Drill de restore (Q20 + Q34)

> **SUSTITUIDO POR** `sdd/_control/H09/DRILL_RESTORE_PITR.md` (procedimiento único: destino generado con sello UTC,
> instante desde `describe-continuous-backups`, Gate de restore y Gate de limpieza separados). El bloque siguiente se
> conserva como historial y no debe ejecutarse.

Preflight ya verificado por el agente: PITR `ENABLED` (35 días), ventana
`2026-11-10T20:18:36-06:00` → `2026-11-30T12:26:55-06:00`, destino inexistente, salud 200/200.
**No hay evidencia previa de un restore AWS**: `RESTORE_AWS_NOT_RUN` en I-130. La brecha que
justifica este drill es exactamente RTO/RPO nunca medidos.

```powershell
$origen  = 'NEXUM_CORE_H08I'
$destino = 'NEXUM_CORE_RESTORE_h09f'
$punto   = (Get-Date).ToUniversalTime().AddMinutes(-10).ToString('yyyy-MM-ddTHH:mm:ssZ')

# 1) Preflight
$pitr = aws dynamodb describe-continuous-backups --table-name $origen `
  --query 'ContinuousBackupsDescription.PointInTimeRecoveryDescription' --output json | ConvertFrom-Json
if ($pitr.PointInTimeRecoveryStatus -ne 'ENABLED') { throw 'PITR_NO_HABILITADO' }
$t = [datetime]$punto
if ($t -lt [datetime]$pitr.EarliestRestorableDateTime -or $t -gt [datetime]$pitr.LatestRestorableDateTime) {
  throw 'PUNTO_FUERA_DE_VENTANA'
}
aws dynamodb describe-table --table-name $destino 2>$null
if ($LASTEXITCODE -eq 0) { throw "DESTINO_YA_EXISTE: $destino" }

# 2) Restore con medicion de RTO
$inicio = Get-Date
aws dynamodb restore-table-to-point-in-time `
  --source-table-name $origen --target-table-name $destino `
  --restore-date-time $punto --billing-mode-override PAY_PER_REQUEST `
  --sse-specification-override Enabled=true,SSEType=KMS --region us-east-2 | Out-Null
# Procedimiento UNICO de restore: este y sdd/_control/H09/DRILL_RESTORE_PITR.md (Query, sin Scan). Cuenta/region
# us-east-2 deben confirmarse con `aws sts get-caller-identity` (713797602090). Etiqueta nexum:purpose: tag-resource
# posterior sobre la tabla DESTINO (el restore no admite etiquetas).
do { Start-Sleep -Seconds 10
     $st = aws dynamodb describe-table --table-name $destino --query 'Table.TableStatus' --output text
} while ($st -ne 'ACTIVE' -and ((Get-Date) - $inicio).TotalMinutes -lt 60)
if ($st -ne 'ACTIVE') { throw 'RESTORE_NO_ACTIVO_EN_60MIN' }
$rto = [math]::Round(((Get-Date) - $inicio).TotalSeconds, 1)
Write-Output "RTO_SEGUNDOS=$rto PUNTO=$punto"

# 3) Integridad SOLO por conteos y estructura (sin leer contenido financiero)
#    NUNCA Scan (ni en la tabla de produccion ni en la restaurada): Query COUNT sobre UNA particion sintetica.
#    El CLI v2 pagina solo (suma Count); se registra el consumo de capacidad.
$pkSintetica = '{":pk":{"S":"USER#<synthetic-user-id>"}}'   # marcador: sustituir por un ID sintetico acordado
$cDestino = aws dynamodb query --table-name $destino --key-condition-expression 'PK = :pk' `
  --expression-attribute-values $pkSintetica --select COUNT --consistent-read `
  --return-consumed-capacity TOTAL --output json
$cOrigen  = aws dynamodb query --table-name $origen  --key-condition-expression 'PK = :pk' `
  --expression-attribute-values $pkSintetica --select COUNT --consistent-read `
  --return-consumed-capacity TOTAL --output json
aws dynamodb describe-table --table-name $destino `
  --query 'Table.{sse:SSEDescription.Status,keys:KeySchema}' --output json
Write-Output "QUERY_ORIGEN=$cOrigen QUERY_DESTINO=$cDestino"

# 4) Borrado de la tabla temporal (unico recurso autorizado)
aws dynamodb delete-table --table-name $destino | Out-Null
aws dynamodb wait table-not-exists --table-name $destino
Write-Output 'TABLA_TEMPORAL_ELIMINADA'

# 5) Salud despues
(Invoke-WebRequest 'https://d2lpmqy5w6x9es.cloudfront.net/api/v1/health/live'  -TimeoutSec 20).StatusCode
(Invoke-WebRequest 'https://d2lpmqy5w6x9es.cloudfront.net/api/v1/health/ready' -TimeoutSec 20).StatusCode
```

**Condiciones de parada:** PITR deshabilitado, punto fuera de ventana, destino existente, restore sin
`ACTIVE` en 60 min, o diferencia de conteos que no se pueda explicar. Si la integridad falla,
**conservar** la tabla temporal y pedir decisión antes de borrarla.

**Aclaración técnica:** `herramientas/verificar_backup_restore.py verificar-restore` valida un
dataset sintético con 16 códigos; **no** acepta `--tabla` ni `--punto` y no inspecciona una tabla
viva. Por eso la integridad de la tabla restaurada se acredita con **conteos y estructura**.

**Lo que este drill NO acredita:** recuperación integral del servicio, RTO/RPO aprobados ni borrado
de copias históricas. `RTO_RPO_PENDING_HUMAN_APPROVAL` sigue vigente hasta la ratificación.
