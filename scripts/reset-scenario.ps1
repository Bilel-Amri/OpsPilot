# OpsPilot S1 — remove a scenario workload and its pods (lab reset only).
# Usage: ./scripts/reset-scenario.ps1 -Scenario SC-01  (| SC-02 | SC-03 | SC-04 | SC-05 | SC-06 | ALL)
# This is a human lab action, not an OpsPilot capability (spec §15.3).

param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('SC-01', 'SC-02', 'SC-03', 'SC-04', 'SC-05', 'SC-06', 'ALL')]
    [string]$Scenario
)

$ErrorActionPreference = 'Continue'

$RepoRoot = Split-Path -Parent $PSScriptRoot
$labPath  = Join-Path $RepoRoot 'out\evidence'

# Deployments are label-scoped. SC-03 is a bare Pod, so it is deleted by the
# same label independently of the Deployment sweep.
if ($Scenario -eq 'ALL') {
    kubectl delete deployment --all -n opspilot-lab --ignore-not-found
    kubectl delete pod --all -n opspilot-lab --ignore-not-found
} else {
    kubectl delete deployment -n opspilot-lab -l opspilot.io/scenario=$Scenario --ignore-not-found
    kubectl delete pod -n opspilot-lab -l opspilot.io/scenario=$Scenario --ignore-not-found
}
if ($LASTEXITCODE -ne 0) { Write-Warning 'kubectl delete returned an error — inspect kubectl get pods -n opspilot-lab for leftovers.' }

# Wait for the label-scoped pods to disappear. For ALL, sweep every scenario
# label explicitly; never touch unrelated namespaces.
$labels = if ($Scenario -eq 'ALL') {
    @('SC-01', 'SC-02', 'SC-03', 'SC-04', 'SC-05', 'SC-06')
} else {
    @($Scenario)
}

foreach ($label in $labels) {
    kubectl wait --for=delete pod -n opspilot-lab -l opspilot.io/scenario=$label --timeout=60s 2>$null | Out-Null
}
Write-Output 'Remaining lab pods:'
kubectl get pods -n opspilot-lab -o wide

Write-Output ''
Write-Output 'Snapshot artifacts under out/evidence are preserved (git-ignored). Delete manually if you want a clean slate:'
Write-Output ("  Remove-Item -Recurse -Force '{0}'" -f $labPath)
