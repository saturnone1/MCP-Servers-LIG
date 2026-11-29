param(
    [Parameter(Mandatory)][string]$Distribution,
    [int]$Port = 30080
)
$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Run this script from an elevated PowerShell.' }
$addresses = (wsl.exe -d $Distribution -- hostname -I).Trim() -split '\s+'
if ($LASTEXITCODE -or $addresses.Count -eq 0) { throw "Cannot resolve WSL address for $Distribution." }
$wslAddress = $addresses | Where-Object { $_ -match '^\d+\.\d+\.\d+\.\d+$' } | Select-Object -First 1
if (-not $wslAddress) { throw 'No IPv4 WSL address was found.' }
netsh interface portproxy delete v4tov4 listenaddress=0.0.0.0 listenport=$Port 2>$null | Out-Null
netsh interface portproxy add v4tov4 listenaddress=0.0.0.0 listenport=$Port connectaddress=$wslAddress connectport=$Port | Out-Null
if ($LASTEXITCODE) { throw 'Failed to configure Windows portproxy.' }
$ruleName = "LIG Remote MCP TCP $Port"
Remove-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue
New-NetFirewallRule -DisplayName $ruleName -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Port -Profile Private | Out-Null
Write-Host "LAN TCP $Port -> WSL $wslAddress`:$Port"
