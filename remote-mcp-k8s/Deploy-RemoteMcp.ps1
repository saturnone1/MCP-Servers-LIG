param(
    [string]$Namespace = 'remote-mcp',
    [string]$Release = 'remote-mcp',
    [string]$SharedSecret = '.\remote-mcp-shared.secret.yaml',
    [string]$ValuesFile = '.\helm\values.yaml'
)
$ErrorActionPreference = 'Stop'

foreach ($path in $SharedSecret, $ValuesFile) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Required file not found: $path" }
}

kubectl get namespace $Namespace *> $null
if ($LASTEXITCODE -ne 0) {
    kubectl create namespace $Namespace
    if ($LASTEXITCODE -ne 0) { throw "Namespace creation failed: $Namespace" }
}

kubectl apply -n $Namespace -f $SharedSecret
if ($LASTEXITCODE -ne 0) { throw 'Shared Secret apply failed.' }

$nonce = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds().ToString()
$chartPath = Join-Path $PSScriptRoot 'helm'
helm upgrade --install $Release $chartPath -n $Namespace -f $ValuesFile --set-string "rolloutNonce=$nonce" --wait --timeout 10m
if ($LASTEXITCODE -ne 0) { throw 'Helm deployment failed.' }

kubectl rollout status deployment -n $Namespace -l app.kubernetes.io/part-of=remote-mcp --timeout=10m
if ($LASTEXITCODE -ne 0) { throw 'Deployment rollout did not complete.' }
Write-Host "Remote MCP deployed: namespace=$Namespace release=$Release"
