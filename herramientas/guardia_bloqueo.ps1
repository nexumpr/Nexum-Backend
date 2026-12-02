<#
.SYNOPSIS
    Funciones compartidas por los wrappers de apply H09 para el bloqueo de promociones (Q31-E3).

.DESCRIPTION
    Se carga por `. herramientas/guardia_bloqueo.ps1` desde `nexum_apply.ps1` y
    `procedimiento_apply_h09.ps1`; no hace nada por si solo.

    Invoke-GuardiaBloqueo consulta el parametro SSM `/nexum/h08i/promocion/bloqueo` mediante
    `herramientas/bloqueo_promocion.py verificar-apply` y devuelve:

      0  permitido (sin parametro, titular asistido, o recuperacion autorizada)
      1  bloqueado (promocion ACTIVA de otro titular, o RECONCILIACION_PENDIENTE)
      2  fallo cerrado (SSM no accesible, CLI ausente, respuesta ilegible)

    SOLO se invoca en el modo MUTANTE (`aplicar` / apply del plan). `plan`, las lecturas y la recuperacion
    nunca pasan por esta guardia. La recuperacion autorizada (`-RecuperacionAutorizada -Motivo`) no consulta
    el cerrojo, deja evidencia local y es decision humana del propietario.

    Escribir-ResumenPlan extrae SOLO conteos (`No changes` / `Plan: A to add, B to change, C to destroy`) de un
    log de plan y escribe un resumen sanitizado para `verificar_reconciliacion_iac.py`. No imprime ni copia
    valores de atributos, tfvars ni el plan.
#>

function Resolve-Python {
    if (Get-Command py -ErrorAction SilentlyContinue) { return @('py', '-3') }
    if (Get-Command python3 -ErrorAction SilentlyContinue) { return @('python3') }
    if (Get-Command python -ErrorAction SilentlyContinue) { return @('python') }
    return @()
}

function Invoke-GuardiaBloqueo {
    param(
        [Parameter(Mandatory = $true)][string]$Raiz,
        [string]$Region = 'us-east-2',
        [string]$PerfilAws = '',
        [string]$IdBloqueo = '',
        [switch]$RecuperacionAutorizada,
        [string]$Motivo = '',
        [string]$EvidenciaDir = 'dist/apply'
    )
    $herramienta = Join-Path $Raiz 'herramientas/bloqueo_promocion.py'
    $python = @(Resolve-Python)
    if (-not (Test-Path -LiteralPath $herramienta) -or $python.Count -eq 0) {
        Write-Host 'BLOQUEO_PROMOCION_NO_CONSULTABLE: falta la herramienta o Python; fallo cerrado.'
        Write-Host 'Recuperacion: -RecuperacionAutorizada -Motivo ''<motivo>'' (decision del propietario).'
        return 2
    }
    $argumentos = @($herramienta, '--region', $Region)
    if ($PerfilAws) { $argumentos += @('--perfil', $PerfilAws) }
    $argumentos += @('verificar-apply')
    if ($IdBloqueo) { $argumentos += @('--id-bloqueo', $IdBloqueo) }
    if ($RecuperacionAutorizada) {
        $argumentos += @('--recuperacion-autorizada', '--motivo', $Motivo, '--evidencia-dir', (Join-Path $EvidenciaDir 'bloqueo'))
    }
    $ejecutable = $python[0]
    $prefijo = @($python | Select-Object -Skip 1)
    $salida = & $ejecutable @prefijo @argumentos 2>&1
    $rc = $LASTEXITCODE
    Write-Host ("BLOQUEO_PROMOCION: " + (($salida | ForEach-Object { [string]$_ }) -join ' '))
    if ($rc -eq 0) { return 0 }
    if ($rc -eq 1) {
        Write-Host 'BLOQUEO_PROMOCION_RECHAZA: hay una promocion activa de otro titular, una reconciliacion IaC pendiente o un motivo ausente.'
        Write-Host 'Consulta: py -3 herramientas/bloqueo_promocion.py estado'
        Write-Host 'Reconciliacion pendiente: fija el pin en la custodia, comprueba No changes con -Modo plan y ejecuta herramientas/verificar_reconciliacion_iac.py y bloqueo_promocion.py liberar (--run-id del titular, --refreshes-json, --confirmo-propietario nexumpr).'
        Write-Host 'Recuperacion autorizada (solo propietario): -RecuperacionAutorizada -Motivo ''<motivo>''.'
        return 1
    }
    Write-Host 'BLOQUEO_PROMOCION_NO_CONSULTABLE: SSM no es accesible (permisos, red, perfil); fallo cerrado solo para el apply.'
    Write-Host 'El plan y las lecturas no se ven afectados. Recuperacion: -RecuperacionAutorizada -Motivo ''<motivo>'' o corregir el acceso a SSM.'
    return 2
}

function Escribir-ResumenPlan {
    param(
        [Parameter(Mandatory = $true)][string]$LogPath,
        [Parameter(Mandatory = $true)][string]$Destino
    )
    if (-not (Test-Path -LiteralPath $LogPath)) { return $false }
    $texto = (Get-Content -LiteralPath $LogPath -Raw) -replace '\x1b\[[0-9;]*m', ''
    $add = 0; $change = 0; $destroy = 0; $sinCambios = $false
    if ($texto -match 'Error:') { return $false }
    if ($texto -match '(?i)No changes\.') {
        $sinCambios = $true
    } elseif ($texto -match 'Plan:\s*(\d+)\s+to add,\s*(\d+)\s+to change,\s*(\d+)\s+to destroy') {
        $add = [int]$Matches[1]; $change = [int]$Matches[2]; $destroy = [int]$Matches[3]
        $sinCambios = (($add + $change + $destroy) -eq 0)
    } else {
        return $false
    }
    $resumen = [ordered]@{
        sin_cambios = $sinCambios
        add         = $add
        change      = $change
        destroy     = $destroy
        generado_utc = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
        fuente      = 'wrapper'
    }
    [System.IO.File]::WriteAllText($Destino, (($resumen | ConvertTo-Json) + "`n"), (New-Object System.Text.UTF8Encoding($false)))
    return $true
}
