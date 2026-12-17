OpsPilot Collector Upgrade v1.1 — Bounded Pod Discovery Retry

WHAT THIS FIXES
The collector previously made one list_pods request and immediately failed if
that response did not include the requested Pod. A transient empty inventory
could therefore abort collection even though the Pod became visible shortly
afterward.

The updated collector retries target-Pod discovery up to three times, with a
0.75-second interval, while respecting the existing overall collection
 deadline and per-call timeout. A recovered inventory lookup is preserved in
attempt_history but does not leave a stale list_pods error that would mark the
final evidence source as partial.

FILES
- eqg/mcp_collector.py: complete replacement file
- tests/eqg/test_pod_discovery_retry.py: new regression test

INSTALL (Windows CMD)
1. Copy this ZIP to C:\Users\bilel\Downloads\OpsPilot_Collector_Upgrade_v1_1.zip
2. From the repository root, run:

   powershell -NoProfile -Command "Expand-Archive -LiteralPath 'C:\Users\bilel\Downloads\OpsPilot_Collector_Upgrade_v1_1.zip' -DestinationPath '.' -Force"

3. Run the focused tests:

   .\.venv\Scripts\python.exe -m pytest tests\eqg\test_mcp_collector.py tests\eqg\test_scenario_aware_collector.py tests\eqg\test_pod_discovery_retry.py -q

4. Run the complete suite:

   .\.venv\Scripts\python.exe -m pytest -q

Expected: the previous 129 tests plus the new regression test should pass.

No Kubernetes resources are modified by installing this patch or running tests.
