# OpsPilot S1 - trigger a controlled incident scenario and show the resulting evidence.
# Usage: ./scripts/run-scenario.ps1 -Scenario SC-01   (| SC-02 | SC-03 | SC-04 | SC-05 | SC-06)
# Human-triggered only: OpsPilot itself never mutates the cluster (spec section 15.3).

param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('SC-01', 'SC-02', 'SC-03', 'SC-04', 'SC-05', 'SC-06')]
    [string]$Scenario
)

$ErrorActionPreference = 'Stop'

$RepoRoot = Split-Path -Parent $PSScriptRoot
$Manifest = Switch ($Scenario) {
    'SC-01' { Join-Path $RepoRoot 'scenarios\sc-01-crashloopbackoff\deployment.yaml' }
    'SC-02' { Join-Path $RepoRoot 'scenarios\sc-02-imagepullbackoff\deployment.yaml' }
    'SC-03' { Join-Path $RepoRoot 'scenarios\sc-03-pending-pod\pod.yaml' }
    'SC-04' { Join-Path $RepoRoot 'scenarios\sc-04-oomkilled\deployment.yaml' }
    'SC-05' { Join-Path $RepoRoot 'scenarios\sc-05-missing-configmap\deployment.yaml' }
    'SC-06' { Join-Path $RepoRoot 'scenarios\sc-06-failed-liveness\deployment.yaml' }
}

# SC-03 is a bare Pod (nothing can schedule it, so it has no controller).
$WorkloadKind = Switch ($Scenario) {
    'SC-03' { 'pod' }
    default { 'deployment' }
}

Write-Output "[1/3] Applying ${Scenario} manifest ($WorkloadKind)..."
kubectl apply -f $Manifest
if ($LASTEXITCODE -ne 0) { throw "kubectl apply failed for $Manifest" }

Write-Output '[2/3] Waiting for the incident state to be observable...'
# --timeout is intentionally modest: these workloads never become "complete".
# Do not raise the timeout to mask a non-reproducing scenario (spec risk R-02);
# instead inspect the evidence below.
if ($WorkloadKind -eq 'deployment') {
    $workload = kubectl get deployment -n opspilot-lab -l opspilot.io/scenario=$Scenario -o jsonpath='{.items[0].metadata.name}'
    if (-not $workload) { throw "No Deployment found for scenario $Scenario." }

    kubectl rollout status deployment/$workload -n opspilot-lab --timeout=180s
    Write-Output '  (rollout status above failing is EXPECTED for incident scenarios - the incident IS the failure state.)'
} else {
    # A Pending Pod has no Deployment controller. Wait for the Pod object and
    # for the scheduler to record its condition; never fail on Pending itself.
    $deadline = (Get-Date).AddSeconds(60)
    do {
        $pod = kubectl get pods -n opspilot-lab -l opspilot.io/scenario=$Scenario -o jsonpath='{.items[0].metadata.name}' 2>$null
        if ($pod) { break }
        Start-Sleep -Seconds 2
    } while ((Get-Date) -lt $deadline)

    if (-not $pod) { throw "No Pod found for scenario $Scenario." }

    kubectl wait --for=condition=PodScheduled=False pod/$pod -n opspilot-lab --timeout=60s 2>$null
    Write-Output '  (waiting for PodScheduled=False is EXPECTED: the incident IS the unschedulable state.)'
}

Write-Output '[3/3] Current evidence summary for the scenario pod(s):'
kubectl get pods -n opspilot-lab -l opspilot.io/scenario=$Scenario -o wide

$pod = kubectl get pods -n opspilot-lab -l opspilot.io/scenario=$Scenario -o jsonpath='{.items[0].metadata.name}'
if (-not $pod) { throw "No pod found for scenario $Scenario - check kubectl apply output and demo image availability." }

Write-Output ''
Write-Output "--- Pod phase / container states (note: phase and container state are DIFFERENT levels, spec section 9.3) ---"
kubectl get pod $pod -n opspilot-lab -o 'jsonpath={.status.phase}{\"\n\"}'
kubectl get pod $pod -n opspilot-lab -o 'jsonpath={range .status.conditions[*]}condition={.type} status={.status} reason={.reason} message={.message}{\"\n\"}{end}'
kubectl get pod $pod -n opspilot-lab -o 'jsonpath={range .status.containerStatuses[*]}container={.name} state={.state} lastState={.lastState} restarts={.restartCount}{\"\n\"}{end}'

Write-Output ''
Write-Output "--- Recent events (bound to this Pod) ---"
kubectl get events -n opspilot-lab --field-selector involvedObject.name=$pod --sort-by=.lastTimestamp | Select-Object -First 15

Write-Output ''
Write-Output "--- Container logs (current) ---"
kubectl logs $pod -n opspilot-lab --tail=20 2>$null
if ($LASTEXITCODE -ne 0) { Write-Output '  (current logs unavailable - e.g. the container never started; recorded as unavailable, never fabricated, NFR-01)' }
Write-Output ''
Write-Output "--- Container logs (PREVIOUS instance, when Kubernetes retains them - FR-04) ---"
kubectl logs $pod -n opspilot-lab --previous --tail=20 2>$null
if ($LASTEXITCODE -ne 0) { Write-Output '  (previous logs unavailable - this is recorded as unavailable, never fabricated, NFR-01)' }

Write-Output ''
Write-Output "Incident ${Scenario} is reproducible once you observe the expected state. Freeze the proof into a snapshot:"
Write-Output "  ./scripts/collect-manual-evidence.ps1 -Scenario $Scenario"
Write-Output "Reset afterwards with: ./scripts/reset-scenario.ps1 -Scenario $Scenario"
