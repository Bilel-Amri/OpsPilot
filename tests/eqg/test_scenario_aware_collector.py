"""Regression tests for scenario-aware, bounded MCP collection."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from types import SimpleNamespace

from eqg.mcp_collector import collect_from_mcp


POD_UID = "scenario-aware-pod-uid"
POD_NAME = "scenario-aware-demo"
NAMESPACE = "opspilot-lab"
COLLECTION_TIME = "2026-11-19T20:00:00Z"


class FakeResult:
    def __init__(self, structured_content=None, *, is_error=False, content=None):
        self.structured_content = structured_content
        self.is_error = is_error
        self.content = content or []


class FakeTool:
    def __init__(self, name: str):
        self.name = name


class ScenarioFakeClient:
    def __init__(
        self,
        url: str,
        *,
        status_sequence: list[dict] | None = None,
        event_sequence: list[list[dict]] | None = None,
        slow_status_seconds: float = 0,
    ):
        self.url = url
        self.status_sequence = status_sequence or []
        self.event_sequence = event_sequence or [[]]
        self.slow_status_seconds = slow_status_seconds
        self.calls: list[tuple[str, dict]] = []
        self.status_count = 0
        self.event_count = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False

    async def list_tools(self):
        return SimpleNamespace(tools=[
            FakeTool("list_pods"),
            FakeTool("get_pod_status"),
            FakeTool("get_pod_logs"),
            FakeTool("get_recent_events"),
        ])

    async def call_tool(self, tool_name, arguments):
        self.calls.append((tool_name, deepcopy(arguments)))

        if tool_name == "list_pods":
            return FakeResult({
                "namespace": NAMESPACE,
                "collected_at": COLLECTION_TIME,
                "pods": [{
                    "name": POD_NAME,
                    "namespace": NAMESPACE,
                    "uid": POD_UID,
                    "resource_version": "100",
                    "containers": [{
                        "name": "demo-app",
                        "image": "registry.example/demo:v1",
                        "image_pull_policy": "Always",
                    }],
                }],
            })

        if tool_name == "get_pod_status":
            if self.slow_status_seconds:
                await asyncio.sleep(self.slow_status_seconds)

            self.status_count += 1
            if self.status_sequence:
                payload = self.status_sequence[
                    min(self.status_count - 1, len(self.status_sequence) - 1)
                ]
                return FakeResult(deepcopy(payload))

            return FakeResult(make_status(
                collected_at=f"2026-11-19T20:00:{self.status_count:02d}Z",
                waiting_reason="CrashLoopBackOff",
                restart_count=3,
            ))

        if tool_name == "get_recent_events":
            self.event_count += 1
            events = self.event_sequence[
                min(self.event_count - 1, len(self.event_sequence) - 1)
            ]
            return FakeResult({
                "namespace": NAMESPACE,
                "pod_name_filter": POD_NAME,
                "since_seconds": arguments["since_seconds"],
                "collected_at": f"2026-11-19T20:01:{self.event_count:02d}Z",
                "result_truncated": False,
                "collection_truncated": False,
                "events": deepcopy(events),
            })

        if tool_name == "get_pod_logs":
            previous = arguments["previous"]
            return FakeResult({
                "collection_status": "unavailable",
                "pod_name": POD_NAME,
                "namespace": NAMESPACE,
                "pod_uid": POD_UID,
                "pod_resource_version": "100",
                "container_name": arguments["container_name"],
                "container_id": "containerd://demo",
                "previous": previous,
                "collected_at": "2026-11-19T20:02:00Z",
                "logs_available": False,
                "logs": None,
            })

        raise AssertionError(f"Unexpected MCP tool: {tool_name}")


def make_status(
    *,
    collected_at: str,
    waiting_reason: str | None,
    restart_count: int,
    image_pull_policy: str = "Always",
    last_state: dict | None = None,
    exit_code: int | None = None,
    resource_limits: dict | None = None,
) -> dict:
    state = (
        {"type": "waiting", "reason": waiting_reason}
        if waiting_reason
        else {"type": "running", "started_at": "2026-11-19T20:00:00Z"}
    )

    container = {
        "name": "demo-app",
        "image": "registry.example/demo:v1",
        "image_pull_policy": image_pull_policy,
        "restart_count": restart_count,
        "container_id": "containerd://demo",
        "state": state,
        "last_state": last_state,
        "resources": {
            "requests": {"memory": "32Mi"},
            "limits": resource_limits or {"memory": "64Mi"},
        },
    }

    return {
        "pod_name": POD_NAME,
        "namespace": NAMESPACE,
        "pod_uid": POD_UID,
        "creation_timestamp": "2026-11-19T20:00:00Z",
        "resource_version": str(100 + restart_count),
        "collected_at": collected_at,
        "phase": "Running" if waiting_reason == "CrashLoopBackOff" else "Pending",
        "containers": [container],
    }


def factory(client):
    return lambda url: client


async def no_sleep(seconds: float):
    return None


def test_sc01_stops_when_waiting_and_restart_temporal_proof_pass():
    statuses = [
        make_status(
            collected_at="2026-11-19T20:00:05Z",
            waiting_reason=None,
            restart_count=1,
        ),
        make_status(
            collected_at="2026-11-19T20:00:10Z",
            waiting_reason="CrashLoopBackOff",
            restart_count=2,
        ),
        make_status(
            collected_at="2026-11-19T20:00:15Z",
            waiting_reason="CrashLoopBackOff",
            restart_count=3,
        ),
    ]
    client = ScenarioFakeClient("http://test/mcp", status_sequence=statuses)
    scenario = {
        "scenario_id": "SC-01",
        "title": "CrashLoopBackOff",
        "family": "crashloopbackoff",
        "required_observations": [
            {"field": "pod_uid", "source_type": "pod_status", "criticality": "critical"},
            {"field": "pod_phase", "source_type": "pod_status", "criticality": "critical"},
            {
                "field": "container_state_waiting_reason",
                "source_type": "pod_status",
                "expected_value": "CrashLoopBackOff",
                "criticality": "critical",
            },
            {
                "field": "restart_count",
                "source_type": "pod_status",
                "expected_condition": ">= 3 within ~3 minutes",
                "criticality": "critical",
            },
            {"field": "container_image", "source_type": "pod_status", "criticality": "critical"},
        ],
    }

    result = asyncio.run(collect_from_mcp(
        pod_name=POD_NAME,
        scenario=scenario,
        max_status_samples=10,
        max_collection_duration_seconds=10,
        sample_interval_seconds=0,
        client_factory=factory(client),
        sleep=no_sleep,
    ))

    assert len(result.pod_status_samples) == 3
    assert result.critical_observations_satisfied is True
    assert result.collection_stop_reason == "critical_observations_satisfied"
    assert result.missing_critical_observations == []
    assert sum(name == "get_pod_status" for name, _ in client.calls) == 3


def test_sc02_waits_for_critical_errimagepull_event():
    statuses = [
        make_status(
            collected_at="2026-11-19T20:00:05Z",
            waiting_reason="ErrImagePull",
            restart_count=0,
            image_pull_policy="Always",
        ),
        make_status(
            collected_at="2026-11-19T20:00:10Z",
            waiting_reason="ImagePullBackOff",
            restart_count=0,
            image_pull_policy="Always",
        ),
    ]
    event = {
        "reason": "ErrImagePull",
        "message": "Failed to pull image",
        "type": "Warning",
        "involved_object": {
            "uid": POD_UID,
            "name": POD_NAME,
            "namespace": NAMESPACE,
            "kind": "Pod",
        },
        "event_timestamp": "2026-11-19T20:00:08Z",
    }
    client = ScenarioFakeClient(
        "http://test/mcp",
        status_sequence=statuses,
        event_sequence=[[], [event]],
    )
    scenario = {
        "scenario_id": "SC-02",
        "title": "ImagePullBackOff",
        "family": "imagepullbackoff",
        "required_observations": [
            {"field": "pod_uid", "source_type": "pod_status", "criticality": "critical"},
            {"field": "pod_phase", "source_type": "pod_status", "criticality": "critical"},
            {
                "field": "container_state_waiting_reason",
                "source_type": "pod_status",
                "expected_value": "ImagePullBackOff",
                "criticality": "critical",
            },
            {"field": "container_image", "source_type": "pod_status", "criticality": "critical"},
            {
                "field": "linked_events",
                "source_type": "pod_events",
                "expected_value": "ErrImagePull",
                "criticality": "critical",
            },
            {
                "field": "no_errimageneverpull",
                "source_type": "pod_status",
                "expected_value": True,
                "criticality": "critical",
            },
        ],
    }

    result = asyncio.run(collect_from_mcp(
        pod_name=POD_NAME,
        scenario=scenario,
        max_status_samples=10,
        max_collection_duration_seconds=10,
        sample_interval_seconds=0,
        client_factory=factory(client),
        sleep=no_sleep,
    ))

    assert len(result.pod_status_samples) == 2
    assert client.event_count == 2
    assert result.critical_observations_satisfied is True
    assert result.collection_stop_reason == "critical_observations_satisfied"
    assert result.recent_events["events"][0]["reason"] == "ErrImagePull"


def test_sc04_waits_until_oom_restart_threshold_is_observed():
    statuses = [
        make_status(
            collected_at="2026-11-19T20:00:05Z",
            waiting_reason=None,
            restart_count=1,
            last_state={"type": "terminated", "reason": "OOMKilled", "exit_code": 137},
        ),
        make_status(
            collected_at="2026-11-19T20:00:10Z",
            waiting_reason=None,
            restart_count=2,
            last_state={"type": "terminated", "reason": "OOMKilled", "exit_code": 137},
        ),
    ]
    client = ScenarioFakeClient("http://test/mcp", status_sequence=statuses)
    scenario = {
        "scenario_id": "SC-04",
        "title": "OOMKilled",
        "family": "oomkilled",
        "required_observations": [
            {"field": "pod_uid", "source_type": "pod_status", "criticality": "critical"},
            {
                "field": "container_last_state_terminated_reason",
                "source_type": "pod_status",
                "expected_value": "OOMKilled",
                "criticality": "critical",
            },
            {"field": "exit_code", "source_type": "pod_status", "criticality": "critical"},
            {
                "field": "restart_count",
                "source_type": "pod_status",
                "expected_condition": ">= 2",
                "criticality": "critical",
            },
            {"field": "resource_limits", "source_type": "pod_status", "criticality": "critical"},
        ],
    }

    result = asyncio.run(collect_from_mcp(
        pod_name=POD_NAME,
        scenario=scenario,
        max_status_samples=10,
        max_collection_duration_seconds=10,
        sample_interval_seconds=0,
        client_factory=factory(client),
        sleep=no_sleep,
    ))

    assert len(result.pod_status_samples) == 2
    assert result.critical_observations_satisfied is True
    assert result.collection_stop_reason == "critical_observations_satisfied"


def test_scenario_mode_returns_incomplete_when_max_samples_reached():
    statuses = [
        make_status(
            collected_at="2026-11-19T20:00:05Z",
            waiting_reason="ContainerCreating",
            restart_count=0,
        ),
    ]
    client = ScenarioFakeClient("http://test/mcp", status_sequence=statuses)
    scenario = {
        "scenario_id": "SC-01",
        "title": "CrashLoopBackOff",
        "family": "crashloopbackoff",
        "required_observations": [
            {
                "field": "container_state_waiting_reason",
                "source_type": "pod_status",
                "expected_value": "CrashLoopBackOff",
                "criticality": "critical",
            },
        ],
    }

    result = asyncio.run(collect_from_mcp(
        pod_name=POD_NAME,
        scenario=scenario,
        max_status_samples=2,
        max_collection_duration_seconds=10,
        sample_interval_seconds=0,
        client_factory=factory(client),
        sleep=no_sleep,
    ))

    assert len(result.pod_status_samples) == 2
    assert result.critical_observations_satisfied is False
    assert result.collection_stop_reason == "max_status_samples_reached"
    # The collector must record *which* critical observation is still missing
    # so a PARTIAL EQG result is explainable instead of silent.
    assert result.missing_critical_observations == [
        "container_state_waiting_reason"
    ]


def test_per_call_timeout_is_recorded_in_attempt_history():
    client = ScenarioFakeClient(
        "http://test/mcp",
        slow_status_seconds=0.05,
    )
    scenario = {
        "scenario_id": "SC-01",
        "title": "CrashLoopBackOff",
        "family": "crashloopbackoff",
        "required_observations": [
            {
                "field": "container_state_waiting_reason",
                "source_type": "pod_status",
                "expected_value": "CrashLoopBackOff",
                "criticality": "critical",
            },
        ],
    }

    result = asyncio.run(collect_from_mcp(
        pod_name=POD_NAME,
        scenario=scenario,
        max_status_samples=1,
        max_collection_duration_seconds=1,
        per_call_timeout_seconds=0.005,
        sample_interval_seconds=0,
        client_factory=factory(client),
        sleep=no_sleep,
    ))

    status_attempts = [
        item for item in result.attempt_history
        if item["tool_name"] == "get_pod_status"
    ]
    assert len(status_attempts) == 1
    assert status_attempts[0]["outcome"] == "error"
    assert "timed out" in status_attempts[0]["error"]
    assert "get_pod_status" in result.tool_errors


def test_status_phase_reserves_time_for_events_and_both_log_responses():
    """Missing critical status evidence must not starve supporting sources."""

    statuses = [
        make_status(
            collected_at="2026-11-19T20:00:05Z",
            waiting_reason=None,
            restart_count=0,
        )
    ]
    client = ScenarioFakeClient(
        "http://test/mcp",
        status_sequence=statuses,
        slow_status_seconds=0.02,
    )
    scenario = {
        "scenario_id": "SC-01",
        "title": "CrashLoopBackOff",
        "family": "crashloopbackoff",
        "required_observations": [
            {
                "field": "pod_uid",
                "source_type": "pod_status",
                "criticality": "critical",
            },
            {
                "field": "container_state_waiting_reason",
                "source_type": "pod_status",
                "expected_value": "CrashLoopBackOff",
                "criticality": "critical",
            },
        ],
    }

    result = asyncio.run(collect_from_mcp(
        pod_name=POD_NAME,
        scenario=scenario,
        max_status_samples=1000,
        max_collection_duration_seconds=1.0,
        finalization_reserve_seconds=0.4,
        per_call_timeout_seconds=0.2,
        sample_interval_seconds=0,
        client_factory=factory(client),
        sleep=no_sleep,
    ))

    called_tools = [name for name, _ in client.calls]
    assert result.critical_observations_satisfied is False
    assert result.collection_stop_reason == "status_phase_deadline_reached"
    assert "get_recent_events" in called_tools
    assert called_tools.count("get_pod_logs") == 2
    assert len(result.pod_logs) == 2
    assert result.recent_events is not None
    assert result.finalization_reserve_seconds == 0.4
    assert result.collection_duration_seconds < 1.0
    assert result.status_collection_duration_seconds > 0
    assert result.finalization_duration_seconds >= 0


def test_scenario_mode_finalizes_even_when_max_status_samples_reached():
    client = ScenarioFakeClient(
        "http://test/mcp",
        status_sequence=[
            make_status(
                collected_at="2026-11-19T20:00:05Z",
                waiting_reason=None,
                restart_count=0,
            )
        ],
    )
    scenario = {
        "scenario_id": "SC-01",
        "title": "CrashLoopBackOff",
        "family": "crashloopbackoff",
        "required_observations": [
            {
                "field": "container_state_waiting_reason",
                "source_type": "pod_status",
                "expected_value": "CrashLoopBackOff",
                "criticality": "critical",
            },
        ],
    }

    result = asyncio.run(collect_from_mcp(
        pod_name=POD_NAME,
        scenario=scenario,
        max_status_samples=1,
        max_collection_duration_seconds=5,
        finalization_reserve_seconds=1,
        per_call_timeout_seconds=1,
        sample_interval_seconds=0,
        client_factory=factory(client),
        sleep=no_sleep,
    ))

    called_tools = [name for name, _ in client.calls]
    assert result.collection_stop_reason == "max_status_samples_reached"
    assert "get_recent_events" in called_tools
    assert called_tools.count("get_pod_logs") == 2
    assert len(result.pod_logs) == 2
