param([Parameter(Mandatory)][string]$Registry)
$ErrorActionPreference = 'Stop'
$definition = Get-Content (Join-Path $PSScriptRoot 'images.json') -Raw | ConvertFrom-Json
foreach ($item in $definition.images) {
    docker load -i (Join-Path $PSScriptRoot "images/$($item.name).tar")
    if ($LASTEXITCODE) { throw "Load failed: $($item.name)" }
    $source = "bundle.local/remote-mcp/$($item.target)"
    $target = "$($Registry.TrimEnd('/'))/$($item.target)"
    docker tag $source $target
    docker push $target
    if ($LASTEXITCODE) { throw "Push failed: $target" }
}
