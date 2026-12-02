<#
.SYNOPSIS
    Unico camino soportado para aplicar un plan Terraform en H09 (Q8).

.DESCRIPTION
    Politica: `terraform apply` directo queda PROHIBIDO. Toda aplicacion pasa por
    este envoltorio, que encadena y falla cerrado:

      1. rechaza banderas destructivas o que cambian el alcance del plan
         (-auto-approve, -target, -destroy, -refresh-only);
      2. exige el plan, los dos var-files, el SHA-256 autorizado y el entorno
         Terraform inicializado; si falta cualquier pieza, aborta;
      3. recalcula el SHA-256 del archivo y lo compara EXACTAMENTE con el
         autorizado (64 hex); un byte distinto aborta;
      4. invoca `herramientas/verificar_plan_h09.py --productivo` con el plan
         binario, el SHA, los dos var-files, el env-dir y las autorizaciones
         exactas por direccion;
      5. solo si la guardia devuelve 0 ejecuta `terraform apply "<plan>"`, nunca
         con `-auto-approve` ni con banderas de alcance;
      6. escribe evidencia JSON en `dist/apply/` (hash, hora UTC, usuario,
         resultado de guardia y apply, codigo de salida) en toda salida.

    No imprime tfvars ni valores de atributos. No copia el plan al entorno.
    La autorizacion humana se concede fuera del proceso; este script solo
    verifica que el plan aplicado es exactamente el autorizado.

.PARAMETER PlanFile
    Ruta del `.tfplan` autorizado.

.PARAMETER Sha256
    SHA-256 (64 hex) del plan aprobado por el humano.

.PARAMETER VarFileFaseBase
    `fase-base.tfvars` vigente.

.PARAMETER VarFileRelease
    `release-<version>.tfvars` del release autorizado.

.PARAMETER PermitirRecurso
    Autorizaciones exactas `DIRECCION|acciones|atributos`. Repetible.

.PARAMETER PermitirWafCambio
    Categorias WAF autorizadas de forma independiente. Repetible.

.PARAMETER EnvDir
    Directorio del entorno Terraform inicializado.

.PARAMETER Region
    Region esperada del backend.

.PARAMETER MaxCreates
    Maximo de recursos a crear que acepta la guardia (entero >= 0; por defecto 0,
    igual que la guardia). Valor invalido aborta antes de cualquier accion. No
    ampliar sin Gate (p. ej. 2 solo para WAF logging).

.PARAMETER EvidenciaDir
    Directorio de evidencia (por defecto `dist/apply`).

.PARAMETER IdBloqueo
    Opcional. `run_id` del bloqueo de promocion cuando este apply forma parte de una promocion ASISTIDA que
    ya lo adquirio (origen `asistido`). Sin el, cualquier promocion ACTIVA bloquea el apply.

.PARAMETER RecuperacionAutorizada
    Decision del propietario: el apply NO consulta el bloqueo de promociones (recuperacion). Exige `-Motivo`
    (15+ caracteres) y deja evidencia local. Nunca libera ni modifica el bloqueo.

.PARAMETER Motivo
    Motivo de la recuperacion autorizada.

.PARAMETER PerfilAws
    Perfil AWS para consultar el bloqueo (SSM). Por defecto, el del entorno.

.EXAMPLE
    pwsh -File herramientas/nexum_apply.ps1 `
        -PlanFile C:\custodia\h09.tfplan -Sha256 <SHA256> `
        -VarFileFaseBase C:\custodia\fase-base.tfvars `
        -VarFileRelease C:\custodia\release-v0230.tfvars `
        -PermitirRecurso 'module.computo[0].aws_launch_template.backend|update|user_data'
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$PlanFile,
    [Parameter(Mandatory = $true)][string]$Sha256,
    [Parameter(Mandatory = $true)][string]$VarFileFaseBase,
    [Parameter(Mandatory = $true)][string]$VarFileRelease,
    [string[]]$PermitirRecurso = @(),
    [string[]]$PermitirWafCambio = @(),
    [string]$EnvDir = 'infra/terraform/envs/h08i',
    [string]$Region = 'us-east-2',
    [string]$EvidenciaDir = 'dist/apply',
    [ValidatePattern('^[0-9]{1,4}$')][string]$MaxCreates = '0',
    [string]$IdBloqueo = '',
    [switch]$RecuperacionAutorizada,
    [string]$Motivo = '',
    [string]$PerfilAws = '',
    # Se declara solo para poder rechazarla con un mensaje propio; nunca se usa.
    [switch]$AutoApprove,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$Resto = @()
)

$ErrorActionPreference = 'Stop'
$raiz = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$guardia = Join-Path $raiz 'herramientas/verificar_plan_h09.py'
$marca = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
. (Join-Path $PSScriptRoot 'guardia_bloqueo.ps1')

function Fallo([string]$mensaje, [int]$codigo = 1) {
    Write-Host "ABORTADO: $mensaje"
    exit $codigo
}

function Escribir-Evidencia {
    param(
        [string]$Resultado,
        [string]$GuardiaResultado,
        [int]$GuardiaCodigo,
        [string]$ApplyResultado,
        [int]$ApplyCodigo,
        [string]$Detalle,
        [string]$PlanSha = '',
        [long]$PlanBytes = 0
    )
    try {
        if (-not (Test-Path $EvidenciaDir)) { New-Item -ItemType Directory -Path $EvidenciaDir -Force | Out-Null }
        $evidencia = [ordered]@{
            herramienta       = 'nexum_apply.ps1'
            version           = 'H09F-1'
            hora_utc          = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
            usuario           = [string]$env:USERNAME
            equipo            = [string]$env:COMPUTERNAME
            plan              = [ordered]@{
                archivo        = [System.IO.Path]::GetFileName($PlanFile)
                bytes          = $PlanBytes
                sha256         = $PlanSha
                sha_autorizado = $Sha256
            }
            var_files         = [ordered]@{
                fase_base = [System.IO.Path]::GetFileName($VarFileFaseBase)
                release   = [System.IO.Path]::GetFileName($VarFileRelease)
            }
            permisos          = @($PermitirRecurso)
            permisos_waf      = @($PermitirWafCambio)
            guardia           = [ordered]@{ resultado = $GuardiaResultado; codigo = $GuardiaCodigo }
            apply             = [ordered]@{ resultado = $ApplyResultado; codigo = $ApplyCodigo }
            resultado         = $Resultado
            detalle           = $Detalle
        }
        $texto = ($evidencia | ConvertTo-Json -Depth 6) + "`n"
        $destino = Join-Path $EvidenciaDir ("apply-{0}-{1}.json" -f $marca, $PID)
        [System.IO.File]::WriteAllText($destino, $texto, (New-Object System.Text.UTF8Encoding($false)))
        Write-Host "EVIDENCIA=$destino"
    } catch {
        Write-Host "ABORTADO: no se pudo escribir la evidencia ($($_.Exception.Message))"
        exit 1
    }
}

# --- 1. Banderas prohibidas -------------------------------------------------
$prohibidas = @('-auto-approve', '-target', '-destroy', '-refresh-only')
$invocacion = [string]$MyInvocation.Line
$residual = ($Resto -join ' ')
foreach ($bandera in $prohibidas) {
    if ($invocacion -match [regex]::Escape($bandera) -or $residual -match [regex]::Escape($bandera)) {
        Fallo "bandera prohibida ${bandera}: el alcance y el modo del apply no se negocian aqui"
    }
}
if ($AutoApprove) { Fallo 'bandera prohibida -auto-approve' }
if (@($Resto).Count -gt 0) { Fallo "argumentos no reconocidos: $residual" }

# --- 2. Presencia de todas las piezas --------------------------------------
if (-not (Test-Path $guardia)) { Fallo "no existe la guardia $guardia" }
foreach ($pieza in @($PlanFile, $VarFileFaseBase, $VarFileRelease)) {
    if (-not (Test-Path -LiteralPath $pieza -PathType Leaf)) { Fallo "no existe $pieza" }
}
if (-not (Test-Path $EnvDir -PathType Container)) { Fallo "no existe el entorno Terraform $EnvDir" }
if ($Sha256 -notmatch '^[0-9a-fA-F]{64}$') { Fallo 'Sha256 debe ser 64 hex' }

# --- 3. SHA-256 exacto ------------------------------------------------------
$planAbs = (Resolve-Path -LiteralPath $PlanFile).Path
$bytes = (Get-Item -LiteralPath $planAbs).Length
if ($bytes -le 0) { Fallo 'el plan esta vacio' }
$shaActual = (Get-FileHash -Algorithm SHA256 -LiteralPath $planAbs).Hash
if ($shaActual -ne $Sha256.ToUpperInvariant()) {
    Escribir-Evidencia -Resultado 'RECHAZADO' -GuardiaResultado 'NO_EJECUTADA' -GuardiaCodigo -1 `
        -ApplyResultado 'NO_EJECUTADA' -ApplyCodigo -1 -Detalle 'SHA_DISTINTO' `
        -PlanSha $shaActual -PlanBytes $bytes
    $mensaje = 'SHA distinto del autorizado (actual={0}... esperado={1}...)' -f $shaActual.Substring(0, 16), $Sha256.Substring(0, 16)
    Fallo $mensaje
}
Write-Host "PLAN=$planAbs BYTES=$bytes SHA256=$shaActual"

# --- 4. Herramientas obligatorias (fail closed) -----------------------------
if (-not (Get-Command py -ErrorAction SilentlyContinue)) { Fallo 'no se encontro `py -3`' }
if (-not (Get-Command terraform -ErrorAction SilentlyContinue)) { Fallo 'no se encontro terraform' }

# --- 4. Guardia de planificacion (antes de cualquier apply) -----------------
$envAbs = (Resolve-Path -LiteralPath $EnvDir).Path
$argsGuardia = @($guardia, '--productivo', '--tfplan', $planAbs, '--sha-autorizado', $shaActual,
    '--contexto', $VarFileFaseBase, $VarFileRelease, '--env-dir', $envAbs, '--region', $Region)
# Con `pwsh -File` un parametro de tipo arreglo llega como una sola cadena: `;` separa autorizaciones.
foreach ($p in $PermitirRecurso) { foreach ($q in ($p -split ';')) { if ($q.Trim()) { $argsGuardia += @('--permitir', $q.Trim()) } } }
foreach ($w in $PermitirWafCambio) { foreach ($q in ($w -split ';')) { if ($q.Trim()) { $argsGuardia += @('--permitir-waf-cambio', $q.Trim()) } } }
$argsGuardia += @('--max-creates', $MaxCreates)

Write-Host '[1/2] Guardia de planificacion'
& py -3 @argsGuardia
$rcGuardia = $LASTEXITCODE
if ($rcGuardia -ne 0) {
    Escribir-Evidencia -Resultado 'RECHAZADO' -GuardiaResultado 'PLAN_RECHAZADO' -GuardiaCodigo $rcGuardia `
        -ApplyResultado 'NO_EJECUTADA' -ApplyCodigo -1 -Detalle 'GUARDIA_RECHAZO' `
        -PlanSha $shaActual -PlanBytes $bytes
    Fallo "la guardia rechazo el plan (rc=$rcGuardia)"
}

# --- 4b. Bloqueo de promociones: SOLO en el apply mutante (nunca plan, lecturas ni recuperacion) --------
Write-Host '[1b/2] Bloqueo de promociones'
$rcBloqueo = Invoke-GuardiaBloqueo -Raiz $raiz -Region $Region -PerfilAws $PerfilAws -IdBloqueo $IdBloqueo `
    -RecuperacionAutorizada:$RecuperacionAutorizada -Motivo $Motivo -EvidenciaDir $EvidenciaDir
if ($rcBloqueo -ne 0) {
    Escribir-Evidencia -Resultado 'RECHAZADO' -GuardiaResultado 'PLAN_ACEPTADO' -GuardiaCodigo 0 `
        -ApplyResultado 'NO_EJECUTADA' -ApplyCodigo -1 -Detalle "BLOQUEO_PROMOCION_RC_$rcBloqueo" `
        -PlanSha $shaActual -PlanBytes $bytes
    Fallo "bloqueo de promociones (rc=$rcBloqueo): el apply no se ejecuta"
}

# --- 5. Apply del archivo exacto, sin banderas de alcance -------------------
if (-not (Test-Path $EvidenciaDir)) { New-Item -ItemType Directory -Path $EvidenciaDir -Force | Out-Null }
$logApply = Join-Path $EvidenciaDir ("apply-{0}.log" -f $marca)
Write-Host '[2/2] terraform apply del plan autorizado (sin -auto-approve)'
Push-Location $envAbs
try {
    terraform apply $planAbs 2>&1 | Tee-Object -FilePath $logApply | Select-Object -Last 8
    $rcApply = $LASTEXITCODE
} finally { Pop-Location }

if ($rcApply -ne 0) {
    Escribir-Evidencia -Resultado 'FALLIDO' -GuardiaResultado 'PLAN_ACEPTADO' -GuardiaCodigo 0 `
        -ApplyResultado 'ERROR' -ApplyCodigo $rcApply -Detalle "APPLY_RC_$rcApply" `
        -PlanSha $shaActual -PlanBytes $bytes
    Fallo "terraform apply fallo (rc=$rcApply)"
}

Escribir-Evidencia -Resultado 'APLICADO' -GuardiaResultado 'PLAN_ACEPTADO' -GuardiaCodigo 0 `
    -ApplyResultado 'OK' -ApplyCodigo 0 -Detalle 'APPLY_OK' `
    -PlanSha $shaActual -PlanBytes $bytes
Write-Host "APPLY_COMPLETO SHA256=$shaActual"
exit 0
