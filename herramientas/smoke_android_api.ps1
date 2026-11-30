<#
.SYNOPSIS
  Smoke test NO destructivo de la API Nexum para integración Android.

.DESCRIPTION
  Comprueba health live/ready, login, refresh con rotación y una lectura
  autenticada. No escribe datos de negocio. Opcionalmente crea una cuenta
  sintética (@example.invalid) y/o revoca la sesión al final.

  NO usar la cuenta personal del administrador. El script exige
  -AcknowledgeSyntheticAccount para ejecutar login/refresh.

.PARAMETER BaseUrl
  URL base de la API. Por defecto la de producción.

.PARAMETER HealthOnly
  Solo ejecuta GET /health/live y /health/ready. No pide credenciales.

.PARAMETER IncludeReplay
  Tras rotar, reenvía el refresh anterior para comprobar 409 y la revocación
  de la familia (401 con el refresh nuevo). Revoca la sesión de prueba.

.PARAMETER Cleanup
  Ejecuta logout (204) al terminar. Revoca la sesión de prueba.

.PARAMETER RegisterSynthetic
  Crea una cuenta sintética antes del login. Requiere -AcknowledgeSyntheticAccount.

.EXAMPLE
  pwsh -File herramientas/smoke_android_api.ps1 -HealthOnly

.EXAMPLE
  $env:NEXUM_SMOKE_EMAIL = "smoke@example.invalid"
  pwsh -File herramientas/smoke_android_api.ps1 -AcknowledgeSyntheticAccount -Cleanup
#>
[CmdletBinding()]
param(
    [string]$BaseUrl = "https://d2lpmqy5w6x9es.cloudfront.net/api/v1",
    [switch]$HealthOnly,
    [switch]$IncludeReplay,
    [switch]$Cleanup,
    [switch]$RegisterSynthetic,
    [switch]$AcknowledgeSyntheticAccount,
    [int]$TimeoutSec = 30
)

$ErrorActionPreference = "Stop"
$script:Fallos = New-Object System.Collections.Generic.List[string]

function Escribir-Resultado {
    param([string]$Nombre, [bool]$Ok, [string]$Detalle)
    $estado = if ($Ok) { "PASS" } else { "FAIL" }
    Write-Host ("[{0}] {1}: {2}" -f $estado, $Nombre, $Detalle)
    if (-not $Ok) { $script:Fallos.Add($Nombre) }
}

function Invoke-Api {
    param(
        [string]$Metodo,
        [string]$Ruta,
        [hashtable]$Cabeceras = @{},
        [string]$Cuerpo = $null
    )
    $uri = ($BaseUrl.TrimEnd("/") + "/" + $Ruta.TrimStart("/"))
    $parametros = @{
        Method = $Metodo
        Uri = $uri
        Headers = $Cabeceras
        TimeoutSec = $TimeoutSec
        SkipHttpErrorCheck = $true
    }
    if ($null -ne $Cuerpo) {
        $parametros["Body"] = $Cuerpo
        $parametros["ContentType"] = "application/json; charset=utf-8"
    }
    try {
        return Invoke-WebRequest @parametros
    } catch {
        Write-Host ("[ERROR] {0} {1}: {2}" -f $Metodo, $uri, $_.Exception.Message)
        return $null
    }
}

function Obtener-Status {
    param($Respuesta)
    if ($null -eq $Respuesta) { return 0 }
    return [int]$Respuesta.StatusCode
}

function Obtener-Json {
    param($Respuesta)
    if ($null -eq $Respuesta -or [string]::IsNullOrWhiteSpace($Respuesta.Content)) { return $null }
    try { return $Respuesta.Content | ConvertFrom-Json } catch { return $null }
}

function Leer-Secreto {
    param([string]$Variable, [string]$Prompt)
    $valor = [Environment]::GetEnvironmentVariable($Variable)
    if (-not [string]::IsNullOrEmpty($valor)) { return $valor }
    $seguro = Read-Host -Prompt $Prompt -AsSecureString
    return [System.Net.NetworkCredential]::new("", $seguro).Password
}

Write-Host "Smoke Android Nexum - $BaseUrl"
Write-Host "No se imprimen correos, contraseñas, tokens ni cuerpos con PII."

# 1) Health live/ready
$live = Invoke-Api -Metodo GET -Ruta "/health/live"
Escribir-Resultado "health/live" ((Obtener-Status $live) -eq 200) ("HTTP " + (Obtener-Status $live))

$ready = Invoke-Api -Metodo GET -Ruta "/health/ready"
$readyOk = (Obtener-Status $ready) -eq 200
$readyDetalle = "HTTP " + (Obtener-Status $ready)
$readyJson = Obtener-Json $ready
if ($null -ne $readyJson) {
    $componentes = @()
    if ($null -ne $readyJson.dependencies) {
        foreach ($prop in $readyJson.dependencies.PSObject.Properties) {
            $componentes += ("{0}={1}" -f $prop.Name, $prop.Value)
        }
    }
    if ($componentes.Count -gt 0) { $readyDetalle += " (" + ($componentes -join ", ") + ")" }
}
Escribir-Resultado "health/ready" $readyOk $readyDetalle

if ($HealthOnly) {
    if ($script:Fallos.Count -gt 0) { exit 1 }
    exit 0
}

if (-not $AcknowledgeSyntheticAccount) {
    Write-Host "[FAIL] Falta -AcknowledgeSyntheticAccount: usa una cuenta sintética, nunca la personal del administrador."
    exit 2
}

# 2) Credenciales: entorno o Read-Host. Nunca se imprimen.
$email = $env:NEXUM_SMOKE_EMAIL
if (-not $email) { $email = Read-Host -Prompt "Correo de la cuenta SINTÉTICA (no la del administrador)" }
if ($email -match "@(gmail|hotmail|outlook|yahoo)\.") {
    Write-Host "[FAIL] El correo parece personal. Usa una cuenta sintética @example.invalid."
    exit 2
}

if ($RegisterSynthetic) {
    $sufijo = [Guid]::NewGuid().ToString("N").Substring(0, 12)
    $email = "smoke+$sufijo@example.invalid"
    $password = "Smoke" + [Guid]::NewGuid().ToString("N").Substring(0, 16) + "#2026"
    $alta = @{
        name = "Smoke Android"
        email = $email
        password = $password
        income = @{ amount = "1000.00"; frequency = "monthly" }
        recurringExpenses = @()
        privacy = @{ noticeVersion = "2026-11"; accepted = $true }
        client = @{ platform = "android"; appVersion = "smoke" }
    } | ConvertTo-Json -Depth 8 -Compress
    $cabecerasAlta = @{ "Idempotency-Key" = [Guid]::NewGuid().ToString("N"); "Accept" = "application/json" }
    $registro = Invoke-Api -Metodo POST -Ruta "/auth/register" -Cabeceras $cabecerasAlta -Cuerpo $alta
    Escribir-Resultado "auth/register (sintética)" ((Obtener-Status $registro) -eq 201) ("HTTP " + (Obtener-Status $registro))
} else {
    $password = Leer-Secreto -Variable "NEXUM_SMOKE_PASSWORD" -Prompt "Contraseña de la cuenta SINTÉTICA"
}

# 3) Login
$loginBody = @{ email = $email; password = $password; platform = "android" } | ConvertTo-Json -Compress
$login = Invoke-Api -Metodo POST -Ruta "/auth/login" -Cuerpo $loginBody
$loginStatus = Obtener-Status $login
$loginJson = Obtener-Json $login
$access = if ($loginJson) { $loginJson.accessToken } else { $null }
$refresh = if ($loginJson) { $loginJson.refreshToken } else { $null }
$sessionId = if ($loginJson) { $loginJson.sessionId } else { $null }
$loginOk = ($loginStatus -eq 200) -and $access -and $refresh
Escribir-Resultado "auth/login" $loginOk ("HTTP $loginStatus; token=" + [bool]$access + "; refresh=" + [bool]$refresh)
if (-not $loginOk) {
    Write-Host "No se puede continuar sin tokens."
    exit 1
}

# 4) Lectura autenticada
$cabeceras = @{ Authorization = "Bearer $access"; Accept = "application/json" }
$me = Invoke-Api -Metodo GET -Ruta "/users/me" -Cabeceras $cabeceras
$meStatus = Obtener-Status $me
$meJson = Obtener-Json $me
$meOk = ($meStatus -eq 200) -and $meJson -and $meJson.id
Escribir-Resultado "GET /users/me" $meOk ("HTTP $meStatus; id=" + [bool]($meJson -and $meJson.id) + "; version=" + $(if ($meJson) { $meJson.version } else { "n/a" }))

# 5) Refresh con rotación
$refreshBody = @{ refreshToken = $refresh; platform = "android" } | ConvertTo-Json -Compress
$refreshResp = Invoke-Api -Metodo POST -Ruta "/auth/refresh" -Cuerpo $refreshBody
$refreshStatus = Obtener-Status $refreshResp
$refreshJson = Obtener-Json $refreshResp
$nuevoAccess = if ($refreshJson) { $refreshJson.accessToken } else { $null }
$nuevoRefresh = if ($refreshJson) { $refreshJson.refreshToken } else { $null }
$nuevaSesion = if ($refreshJson) { $refreshJson.sessionId } else { $null }
$roto = $refreshStatus -eq 200 -and $nuevoAccess -and $nuevoRefresh -and ($nuevoAccess -ne $access) -and ($nuevoRefresh -ne $refresh)
$mismaSesion = $nuevaSesion -and $sessionId -and ($nuevaSesion -eq $sessionId)
Escribir-Resultado "auth/refresh (rotación)" $roto ("HTTP $refreshStatus; access_nuevo=" + [bool]($nuevoAccess -ne $access) + "; refresh_nuevo=" + [bool]($nuevoRefresh -ne $refresh))
Escribir-Resultado "auth/refresh (misma sesión)" ([bool]$mismaSesion) ("session.id igual=" + [bool]$mismaSesion)

# 6) Replay opcional (revoca la familia)
if ($IncludeReplay) {
    $replay = Invoke-Api -Metodo POST -Ruta "/auth/refresh" -Cuerpo $refreshBody
    Escribir-Resultado "refresh replay (esperado 409)" ((Obtener-Status $replay) -eq 409) ("HTTP " + (Obtener-Status $replay))
    $refreshNuevoBody = @{ refreshToken = $nuevoRefresh; platform = "android" } | ConvertTo-Json -Compress
    $trasReplay = Invoke-Api -Metodo POST -Ruta "/auth/refresh" -Cuerpo $refreshNuevoBody
    Escribir-Resultado "refresh tras replay (esperado 401)" ((Obtener-Status $trasReplay) -eq 401) ("HTTP " + (Obtener-Status $trasReplay))
}

# 7) Logout opcional (limpieza)
if ($Cleanup) {
    $tokenParaCerrar = if ($nuevoAccess) { $nuevoAccess } else { $access }
    $cabecerasCierre = @{ Authorization = "Bearer $tokenParaCerrar" }
    $logout = Invoke-Api -Metodo POST -Ruta "/auth/logout" -Cabeceras $cabecerasCierre
    Escribir-Resultado "auth/logout (limpieza)" ((Obtener-Status $logout) -eq 204) ("HTTP " + (Obtener-Status $logout))
}

if ($script:Fallos.Count -gt 0) {
    Write-Host ("RESULTADO: FAIL (" + $script:Fallos.Count + ") " + ($script:Fallos -join ", "))
    exit 1
}
Write-Host "RESULTADO: PASS"
exit 0
