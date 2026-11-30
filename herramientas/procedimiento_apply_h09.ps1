<#
.SYNOPSIS
    Procedimiento productivo unico para aplicar Terraform en H09.

.DESCRIPTION
    Fuerza la secuencia completa y no permite saltarse el guardia:

      1. Preflight de contexto (var-files exactos, backend, entorno limpio).
      2. `terraform plan` guardado en custodia.
      3. SHA-256 del plan.
      4. `terraform show -json` generado por el guardia sobre ESE plan.
      5. Guardia estructural (fallo cerrado).
      6. Resumen sanitizado.
      7. Gate humano ligado al SHA y al alcance.
      8. Re-verificacion del SHA y del guardia.
      9. `terraform apply` del archivo exacto (sin -auto-approve).
     10. Verificacion posterior y resumen.

    Un JSON externo no puede certificar el plan: el guardia genera el suyo con
    `terraform show -json` sobre el binario autorizado (modo `--productivo`).

    No imprime valores de atributos ni contenido de tfvars: los planes contienen
    secretos en claro.

.PARAMETER Base
    `fase-base.tfvars` (contiene principal, credencial Redis y desplegar_aplicacion).

.PARAMETER Release
    `release-<version>.tfvars` vigente. Debe ir en segundo lugar.

.PARAMETER EnvDir
    Directorio del entorno Terraform (por defecto infra/terraform/envs/h08i).

.PARAMETER Custodia
    Directorio de custodia donde se guarda el plan.

.PARAMETER Nombre
    Etiqueta del plan y del Gate (por defecto `h09`).

.PARAMETER Permitir
    Autorizaciones exactas `DIRECCION|acciones|atributos`. Repetible.

.PARAMETER PermitirWaf
    Categorias WAF autorizadas (default_action, override, prioridad, rate_limit, reglas, ventana).

.PARAMETER Region
    Region esperada (por defecto us-east-2).

.PARAMETER SoloPlan
    Se detiene tras el resumen sanitizado y el SHA (no pide Gate ni aplica).

.EXAMPLE
    pwsh -File herramientas/procedimiento_apply_h09.ps1 `
        -Base C:\custodia\fase-base.tfvars `
        -Release C:\custodia\release-v0221c.tfvars `
        -Custodia C:\custodia -Nombre h09-kms `
        -Permitir 'module.observabilidad[0].aws_kms_key.alertas[0]|update|policy'
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Base,
    [Parameter(Mandatory = $true)][string]$Release,
    [Parameter(Mandatory = $true)][string]$Custodia,
    [string]$EnvDir = 'infra/terraform/envs/h08i',
    [string]$Nombre = 'h09',
    [string[]]$Permitir = @(),
    [string[]]$PermitirWaf = @(),
    [string]$Region = 'us-east-2',
    [switch]$SoloPlan
)

$ErrorActionPreference = 'Stop'
$raiz = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$guardia = Join-Path $raiz 'herramientas/verificar_plan_h09.py'
$plan = Join-Path $Custodia "$Nombre.tfplan"
$log = Join-Path $Custodia "$Nombre-plan.log"

function Paso($n, $texto) { Write-Host "[$n/10] $texto" }

# 1. Preflight de contexto ---------------------------------------------------
Paso 1 'Preflight de contexto'
if (-not (Test-Path $guardia)) { throw "No existe el guardia: $guardia" }
if (-not (Test-Path $Base)) { throw "No existe -Base: $Base" }
if (-not (Test-Path $Release)) { throw "No existe -Release: $Release" }
if (-not (Test-Path $Custodia)) { throw "No existe -Custodia: $Custodia" }

$argsContexto = @($guardia, '--contexto', $Base, $Release, '--env-dir', $EnvDir, '--region', $Region)
& py -3 @argsContexto
if ($LASTEXITCODE -ne 0) { throw 'Preflight de contexto RECHAZADO: no se genera plan.' }

# 2. Plan guardado -----------------------------------------------------------
Paso 2 'Generando plan guardado'
Push-Location $EnvDir
try {
    terraform plan -input=false -var-file $Base -var-file $Release -out $plan 2>&1 |
        Tee-Object -FilePath $log | Select-Object -Last 12
    if ($LASTEXITCODE -ne 0) { throw 'terraform plan fallo' }
} finally { Pop-Location }

# 3. SHA-256 -----------------------------------------------------------------
Paso 3 'Calculando SHA-256 del plan'
if (-not (Test-Path $plan)) { throw "No se genero el plan: $plan" }
$sha = (Get-FileHash -Algorithm SHA256 -Path $plan).Hash
$bytes = (Get-Item $plan).Length
Write-Host "PLAN archivo=$plan bytes=$bytes sha256=$sha"

# 4 y 5. Guardia en modo productivo (genera el JSON desde el plan) ------------
Paso 4 'Generando JSON desde el plan autorizado (terraform show)'
Paso 5 'Guardia estructural (fallo cerrado)'
$argsGuardia = @($guardia, '--productivo', '--tfplan', $plan, '--sha-autorizado', $sha)
foreach ($p in $Permitir) { $argsGuardia += @('--permitir', $p) }
foreach ($w in $PermitirWaf) { $argsGuardia += @('--permitir-waf-cambio', $w) }
& py -3 @argsGuardia
if ($LASTEXITCODE -ne 0) { throw 'Guardia RECHAZO el plan: no se aplica.' }

# 6. Resumen sanitizado ------------------------------------------------------
Paso 6 'Resumen sanitizado'
Write-Host "  plan: $plan"
Write-Host "  bytes: $bytes"
Write-Host "  sha256: $sha"
Write-Host "  autorizaciones: $($Permitir -join ' ; ')"
Write-Host "  waf: $($PermitirWaf -join ', ')"

if ($SoloPlan) {
    Write-Host 'SoloPlan: detenido antes del Gate. Nada aplicado.'
    exit 0
}

# 7. Gate humano ligado a SHA y alcance --------------------------------------
Paso 7 'Gate humano'
$fraseEsperada = "APRUEBO_APPLY_$($Nombre.ToUpper())_SHA256_$sha"
Write-Host ''
Write-Host 'Para aplicar, escriba EXACTAMENTE:'
Write-Host "  $fraseEsperada"
$frase = Read-Host 'Frase de autorizacion'
if ($frase -ne $fraseEsperada) {
    Write-Host 'Gate NO concedido o alterado. No se aplica.'
    exit 1
}

# 8. Re-verificacion ---------------------------------------------------------
Paso 8 'Re-verificando SHA y guardia antes de aplicar'
$sha2 = (Get-FileHash -Algorithm SHA256 -Path $plan).Hash
if ($sha2 -ne $sha) { throw 'El plan cambio entre el Gate y el apply. Abortado.' }
& py -3 @argsGuardia
if ($LASTEXITCODE -ne 0) { throw 'El guardia dejo de aceptar el plan. Abortado.' }

# 9. Apply del archivo exacto ------------------------------------------------
Paso 9 'terraform apply del plan autorizado (sin -auto-approve)'
Push-Location $EnvDir
try {
    Copy-Item $plan (Join-Path $EnvDir (Split-Path -Leaf $plan)) -Force
    terraform apply (Split-Path -Leaf $plan) 2>&1 | Tee-Object -FilePath "$log.apply" | Select-Object -Last 12
    $rc = $LASTEXITCODE
    Remove-Item (Join-Path $EnvDir (Split-Path -Leaf $plan)) -Force -ErrorAction SilentlyContinue
} finally { Pop-Location }
if ($rc -ne 0) { throw "terraform apply fallo (rc=$rc)" }

# 10. Verificacion posterior -------------------------------------------------
Paso 10 'Verificacion posterior'
Push-Location $EnvDir
try {
    terraform plan -input=false -var-file $Base -var-file $Release -detailed-exitcode 2>&1 |
        Select-Object -Last 6
    switch ($LASTEXITCODE) {
        0 { Write-Host 'POST_APPLY: sin cambios pendientes (reconciliado)' }
        2 { Write-Host 'POST_APPLY: quedan cambios pendientes; revisar con Gate propio' }
        default { Write-Host "POST_APPLY: terraform plan fallo (rc=$LASTEXITCODE)" }
    }
} finally { Pop-Location }

Write-Host "APPLY_COMPLETO sha256=$sha"
exit 0
