# Installs everything needed to reach the home application from a Windows PC:
# WireGuard, an always-on tunnel limited to the application server, the host
# name, and a desktop icon. Run through "Installer.bat" (asks for admin rights).
# Safe to run again (updates the installation).

$ErrorActionPreference = "Stop"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$TunnelName = "GestionImmo"
$DataDir = Join-Path $env:ProgramData "AccesGestionImmo"
$HostsMarker = "# acces-gestion-immobiliere"
$WireGuardExe = Join-Path $env:ProgramFiles "WireGuard\wireguard.exe"

New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
Start-Transcript -Path (Join-Path $DataDir "installation.log") -Force | Out-Null
Add-Type -AssemblyName System.Windows.Forms

function Show-Message([string]$Text, [string]$Kind = "Information") {
    [System.Windows.Forms.MessageBox]::Show($Text, "Gestion immobilière", "OK", $Kind) | Out-Null
}

function Fail([string]$Text) {
    Write-Host "ERREUR : $Text" -ForegroundColor Red
    Show-Message "L'installation n'a pas pu se terminer :`n`n$Text`n`nLe détail est dans $DataDir\installation.log" "Error"
    Stop-Transcript | Out-Null
    exit 1
}

function Read-Settings {
    $path = Join-Path $Here "reglages.ini"
    if (-not (Test-Path $path)) { Fail "Le fichier reglages.ini est introuvable à côté du programme d'installation." }
    $values = @{}
    foreach ($line in Get-Content -Path $path -Encoding UTF8) {
        $line = $line.Trim()
        if ($line -eq "" -or $line.StartsWith("#")) { continue }
        $key, $value = $line -split "=", 2
        if ($null -ne $value) { $values[$key.Trim().ToUpper()] = $value.Trim() }
    }
    foreach ($key in "ADRESSE", "IP_DU_SERVEUR") {
        if (-not $values[$key]) { Fail "reglages.ini : la valeur $key est vide." }
    }
    if (-not $values["NOM_RACCOURCI"]) { $values["NOM_RACCOURCI"] = "Gestion immobilière" }
    try { $uri = [Uri]$values["ADRESSE"] } catch { Fail "reglages.ini : ADRESSE n'est pas une adresse valide." }
    if ($uri.Scheme -notin "http", "https") { Fail "reglages.ini : ADRESSE doit commencer par http:// ou https://." }
    $ip = $null
    if (-not [System.Net.IPAddress]::TryParse($values["IP_DU_SERVEUR"], [ref]$ip) -or
        $ip.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork) {
        Fail "reglages.ini : IP_DU_SERVEUR doit être une adresse IPv4 (par exemple 192.168.1.121)."
    }
    return @{ Url = $uri; Ip = $ip.ToString(); ShortcutName = $values["NOM_RACCOURCI"] }
}

function Find-TunnelConfig {
    $files = @(Get-ChildItem -Path $Here -Filter "*.conf" -File)
    if ($files.Count -eq 0) { Fail "Aucun fichier de configuration WireGuard (.conf) n'a été mis dans le dossier." }
    if ($files.Count -gt 1) { Fail "Il y a plusieurs fichiers .conf dans le dossier : n'en laissez qu'un." }
    return $files[0].FullName
}

function Test-WireGuardSignature([string]$Path) {
    $signature = Get-AuthenticodeSignature -FilePath $Path
    return $signature.Status -eq "Valid" -and $signature.SignerCertificate.Subject -like "*WireGuard LLC*"
}

function Install-WireGuard {
    if (Test-Path $WireGuardExe) { Write-Host "WireGuard est déjà installé."; return }
    Write-Host "Installation de WireGuard..."
    $local = Get-ChildItem -Path $Here -File | Where-Object { $_.Name -like "wireguard*.msi" -or $_.Name -like "wireguard*.exe" } | Select-Object -First 1
    if (-not $local -and (Get-Command winget -ErrorAction SilentlyContinue)) {
        & winget install --id WireGuard.WireGuard --exact --silent --accept-package-agreements --accept-source-agreements | Out-Host
    }
    if (-not (Test-Path $WireGuardExe)) {
        if (-not $local) {
            $download = Join-Path $env:TEMP "wireguard-installer.exe"
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            Invoke-WebRequest -Uri "https://download.wireguard.com/windows-client/wireguard-installer.exe" -OutFile $download -UseBasicParsing
            $local = Get-Item $download
        }
        if (-not (Test-WireGuardSignature $local.FullName)) { Fail "Le programme d'installation de WireGuard n'est pas signé par WireGuard LLC : abandon par sécurité." }
        if ($local.Extension -eq ".msi") {
            Start-Process msiexec.exe -ArgumentList "/i `"$($local.FullName)`" /qn DO_NOT_LAUNCH=1" -Wait
        } else {
            Start-Process $local.FullName -Wait
        }
    }
    for ($i = 0; $i -lt 30 -and -not (Test-Path $WireGuardExe); $i++) { Start-Sleep -Seconds 2 }
    if (-not (Test-Path $WireGuardExe)) { Fail "WireGuard n'a pas pu être installé (pas d'accès à Internet ?)." }
}

function Write-TunnelConfig([string]$Source, [string]$ServerIp) {
    # Only the application server goes through the tunnel: the PC keeps its
    # own internet access and local network (no clash with a 192.168.1.x box).
    # No DNS change: the name is set in the hosts file instead.
    $lines = Get-Content -Path $Source -Encoding UTF8
    if (-not ($lines -match "^\s*\[Peer\]") -or -not ($lines -match "^\s*PrivateKey\s*=")) {
        Fail "Le fichier .conf ne ressemble pas à une configuration WireGuard (il faut [Interface], PrivateKey et [Peer])."
    }
    $out = foreach ($line in $lines) {
        if ($line -match "^\s*DNS\s*=") { continue }
        if ($line -match "^\s*AllowedIPs\s*=") { "AllowedIPs = $ServerIp/32"; continue }
        $line
    }
    if (-not ($out -match "^\s*PersistentKeepalive\s*=")) {
        $out = foreach ($line in $out) { $line; if ($line -match "^\s*\[Peer\]") { "PersistentKeepalive = 25" } }
    }
    $target = Join-Path $DataDir "$TunnelName.conf"
    [IO.File]::WriteAllLines($target, [string[]]$out, (New-Object Text.UTF8Encoding($false)))
    # The private key is readable by administrators and the system only.
    & icacls.exe $target /inheritance:r /grant:r "*S-1-5-18:F" "*S-1-5-32-544:F" | Out-Null
    return $target
}

function Install-Tunnel([string]$ConfigPath) {
    if (Get-Service -Name "WireGuardTunnel`$$TunnelName" -ErrorAction SilentlyContinue) {
        & $WireGuardExe /uninstalltunnelservice $TunnelName
        Start-Sleep -Seconds 3
    }
    & $WireGuardExe /installtunnelservice $ConfigPath
    Start-Sleep -Seconds 3
    $service = Get-Service -Name "WireGuardTunnel`$$TunnelName" -ErrorAction SilentlyContinue
    if (-not $service) { Fail "Le tunnel WireGuard n'a pas pu être créé." }
    Set-Service -Name $service.Name -StartupType Automatic
}

function Set-HostsEntry([string]$HostName, [string]$ServerIp) {
    $hosts = Join-Path $env:SystemRoot "System32\drivers\etc\hosts"
    $kept = @(Get-Content -Path $hosts -ErrorAction SilentlyContinue | Where-Object { $_ -notlike "*$HostsMarker" })
    $kept += "$ServerIp`t$HostName`t$HostsMarker"
    [IO.File]::WriteAllLines($hosts, [string[]]$kept, [Text.Encoding]::ASCII)
    & ipconfig.exe /flushdns | Out-Null
}

function New-Shortcuts([string]$Name, [Uri]$Url) {
    $icon = Join-Path $DataDir "gestion-immobiliere.ico"
    Copy-Item -Path (Join-Path $Here "gestion-immobiliere.ico") -Destination $icon -Force
    $content = "[InternetShortcut]`r`nURL=$($Url.AbsoluteUri)`r`nIconFile=$icon`r`nIconIndex=0`r`n"
    $places = @(
        [Environment]::GetFolderPath("CommonDesktopDirectory"),
        (Join-Path ([Environment]::GetFolderPath("CommonStartMenu")) "Programs")
    )
    foreach ($place in $places) {
        [IO.File]::WriteAllText((Join-Path $place "$Name.url"), $content, [Text.Encoding]::Default)
    }
}

function Install-RootCertificate {
    # Optional: the certificate of the home "certificate authority" (see
    # deploy/README-pi.md, HTTPS section), so that the browser trusts the
    # https:// address and can install the application.
    $files = @(Get-ChildItem -Path $Here -Filter "*.crt" -File)
    if ($files.Count -eq 0) { return }
    if ($files.Count -gt 1) { Fail "Il y a plusieurs fichiers .crt dans le dossier : n'en laissez qu'un (le certificat de l'autorité)." }
    try {
        $certificate = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2($files[0].FullName)
    } catch { Fail "Le fichier $($files[0].Name) n'est pas un certificat valide." }
    $constraints = $certificate.Extensions | Where-Object { $_ -is [System.Security.Cryptography.X509Certificates.X509BasicConstraintsExtension] }
    if (-not $constraints -or -not $constraints.CertificateAuthority) {
        Fail "Le fichier $($files[0].Name) n'est pas un certificat d'autorité : utilisez ca.crt, pas le certificat du serveur."
    }
    Import-Certificate -FilePath $files[0].FullName -CertStoreLocation Cert:\LocalMachine\Root | Out-Null
    Set-Content -Path (Join-Path $DataDir "autorite.txt") -Value $certificate.Thumbprint -Encoding ASCII
    Write-Host "Certificat de la maison installé ($($certificate.Subject))."
}

function Test-Application([Uri]$Url) {
    $health = New-Object Uri($Url, "/health")
    for ($i = 0; $i -lt 10; $i++) {
        try {
            Invoke-WebRequest -Uri $health -UseBasicParsing -TimeoutSec 5 | Out-Null
            return $true
        } catch { Start-Sleep -Seconds 3 }
    }
    return $false
}

$settings = Read-Settings
$sourceConfig = Find-TunnelConfig
Install-WireGuard
$tunnelConfig = Write-TunnelConfig $sourceConfig $settings.Ip
Install-Tunnel $tunnelConfig
if ($settings.Url.HostNameType -eq "Dns") { Set-HostsEntry $settings.Url.Host $settings.Ip }
Install-RootCertificate
New-Shortcuts $settings.ShortcutName $settings.Url
Write-Host "Vérification de l'accès à l'application..."
if (Test-Application $settings.Url) {
    Show-Message "C'est prêt !`n`nPour ouvrir l'application, double-cliquez sur l'icône « $($settings.ShortcutName) » du bureau. La connexion se fait toute seule, même après un redémarrage."
    Start-Process $settings.Url.AbsoluteUri
} else {
    Show-Message ("L'installation est faite, mais l'application ne répond pas pour l'instant.`n`n" +
        "Vérifiez que l'ordinateur est connecté à Internet, puis double-cliquez sur l'icône « $($settings.ShortcutName) » du bureau. " +
        "Si cela ne marche toujours pas, prévenez Antoine (le serveur de la maison est peut-être éteint).") "Warning"
}
Stop-Transcript | Out-Null
