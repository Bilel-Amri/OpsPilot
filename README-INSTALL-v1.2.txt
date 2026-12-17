OpsPilot Collector Upgrade v1.2 — Reserved finalization budget

WHY THIS UPDATE EXISTS
The live SC-01 run captured 88 Pod status observations but never observed
container state Waiting / CrashLoopBackOff. The collector continued polling
until the full 180-second deadline. It then skipped current logs, previous
logs, and Events because no time remained.

This update fixes the collection schedule. It does NOT manufacture a Waiting
state or relax the EQG completeness requirement. If Kubernetes does not return
the required Waiting observation, the report must remain PARTIAL.

CHANGES
1. eqg/mcp_collector.py
   - Adds a separate status-polling phase deadline.
   - Reserves time for final Event and log collection.
   - Default reserve: 60 seconds from a 180-second collection budget.
   - Uses the remaining finalization time fairly across the final Event and
     current/previous log calls, so one slow call cannot consume the entire
     reserve.
   - Records status-phase duration, finalization duration, and effective
     reserve in MCPCollection.
   - Uses explicit stop reason status_phase_deadline_reached when status
     polling stops to protect finalization time.
2. eqg/collect_cli.py
   - Adds --finalization-reserve-seconds (default 60).
   - Writes status/finalization timing to collection-metadata.json.
   - Changes default status sample interval from 2 seconds to 1 second to
     improve the chance of observing short-lived container states.
3. tests/eqg/test_scenario_aware_collector.py
   - Adds tests proving that Events and both log responses are still attempted
     when a critical status condition never appears or the sample cap is hit.

INSTALL (WINDOWS CMD)
1. Copy OpsPilot_Collector_Upgrade_v1_2.zip to:
   C:\Users\bilel\Downloads\OpsPilot_Collector_Upgrade_v1_2.zip
2. Open CMD in the repository:
   cd /d C:\Users\bilel\Downloads\OpsPilot
3. Extract:
   powershell -NoProfile -Command "Expand-Archive -LiteralPath 'C:\Users\bilel\Downloads\OpsPilot_Collector_Upgrade_v1_2.zip' -DestinationPath '.' -Force"

TEST
Focused tests:
   .\.venv\Scripts\python.exe -m pytest tests\eqg\test_mcp_collector.py tests\eqg\test_scenario_aware_collector.py tests\eqg\test_pod_discovery_retry.py -q

Full suite:
   .\.venv\Scripts\python.exe -m pytest -q

Expected local result based on the prior 130-test baseline: 132 passed.

CLI check:
   .\.venv\Scripts\python.exe -m eqg.collect_cli --help

LIVE COLLECTION BEHAVIOR
With the default overall budget of 180 seconds and reserve of 60 seconds:
- Status polling can use at most approximately 120 seconds.
- The remaining budget is reserved for final Events and logs.
- The finalization calls share the remaining time fairly.

Do not expect SUFFICIENT unless all critical observations are genuinely
present. Missing Waiting / CrashLoopBackOff remains a completeness failure.
No Kubernetes resource is created, changed, or deleted by installing this
update or running the offline tests.
