param([string]$Version = (Get-Date -Format 'yyyy-MM-dd'))
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$definition = Get-Content (Join-Path $PSScriptRoot 'images.json') -Raw | ConvertFrom-Json
$artifactRoot = Join-Path $root 'artifacts/remote-mcp-k8s'
$output = Join-Path $artifactRoot $Version
if (-not ([IO.Path]::GetFullPath($output)).StartsWith(([IO.Path]::GetFullPath($artifactRoot) + [IO.Path]::DirectorySeparatorChar))) { throw 'Invalid output path.' }
if (Test-Path -LiteralPath $output) { Remove-Item -LiteralPath $output -Recurse -Force }
$imageDir = Join-Path $output 'images'
New-Item -ItemType Directory -Force $imageDir | Out-Null

foreach ($item in $definition.images) {
    if ($item.buildContext) { docker build --pull -t $item.source (Join-Path $root $item.buildContext) }
    else { docker pull --platform linux/amd64 $item.source }
    if ($LASTEXITCODE) { throw "Image preparation failed: $($item.source)" }
    $bundleImage = "bundle.local/remote-mcp/$($item.target)"
    docker tag $item.source $bundleImage
    if ($LASTEXITCODE) { throw "Image tag failed: $($item.source)" }
    docker save -o (Join-Path $imageDir "$($item.name).tar") $bundleImage
    if ($LASTEXITCODE) { throw "Image export failed: $($item.source)" }
}

Copy-Item (Join-Path $PSScriptRoot 'helm') (Join-Path $output 'helm') -Recurse
foreach ($name in 'images.json','README.ko.md','shared-secret.example.yaml','Deploy-RemoteMcp.ps1','Push-RemoteMcpImages.ps1','Import-RemoteMcpImagesToK3s.sh','Enable-WslMcpLanPort.ps1','Copy-RemoteMcpBundle.ps1') {
    Copy-Item (Join-Path $PSScriptRoot $name) $output
}
$manifest = foreach ($item in $definition.images) {
    $inspect = docker image inspect $item.source | ConvertFrom-Json
    [ordered]@{ name=$item.name; source=$item.source; bundleImage="bundle.local/remote-mcp/$($item.target)"; target=$item.target; imageId=$inspect[0].Id; repoDigests=$inspect[0].RepoDigests }
}
$manifest | ConvertTo-Json -Depth 5 | Set-Content (Join-Path $output 'manifest.json') -Encoding utf8
Get-ChildItem $output -File -Recurse | Where-Object { $_.Name -ne 'SHA256SUMS' } | ForEach-Object {
    $relative = [IO.Path]::GetRelativePath($output, $_.FullName).Replace('\','/')
    "$(Get-FileHash $_.FullName -Algorithm SHA256 | Select-Object -ExpandProperty Hash)  $relative"
} | Set-Content (Join-Path $output 'SHA256SUMS') -Encoding ascii
Write-Host "Bundle created: $output"
