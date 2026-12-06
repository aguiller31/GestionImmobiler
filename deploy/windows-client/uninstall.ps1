# Removes what install.ps1 set up (tunnel, host name, icons, home certificate). WireGuard itself
# stays installed; remove it from the Windows settings if it is not needed.

$ErrorActionPreference = "Continue"
$TunnelName = "GestionImmo"
$DataDir = Join-Path $env:ProgramData "AccesGestionImmo"
$HostsMarker = "# acces-gestion-immobiliere"
$WireGuardExe = Join-Path $env:ProgramFiles "WireGuard\wireguard.exe"
Add-Type -AssemblyName System.Windows.Forms

if ((Test-Path $WireGuardExe) -and (Get-Service -Name "WireGuardTunnel`$$TunnelName" -ErrorAction SilentlyContinue)) {
    & $WireGuardExe /uninstalltunnelservice $TunnelName
}

$hosts = Join-Path $env:SystemRoot "System32\drivers\etc\hosts"
$kept = @(Get-Content -Path $hosts -ErrorAction SilentlyContinue | Where-Object { $_ -notlike "*$HostsMarker" })
[IO.File]::WriteAllLines($hosts, [string[]]$kept, [Text.Encoding]::ASCII)
& ipconfig.exe /flushdns | Out-Null

foreach ($place in [Environment]::GetFolderPath("CommonDesktopDirectory"),
                   (Join-Path ([Environment]::GetFolderPath("CommonStartMenu")) "Programs")) {
    Get-ChildItem -Path $place -Filter "*.url" -ErrorAction SilentlyContinue |
        Where-Object { (Get-Content $_.FullName -Raw) -like "*AccesGestionImmo*" } |
        Remove-Item -Force
}
$authority = Join-Path $DataDir "autorite.txt"
if (Test-Path $authority) {
    $thumbprint = (Get-Content -Path $authority -Raw).Trim()
    if ($thumbprint -match '^[0-9A-Fa-f]{40}$') {
        Remove-Item -Path "Cert:\LocalMachine\Root\$thumbprint" -ErrorAction SilentlyContinue
    }
}
Remove-Item -Path $DataDir -Recurse -Force -ErrorAction SilentlyContinue

[System.Windows.Forms.MessageBox]::Show("L'accès à la gestion immobilière a été retiré de cet ordinateur.", "Gestion immobilière") | Out-Null
