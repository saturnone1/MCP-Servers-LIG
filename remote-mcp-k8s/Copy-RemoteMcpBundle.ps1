param(
    [Parameter(Mandatory)][string]$BundlePath,
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9\[][A-Za-z0-9.\[\]:_-]*$')][string]$HostName,
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z_][A-Za-z0-9_.-]*$')][string]$UserName,
    [string]$RemoteRoot = '/home'
)
$ErrorActionPreference = 'Stop'
$bundle = (Resolve-Path -LiteralPath $BundlePath).Path
$checksums = Join-Path $bundle 'SHA256SUMS'
if (-not (Test-Path -LiteralPath $checksums -PathType Leaf)) { throw 'This is not a verified remote MCP bundle.' }
$prefix = [IO.Path]::GetFullPath($bundle).TrimEnd([IO.Path]::DirectorySeparatorChar) + [IO.Path]::DirectorySeparatorChar
$count = 0
foreach ($line in Get-Content -LiteralPath $checksums) {
    if ([string]::IsNullOrWhiteSpace($line)) { continue }
    if ($line -notmatch '^([0-9A-Fa-f]{64})  (.+)$') { throw 'Invalid SHA256SUMS entry.' }
    $expected = $Matches[1]
    $file = [IO.Path]::GetFullPath((Join-Path $bundle $Matches[2]))
    if (-not $file.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) { throw 'Checksum path escapes the bundle.' }
    if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $expected) { throw 'Bundle checksum mismatch.' }
    $count++
}
if ($count -eq 0) { throw 'SHA256SUMS contains no files.' }
function ConvertTo-ShellLiteral([string]$Value) {
    return "'" + $Value.Replace("'", "'\''") + "'"
}
$leaf = Split-Path $bundle -Leaf
$remote = "$($RemoteRoot.TrimEnd('/'))/$UserName/remote-mcp/$leaf"
$quotedRemote = ConvertTo-ShellLiteral $remote
ssh "$UserName@$HostName" "mkdir -p -- $quotedRemote"
if ($LASTEXITCODE) { throw 'Remote directory creation failed.' }
scp -r "$bundle/." "$UserName@$HostName`:$remote/"
if ($LASTEXITCODE) { throw 'Bundle upload failed.' }
ssh "$UserName@$HostName" "cd -- $quotedRemote && sha256sum -c -- SHA256SUMS"
if ($LASTEXITCODE) { throw 'Remote checksum verification failed.' }
Write-Host "Uploaded and verified files: $UserName@$HostName`:$remote"
