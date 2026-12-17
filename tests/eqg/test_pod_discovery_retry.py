"""Regression test for transient empty Pod inventory during discovery."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from types import SimpleNamespace

from eqg.mcp_collector import collect_from_mcp


POD_NAME = "discovery-retry-demo"
POD_UID = "discovery-retry-uid"
NAMESPACE = "opspilot-lab"


class FakeResult:
    def __init__(self, payload):
        self.structured_content = payload
        self.is_error = False
        self.content = []


class FakeTool:
    def __init__(self, name):
        self.name = name


class EmptyThenVisibleClient:
    def __init__(self, url):
        self.url = url
        self.list_pods_calls = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def list_tools(self):
        return SimpleNamespace(tools=[
            FakeTool("list_pods"),
            FakeTool("get_pod_status"),
            FakeTool("get_pod_logs"),
            FakeTool("get_recent_events"),
        ])

    async def call_tool(self, name, arguments):
        if name == "list_pods":
            self.list_pods_calls += 1
            if self.list_pods_calls == 1:
                return FakeResult({
                    "namespace": NAMESPACE,
                    "collected_at": "2026-11-19T22:00:00Z",
                    "pods": [],
                })
            return FakeResult({
                "namespace": NAMESPACE,
                "collected_at": "2026-11-19T22:00:01Z",
                "pods": [{
                    "name": POD_NAME,
                    "namespace": NAMESPACE,
                    "uid": POD_UID,
                    "resource_version": "10",
                    "containers": [{
                        "name": "api",
                        "image": "example/demo:v1",
                    }],
                }],
            })

        if name == "get_pod_status":
            return FakeResult({
                "pod_name": POD_NAME,
                "namespace": NAMESPACE,
                "pod_uid": POD_UID,
                "creation_timestamp": "2026-11-19T21:59:00Z",
                "resource_version": "11",
                "collected_at": "2026-11-19T22:00:02Z",
                "phase": "Running",
                "containers": [{
                    "name": "api",
                    "image": "example/demo:v1",
                    "image_pull_policy": "IfNotPresent",
                    "container_id": "containerd://demo",
                    "restart_count": 0,
                    "state": {"type": "running"},
                    "last_state": None,
                    "resources": {"requests": {}, "limits": {}},
                }],
            })

        if name == "get_recent_events":
            return FakeResult({
                "namespace": NAMESPACE,
                "pod_name_filter": POD_NAME,
                "collected_at": "2026-11-19T22:00:03Z",
                "events": [],
            })

        if name == "get_pod_logs":
            return FakeResult({
                "collection_status": "unavailable",
                "pod_name": POD_NAME,
                "namespace": NAMESPACE,
                "pod_uid": POD_UID,
                "container_name": "api",
                "container_id": "containerd://demo",
                "previous": arguments["previous"],
                "collected_at": "2026-11-19T22:00:04Z",
                "logs_available": False,
                "logs": None,
            })

        raise AssertionError(f"Unexpected MCP tool: {name}")


async def no_sleep(_seconds: float):
    return None


def test_collector_retries_empty_inventory_then_discovers_target_pod():
    client = EmptyThenVisibleClient("http://test/mcp")

    result = asyncio.run(collect_from_mcp(
        pod_name=POD_NAME,
        expected_namespace=NAMESPACE,
        status_samples=1,
        sample_interval_seconds=0,
        max_collection_duration_seconds=5,
        per_call_timeout_seconds=1,
        client_factory=lambda _url: client,
        sleep=no_sleep,
    ))

    discovery_attempts = [
        attempt
        for attempt in result.attempt_history
        if attempt["tool_name"] == "list_pods"
    ]

    assert client.list_pods_calls == 2
    assert [item["outcome"] for item in discovery_attempts] == [
        "target_not_found",
        "success",
    ]
    assert result.target_pod["uid"] == POD_UID
    assert "list_pods" not in result.tool_errors
    assert len(result.pod_status_samples) == 1
