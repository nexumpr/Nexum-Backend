<#
.SYNOPSIS
    Procedimiento productivo unico de Terraform para H09 (dos modos separados).

.DESCRIPTION
    Modo `plan`    : preflight + plan guardado + SHA-256 + JSON propio + guardia + resumen.
    Modo `aplicar` : re-verifica SHA y guardia y aplica EXACTAMENTE el archivo autorizado.

    La separacion existe porque la autorizacion humana se concede entre ambos modos
    (fuera de este proceso). No se usa `Read-Host`: el script es apto para ejecucion
    no interactiva. La aprobacion llega como `-ShaAutorizado`, que debe coincidir con
    el SHA-256 recalculado en el momento de aplicar.

    No se copia el plan al entorno: se aplica la ruta absoluta verificada.
    No se usa `-auto-approve`. No se imprimen valores de atributos ni tfvars.

.PARAMETER Modo
    `plan` o `aplicar`.

.PARAMETER Base
    `fase-base.tfvars`.

.PARAMETER Release
    `release-<version>.tfvars` vigente.

.PARAMETER Custodia
    Directorio de custodia donde vive el plan.

.PARAMETER EnvDir
    Directorio del entorno Terraform inicializado.

.PARAMETER Nombre
    Etiqueta del plan (por defecto `h09`).

.PARAMETER Permitir
    Autorizaciones exactas `DIRECCION|acciones|atributos`. Repetible.

.PARAMETER PermitirWaf
    Categorias WAF autorizadas.

.PARAMETER ShaAutorizado
    Obligatorio en modo `aplicar`. SHA-256 del plan aprobado por el humano.

.PARAMETER Region
    Region esperada (por defecto us-east-2).

.PARAMETER MaxCreates
    Maximo de recursos a crear que la guardia acepta (entero >= 0; por defecto 0,
    igual que `--max-creates` de la guardia). Un valor invalido aborta antes de
    ejecutar nada. Debe coincidir con las creaciones autorizadas en `-Permitir`
    (p. ej. 2 para WAF logging); no ampliar sin Gate.

.PARAMETER IdBloqueo
    Opcional. `run_id` del bloqueo de promocion cuando el apply forma parte de una promocion ASISTIDA que ya lo
    adquirio (origen `asistido`). Solo se consulta en modo `aplicar`.

.PARAMETER RecuperacionAutorizada
    Decision del propietario: el apply NO consulta el bloqueo (recuperacion). Exige `-Motivo` (15+ caracteres)
    y deja evidencia local. Nunca libera ni modifica el bloqueo. No aplica al modo `plan` (nunca se bloquea).

.PARAMETER Motivo
    Motivo de la recuperacion autorizada.

.PARAMETER PerfilAws
    Perfil AWS para consultar el bloqueo (SSM). Por defecto, el del entorno.

.EXAMPLE
    pwsh -File herramientas/procedimiento_apply_h09.ps1 -Modo plan `
        -Base C:\custodia\fase-base.tfvars -Release C:\custodia\release-v0221c.tfvars `
        -Custodia C:\custodia -EnvDir infra/terraform/envs/h08i -Nombre h09-kms `
        -Permitir 'module.observabilidad[0].aws_kms_key.alertas[0]|update|policy'

.EXAMPLE
    pwsh -File herramientas/procedimiento_apply_h09.ps1 -Modo aplicar `
        -Base ... -Release ... -Custodia C:\custodia -EnvDir infra/terraform/envs/h08i `
        -Nombre h09-kms -Permitir '...' -ShaAutorizado <SHA256>
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][ValidateSet('plan', 'aplicar')][string]$Modo,
    [Parameter(Mandatory = $true)][string]$Base,
    [Parameter(Mandatory = $true)][string]$Release,
    [Parameter(Mandatory = $true)][string]$Custodia,
    [string]$EnvDir = 'infra/terraform/envs/h08i',
    [string]$Nombre = 'h09',
    [string[]]$Permitir = @(),
    [string[]]$PermitirWaf = @(),
    [string]$ShaAutorizado,
    [string]$Region = 'us-east-2',
    [ValidatePattern('^[0-9]{1,4}$')][string]$MaxCreates = '0',
    [string]$IdBloqueo = '',
    [switch]$RecuperacionAutorizada,
    [string]$Motivo = '',
    [string]$PerfilAws = ''
)

$ErrorActionPreference = 'Stop'
$raiz = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$guardia = Join-Path $raiz 'herramientas/verificar_plan_h09.py'
$plan = (Join-Path $Custodia "$Nombre.tfplan")
$log = Join-Path $Custodia "$Nombre-plan.log"
$envAbs = (Resolve-Path $EnvDir).Path

function Fallo($msg) { Write-Host "ABORTADO: $msg"; exit 1 }
. (Join-Path $PSScriptRoot 'guardia_bloqueo.ps1')

foreach ($p in @($guardia, $Base, $Release)) { if (-not (Test-Path $p)) { Fallo "no existe $p" } }
if (-not (Test-Path $Custodia)) { Fallo "no existe la custodia $Custodia" }

$argsGuardiaBase = @($guardia, '--env-dir', $envAbs)
# Con `pwsh -File` un parametro de tipo arreglo llega como una sola cadena: se admite `;` como separador
# entre autorizaciones (`ADDR|acciones|atributos;ADDR2|acciones`). `;` no aparece en la sintaxis de la guardia.
foreach ($p in $Permitir) { foreach ($q in ($p -split ';')) { if ($q.Trim()) { $argsGuardiaBase += @('--permitir', $q.Trim()) } } }
foreach ($w in $PermitirWaf) { foreach ($q in ($w -split ';')) { if ($q.Trim()) { $argsGuardiaBase += @('--permitir-waf-cambio', $q.Trim()) } } }
$argsGuardiaBase += @('--max-creates', $MaxCreates)

if ($Modo -eq 'plan') {
    # 1. Preflight (debe terminar en 0 sin plan todavia)
    Write-Host '[1] Preflight de contexto'
    & py -3 $guardia --contexto $Base $Release --env-dir $envAbs --region $Region
    if ($LASTEXITCODE -ne 0) { Fallo 'preflight de contexto rechazado' }

    # 2. Plan guardado
    Write-Host '[2] terraform plan'
    Push-Location $envAbs
    try {
        terraform plan -input=false -var-file $Base -var-file $Release -out $plan 2>&1 |
            Tee-Object -FilePath $log | Select-Object -Last 10
        if ($LASTEXITCODE -ne 0) { Fallo 'terraform plan fallo' }
    } finally { Pop-Location }
    # Resumen sanitizado (solo conteos) por si este plan es la comprobacion de reconciliacion IaC.
    $resumenPlan = Join-Path $Custodia "$Nombre-resumen-plan.json"
    if (Escribir-ResumenPlan -LogPath $log -Destino $resumenPlan) { Write-Host "RESUMEN_PLAN=$resumenPlan" }

    # 3. SHA-256
    Write-Host '[3] SHA-256'
    if (-not (Test-Path $plan)) { Fallo "no se genero $plan" }
    $sha = (Get-FileHash -Algorithm SHA256 -Path $plan).Hash
    Write-Host "PLAN=$plan BYTES=$((Get-Item $plan).Length) SHA256=$sha"

    # 4-5. Guardia productivo (JSON generado por terraform show en el env correcto)
    Write-Host '[4-5] terraform show -json + guardia'
    & py -3 @argsGuardiaBase --productivo --tfplan $plan --sha-autorizado $sha
    if ($LASTEXITCODE -ne 0) { Fallo 'el guardia rechazo el plan' }

    # 6. Resumen sanitizado
    Write-Host '[6] Resumen'
    Write-Host "  permitidos: $($Permitir -join ' ; ')"
    Write-Host "  waf: $($PermitirWaf -join ', ')"
    Write-Host ''
    Write-Host "GATE_SHA256=$sha"
    Write-Host 'Siguiente: autorizacion humana y luego -Modo aplicar -ShaAutorizado <mismo SHA>.'
    exit 0
}

# --- Modo aplicar -----------------------------------------------------------
if (-not $ShaAutorizado) { Fallo 'modo aplicar exige -ShaAutorizado' }
if (-not (Test-Path $plan)) { Fallo "no existe el plan $plan" }

Write-Host '[7] Re-verificando SHA y guardia antes de aplicar'
$shaActual = (Get-FileHash -Algorithm SHA256 -Path $plan).Hash
if ($shaActual -ne $ShaAutorizado.ToUpper()) {
    Fallo "SHA distinto del autorizado (actual=$($shaActual.Substring(0,16))... esperado=$($ShaAutorizado.Substring(0,16))...)"
}
& py -3 @argsGuardiaBase --productivo --tfplan $plan --sha-autorizado $shaActual
if ($LASTEXITCODE -ne 0) { Fallo 'el guardia dejo de aceptar el plan' }

# Bloqueo de promociones: SOLO en este modo mutante (el plan, las lecturas y la recuperacion no lo consultan).
Write-Host '[7b] Bloqueo de promociones'
$rcBloqueo = Invoke-GuardiaBloqueo -Raiz $raiz -Region $Region -PerfilAws $PerfilAws -IdBloqueo $IdBloqueo `
    -RecuperacionAutorizada:$RecuperacionAutorizada -Motivo $Motivo -EvidenciaDir (Join-Path $Custodia 'apply-evidencia')
if ($rcBloqueo -ne 0) { Fallo "bloqueo de promociones (rc=$rcBloqueo): el apply no se ejecuta" }

Write-Host '[8] terraform apply del archivo absoluto autorizado (sin -auto-approve)'
Push-Location $envAbs
try {
    terraform apply "$plan" 2>&1 | Tee-Object -FilePath "$log.apply" | Select-Object -Last 10
    $rc = $LASTEXITCODE
} finally { Pop-Location }
if ($rc -ne 0) { Fallo "terraform apply fallo (rc=$rc)" }

Write-Host '[9] Verificacion posterior'
Push-Location $envAbs
try {
    terraform plan -input=false -var-file $Base -var-file $Release -detailed-exitcode 2>&1 |
        Tee-Object -FilePath "$log.post" | Select-Object -Last 5
    $rcPlan = $LASTEXITCODE
} finally { Pop-Location }

switch ($rcPlan) {
    0 {
        Write-Host 'POST_APPLY=RESTAURADO (sin cambios pendientes)'
        $resumenPost = Join-Path $Custodia "$Nombre-resumen-post-apply.json"
        if (Escribir-ResumenPlan -LogPath "$log.post" -Destino $resumenPost) { Write-Host "RESUMEN_PLAN=$resumenPost" }
    }
    2 { Fallo 'POST_APPLY=CAMBIOS_PENDIENTES: la reconciliacion no esta limpia' }
    default { Fallo "POST_APPLY=ERROR (rc=$rcPlan)" }
}

Write-Host "APPLY_COMPLETO SHA256=$shaActual"
exit 0
