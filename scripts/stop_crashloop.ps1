Write-Output "Attempting to delete resources with kubectl..."
try {
    & kubectl delete -f crashloop.yaml --ignore-not-found
    if ($LASTEXITCODE -eq 0) {
        Write-Output "Deleted resources via kubectl (if present)."
    } else {
        Write-Output "kubectl delete returned code $LASTEXITCODE or failed."
    }
} catch {
    Write-Output "kubectl not available or failed: $_"
}

Write-Output "Removing Docker container 'crashloop' if present..."
try {
    & docker rm -f crashloop > $null 2>&1
    if ($LASTEXITCODE -eq 0) {
        Write-Output "Docker container 'crashloop' removed."
    } else {
        Write-Output "No Docker container 'crashloop' found or removal failed."
    }
} catch {
    Write-Output "Docker not available or failed: $_"
}

exit 0
