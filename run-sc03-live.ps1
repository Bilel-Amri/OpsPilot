# OpsPilot SC-03 live validation
# Save this file in the OpsPilot repository root and run it from PowerShell.
# This script is intentionally non-destructive: it does not delete or reset resources.

$ErrorActionPreference = 'Stop'

function Write-Step([string]$Message) {
    Write-Host "`n=== $Message ===" -ForegroundColor Cyan
}

function Stop-WithMessage([string]$Message) {
    Write-Host "`nSTOP: $Message" -ForegroundColor Red
    exit 1
}

function Test-TcpPort([string]$ComputerName, [int]$Port, [int]$TimeoutMs = 1000) {
    $client = [System.Net.Sockets.TcpClient]::new()
    try {
        $async = $client.BeginConnect($ComputerName, $Port, $null, $null)
        $connected = $async.AsyncWaitHandle.WaitOne($TimeoutMs, $false)
        if (-not $connected) { return $false }
        $client.EndConnect($async)
        return $client.Connected
    }
    catch {
        return $false
    }
    finally {
        $client.Dispose()
    }
}

function Get-PodObject([string]$Name, [string]$Namespace) {
    # List Pods successfully, then look for the target in the returned JSON.
    # This avoids treating the normal single-Pod NotFound response as a
    # terminating native-command error under $ErrorActionPreference = 'Stop'.
    $previousErrorActionPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $raw = & kubectl get pods -n $Namespace -o json 2>&1
        $kubectlExitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previousErrorActionPreference
    }

    if ($kubectlExitCode -ne 0) {
        $details = ($raw | ForEach-Object { [string]$_ }) -join "`n"
        throw "Could not list Pods in namespace '$Namespace' (kubectl exit $kubectlExitCode): $details"
    }

    try {
        $podList = (($raw | ForEach-Object { [string]$_ }) -join "`n") | ConvertFrom-Json
        $match = @($podList.items | Where-Object { $_.metadata.name -eq $Name }) | Select-Object -First 1
        return $match
    }
    catch {
        throw "Could not parse the Pod list returned by Kubernetes: $($_.Exception.Message)"
    }
}

# The script must be located in the repository root.
$RepoRoot = $PSScriptRoot
if (-not (Test-Path (Join-Path $RepoRoot 'eqg\collect_cli.py'))) {
    Stop-WithMessage "This script must be saved in the OpsPilot repository root (next to the eqg folder). Current script folder: $RepoRoot"
}
Set-Location $RepoRoot

$Namespace = 'opspilot-lab'
$ScenarioId = 'SC-03'
$PodName = 'demo-sc03-pending'
$ScenarioFile = 'scenarios\sc-03-pending-pod\scenario.yaml'
$RunScript = 'scripts\run-scenario.ps1'
$PythonExe = Join-Path $RepoRoot '.venv\Scripts\python.exe'
$OutputDir = Join-Path $RepoRoot 'artifacts\live-sc-03'
$McpUrl = 'http://127.0.0.1:8001/mcp'
$McpPort = 8001

Write-Host 'OpsPilot SC-03: Pending Pod / FailedScheduling' -ForegroundColor Green
Write-Host "Repository: $RepoRoot"
Write-Host 'This script will create the SC-03 Pod only if it does not already exist.'
Write-Host 'It will NOT delete or reset any Kubernetes resources.'

# Prefer the WinGet kubectl installed for Kubernetes 1.37, without changing
# the permanent Windows PATH or removing Docker Desktop kubectl.
$WingetKubectlDir = Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages\Kubernetes.kubectl_Microsoft.Winget.Source_8wekyb3d8bbwe'
if (Test-Path (Join-Path $WingetKubectlDir 'kubectl.exe')) {
    $env:PATH = "$WingetKubectlDir;$env:PATH"
}

if (-not (Get-Command kubectl -ErrorAction SilentlyContinue)) {
    Stop-WithMessage 'kubectl was not found in PATH.'
}
if (-not (Test-Path $PythonExe)) {
    Stop-WithMessage "Project virtual-environment Python was not found: $PythonExe"
}
if (-not (Test-Path $ScenarioFile)) {
    Stop-WithMessage "SC-03 scenario contract was not found: $ScenarioFile"
}
if (-not (Test-Path $RunScript)) {
    Stop-WithMessage "Scenario runner was not found: $RunScript"
}

Write-Step '1. Verify Kubernetes client and API server'
$versionRaw = & kubectl version -o json 2>&1
if ($LASTEXITCODE -ne 0) {
    Write-Host ($versionRaw -join "`n")
    Stop-WithMessage 'Kubernetes API server is not reachable. Start Docker Desktop / the existing Kind cluster, then rerun this script.'
}
try { $version = ($versionRaw -join "`n" | ConvertFrom-Json) }
catch { Stop-WithMessage 'Could not parse `kubectl version -o json` output.' }
$clientVersion = $version.clientVersion.gitVersion
$serverVersion = $version.serverVersion.gitVersion
Write-Host "kubectl client: $clientVersion"
Write-Host "Kubernetes server: $serverVersion"
if (-not $serverVersion) { Stop-WithMessage 'The Kubernetes server version was not returned.' }

Write-Step '2. Verify namespace and scheduling capacity'
$ns = & kubectl get namespace $Namespace -o json 2>$null
if ($LASTEXITCODE -ne 0) { Stop-WithMessage "Namespace '$Namespace' does not exist." }

$nodesRaw = & kubectl get nodes -o json
if ($LASTEXITCODE -ne 0) { Stop-WithMessage 'Could not retrieve Kubernetes nodes.' }
$nodes = ($nodesRaw -join "`n" | ConvertFrom-Json).items
if (-not $nodes -or $nodes.Count -lt 1) { Stop-WithMessage 'No Kubernetes nodes were found.' }
foreach ($node in $nodes) {
    $cpuText = [string]$node.status.allocatable.cpu
    if ($cpuText -match '^([0-9]+)m$') { $allocatableCpu = [double]$Matches[1] / 1000.0 }
    elseif ($cpuText -match '^([0-9]+(?:\.[0-9]+)?)$') { $allocatableCpu = [double]$Matches[1] }
    else { Stop-WithMessage "Cannot interpret allocatable CPU '$cpuText' on node '$($node.metadata.name)'." }
    Write-Host "Node $($node.metadata.name): allocatable CPU = $cpuText"
    if ($allocatableCpu -ge 64) {
        Stop-WithMessage "Node '$($node.metadata.name)' has $cpuText allocatable CPU. The SC-03 request of 64 CPU may be schedulable, so this reproduction is not deterministic in this cluster. No resources were created."
    }
}

$quotaOutput = & kubectl get resourcequota,limitrange -n $Namespace -o name 2>&1
if ($LASTEXITCODE -ne 0) {
    Write-Host 'Warning: could not inspect ResourceQuota / LimitRange. Continuing with caution.' -ForegroundColor Yellow
}
elseif ($quotaOutput) {
    Write-Host 'Namespace ResourceQuota / LimitRange objects:'
    $quotaOutput | ForEach-Object { Write-Host "  $_" }
    Write-Host 'Review these policies if the Pod does not show the expected Unschedulable condition.' -ForegroundColor Yellow
}
else {
    Write-Host 'No ResourceQuota or LimitRange objects found in the namespace.'
}

Write-Step '3. Check whether the SC-03 Pod already exists'
$pod = Get-PodObject -Name $PodName -Namespace $Namespace
if ($pod) {
    $existingScenario = $pod.metadata.labels.'opspilot.io/scenario'
    if ($existingScenario -ne $ScenarioId) {
        Stop-WithMessage "Pod '$PodName' already exists but its opspilot.io/scenario label is '$existingScenario', not '$ScenarioId'. Refusing to modify it."
    }
    Write-Host "Existing SC-03 Pod found. It will be inspected, not recreated. UID: $($pod.metadata.uid)"
}
else {
    Write-Step '4. Create the SC-03 reproduction (only this scenario)'
    Write-Host "Running: $RunScript -Scenario $ScenarioId"
    & (Join-Path $RepoRoot $RunScript) -Scenario $ScenarioId
    if ($LASTEXITCODE -and $LASTEXITCODE -ne 0) {
        Stop-WithMessage "The scenario runner returned exit code $LASTEXITCODE. Review its output."
    }
}

Write-Step '5. Wait for the expected Unschedulable condition'
$deadline = (Get-Date).AddSeconds(90)
$conditionFound = $false
$pod = $null
while ((Get-Date) -lt $deadline) {
    $pod = Get-PodObject -Name $PodName -Namespace $Namespace
    if ($pod) {
        $condition = @($pod.status.conditions | Where-Object { $_.type -eq 'PodScheduled' } | Select-Object -First 1)
        if ($condition.Count -gt 0 -and $condition[0].status -eq 'False' -and $condition[0].reason -eq 'Unschedulable') {
            $conditionFound = $true
            break
        }
    }
    Start-Sleep -Seconds 2
}

if (-not $pod) { Stop-WithMessage "Pod '$PodName' was not found after running the scenario script." }
Write-Host "Pod UID: $($pod.metadata.uid)"
Write-Host "Pod phase: $($pod.status.phase)"
Write-Host "Assigned node: $(if ($pod.spec.nodeName) { $pod.spec.nodeName } else { '<none>' })"
if (-not $conditionFound) {
    Write-Host 'Pod conditions:'
    $pod.status.conditions | Format-Table type,status,reason,message -Wrap | Out-Host
    Stop-WithMessage 'The Pod did not reach PodScheduled=False / Unschedulable within 90 seconds. Stopping before evidence collection; inspect the Pod and Events above.'
}
Write-Host 'Confirmed: PodScheduled=False / Unschedulable.' -ForegroundColor Green

# Read-only diagnostics. JSONPath is single-quoted on purpose: PowerShell
# strips unescaped double quotes inside native arguments, which made kubectl
# receive {\n} instead of {"\n"} and print a JSONPath parsing error.
Write-Step '5b. Pod phase, conditions and container state (read-only)'
Write-Host 'Pod phase:'
& kubectl get pod $PodName -n $Namespace -o 'jsonpath={.status.phase}{\"\n\"}'
Write-Host 'Pod conditions:'
& kubectl get pod $PodName -n $Namespace -o 'jsonpath={range .status.conditions[*]}{.type}={.status} reason={.reason} message={.message}{\"\n\"}{end}'
Write-Host 'Container status:'
& kubectl get pod $PodName -n $Namespace -o 'jsonpath={range .status.containerStatuses[*]}container={.name} ready={.ready} restarts={.restartCount}{\"\n\"}{end}'
Write-Host 'Current container state:'
& kubectl get pod $PodName -n $Namespace -o 'jsonpath={range .status.containerStatuses[*]}{.name}: state={.state}{\"\n\"}{end}'
Write-Host 'Previous container state:'
& kubectl get pod $PodName -n $Namespace -o 'jsonpath={range .status.containerStatuses[*]}{.name}: lastState={.lastState}{\"\n\"}{end}'
if ($LASTEXITCODE -ne 0) {
    Write-Host 'Note: kubectl could not print one of the diagnostic fields. This does not affect evidence collection.' -ForegroundColor Yellow
}

Write-Step '6. Verify the FailedScheduling Event'
$eventFound = $false
$eventsRaw = & kubectl get events -n $Namespace --field-selector "involvedObject.name=$PodName" -o json
if ($LASTEXITCODE -eq 0) {
    $events = ($eventsRaw -join "`n" | ConvertFrom-Json).items
    foreach ($event in $events) {
        Write-Host ("{0} {1}: {2}" -f $event.type, $event.reason, $event.message)
        if ($event.reason -eq 'FailedScheduling') { $eventFound = $true }
    }
}
if (-not $eventFound) {
    Write-Host 'Warning: FailedScheduling Event was not found in this initial query. The collector will still run to capture the available evidence.' -ForegroundColor Yellow
}

Write-Step '7. Ensure the MCP server is reachable (start it if needed)'
New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null
if (-not (Test-TcpPort -ComputerName '127.0.0.1' -Port $McpPort)) {
    $stdoutLog = Join-Path $OutputDir 'mcp-server.stdout.log'
    $stderrLog = Join-Path $OutputDir 'mcp-server.stderr.log'
    Write-Host 'MCP server is not listening on port 8001. Starting it using the project virtual environment...'
    $mcpProcess = Start-Process -FilePath $PythonExe `
        -ArgumentList @('mcp\server.py') `
        -WorkingDirectory $RepoRoot `
        -WindowStyle Hidden `
        -RedirectStandardOutput $stdoutLog `
        -RedirectStandardError $stderrLog `
        -PassThru

    $mcpDeadline = (Get-Date).AddSeconds(25)
    while ((Get-Date) -lt $mcpDeadline -and -not (Test-TcpPort -ComputerName '127.0.0.1' -Port $McpPort)) {
        Start-Sleep -Seconds 1
        $mcpProcess.Refresh()
        if ($mcpProcess.HasExited) { break }
    }
    if (-not (Test-TcpPort -ComputerName '127.0.0.1' -Port $McpPort)) {
        if (Test-Path $stderrLog) { Write-Host 'MCP server stderr:'; Get-Content $stderrLog -Tail 40 }
        if (Test-Path $stdoutLog) { Write-Host 'MCP server stdout:'; Get-Content $stdoutLog -Tail 40 }
        Stop-WithMessage 'Could not start the MCP server on 127.0.0.1:8001. Check the server logs shown above.'
    }
    Write-Host "MCP server started (PID $($mcpProcess.Id)); logs are in $OutputDir."
}
else {
    Write-Host 'MCP server is already listening on 127.0.0.1:8001.'
}

Write-Step '8. Collect evidence through MCP and evaluate with EQG'
$incidentId = 'INC-SC03-LIVE-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
$collectorArgs = @(
    '-m', 'eqg.collect_cli',
    '--scenario', $ScenarioFile,
    '--pod-name', $PodName,
    '--namespace', $Namespace,
    '--incident-id', $incidentId,
    '--mcp-url', $McpUrl,
    '--output-dir', $OutputDir,
    '--sample-interval-seconds', '1',
    '--collection-timeout-seconds', '180',
    '--finalization-reserve-seconds', '60'
)
Write-Host "Incident ID: $incidentId"
Write-Host "Output directory: $OutputDir"
& $PythonExe @collectorArgs
$collectorExitCode = $LASTEXITCODE
if ($collectorExitCode -ne 0) {
    Stop-WithMessage "Collector exited with code $collectorExitCode. Inspect its output and artifacts before retrying."
}

Write-Step '9. Summarize the saved EQG report'
$reportFile = Get-ChildItem -Path $OutputDir -Filter 'eqg-report.json' -File -Recurse -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime -Descending |
    Select-Object -First 1
if (-not $reportFile) {
    Write-Host "Collector completed, but no eqg-report.json was found under $OutputDir." -ForegroundColor Yellow
}
else {
    $report = Get-Content $reportFile.FullName -Raw | ConvertFrom-Json
    Write-Host "Report: $($reportFile.FullName)"
    Write-Host "Decision: $($report.decision)" -ForegroundColor $(if ($report.decision -eq 'SUFFICIENT') { 'Green' } else { 'Yellow' })
    Write-Host "Permission: $($report.permission)"
    if ($report.dimensions) {
        Write-Host 'EQG dimensions:'
        foreach ($dimensionName in @('provenance', 'completeness', 'freshness', 'consistency')) {
            $dimension = $report.dimensions.$dimensionName
            if ($dimension) { Write-Host ("  {0}: {1}" -f $dimensionName, $dimension.status) }
        }
    }
    if ($report.issues) {
        Write-Host 'Issues:'
        $report.issues | ForEach-Object { Write-Host ("  [{0}] {1}" -f $_.code, $_.message) }
    }
}

Write-Step '10. Finish — resources preserved'
Write-Host 'SC-03 Pod was NOT deleted. Review the report and evidence before cleanup.' -ForegroundColor Green
Write-Host "Evidence directory: $OutputDir"
Write-Host 'When you explicitly decide to clean up SC-03, run this separately in PowerShell:'
Write-Host '.\scripts\reset-scenario.ps1 -Scenario SC-03' -ForegroundColor Yellow
