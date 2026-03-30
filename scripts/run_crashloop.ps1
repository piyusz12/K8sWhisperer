Param(
    [switch]$ForceDocker
)

Write-Output "Trying to apply manifest with kubectl..."
if (-not $ForceDocker) {
    try {
        & kubectl apply -f crashloop.yaml
        if ($LASTEXITCODE -eq 0) {
            Write-Output "Applied crashloop.yaml with kubectl."
            exit 0
        } else {
            Write-Output "kubectl apply failed (exit code $LASTEXITCODE)."
        }
    } catch {
        Write-Output "kubectl not found or failed: $_"
    }
}

Write-Output "Falling back to Docker (requires docker installed)."
try {
    & docker version > $null 2>&1
    if ($LASTEXITCODE -ne 0) { throw "docker unavailable" }
} catch {
    Write-Error "Docker is not installed or not running. Install Docker or run a Kubernetes cluster (minikube/kind) to apply the manifest."
    exit 1
}

# Remove any existing container with same name
& docker rm -f crashloop > $null 2>&1

# Start container
& docker run -d --name crashloop busybox sh -c "echo hello; sleep 3600"
if ($LASTEXITCODE -eq 0) {
    Write-Output "Started Docker container 'crashloop'."
    Write-Output "To stop: .\scripts\stop_crashloop.ps1"
    exit 0
} else {
    Write-Error "Failed to start Docker container (exit code $LASTEXITCODE)."
    exit 1
}
