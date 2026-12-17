
"""Offline tests for the MCP collection client."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from eqg.mcp_collector import (
    MCPCollectionError,
    collect_from_mcp,
)


POD_UID = "pod-uid-collector-test"
POD_NAME = "collector-demo"
NAMESPACE = "opspilot-lab"


class FakeResult:
    def __init__(
        self,
        structured_content=None,
        *,
        is_error=False,
        content=None,
    ):
        self.structured_content = structured_content
        self.is_error = is_error
        self.content = content or []


class FakeTool:
    def __init__(self, name: str):
        self.name = name


class FakeClient:
    """A small fake implementing the MCP Client interface used by OpsPilot."""

    def __init__(
        self,
        url: str,
        *,
        missing_tools=None,
        failing_calls=None,
        wrong_status_uid=False,
    ):
        self.url = url
        self.missing_tools = set(missing_tools or [])
        self.failing_calls = set(failing_calls or [])
        self.wrong_status_uid = wrong_status_uid
        self.calls = []
        self.status_count = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False

    async def list_tools(self):
        names = {
            "list_pods",
            "get_pod_status",
            "get_pod_logs",
            "get_recent_events",
        } - self.missing_tools

        return SimpleNamespace(
            tools=[FakeTool(name) for name in sorted(names)]
        )

    async def call_tool(self, tool_name, arguments):
        self.calls.append((tool_name, arguments))

        if tool_name in self.failing_calls:
            raise RuntimeError(f"simulated {tool_name} failure")

        if tool_name == "list_pods":
            return FakeResult({
                "namespace": NAMESPACE,
                "collected_at": "2026-11-16T10:00:00Z",
                "pod_count": 1,
                "pods": [
                    {
                        "name": POD_NAME,
                        "namespace": NAMESPACE,
                        "uid": POD_UID,
                        "resource_version": "100",
                        "containers": [
                            {
                                "name": "demo-app",
                                "image": "opspilot-demo:0.1.0",
                            }
                        ],
                    }
                ],
            })

        if tool_name == "get_pod_status":
            self.status_count += 1

            uid = (
                "another-pod-uid"
                if self.wrong_status_uid
                else POD_UID
            )

            return FakeResult({
                "pod_name": POD_NAME,
                "namespace": NAMESPACE,
                "pod_uid": uid,
                "resource_version": str(100 + self.status_count),
                "collected_at": (
                    "2026-11-16T10:00:10Z"
                    if self.status_count == 1
                    else "2026-11-16T10:00:20Z"
                ),
                "phase": "Running",
                "containers": [
                    {
                        "name": "demo-app",
                        "image": "opspilot-demo:0.1.0",
                        "restart_count": self.status_count,
                        "container_id": "containerd://current",
                        "state": {
                            "type": "running",
                            "started_at": "2026-11-16T10:00:00Z",
                        },
                        "last_state": None,
                    }
                ],
            })

        if tool_name == "get_pod_logs":
            previous = arguments["previous"]

            return FakeResult({
                "collection_status": "success",
                "pod_name": POD_NAME,
                "namespace": NAMESPACE,
                "pod_uid": POD_UID,
                "pod_resource_version": "102",
                "container_name": arguments["container_name"],
                "container_id": "containerd://current",
                "previous": previous,
                "collected_at": "2026-11-16T10:00:30Z",
                "logs_available": True,
                "log_line_count": 1,
                "logs": (
                    "previous instance"
                    if previous
                    else "current instance"
                ),
            })

        if tool_name == "get_recent_events":
            assert arguments["pod_name"] == POD_NAME

            return FakeResult({
                "namespace": NAMESPACE,
                "pod_name_filter": POD_NAME,
                "since_seconds": arguments["since_seconds"],
                "collected_at": "2026-11-16T10:00:40Z",
                "result_truncated": False,
                "collection_truncated": False,
                "events": [],
                "events_returned": 0,
            })

        raise AssertionError(
            f"Unexpected MCP tool call: {tool_name}"
        )


async def no_sleep(seconds: float):
    """Avoid real delays in unit tests."""


def client_factory_for(fake_client):
    return lambda url: fake_client


def test_collector_calls_all_four_tools_and_repeats_status():
    fake_client = FakeClient("http://test/mcp")

    result = asyncio.run(
        collect_from_mcp(
            pod_name=POD_NAME,
            status_samples=2,
            sample_interval_seconds=10,
            client_factory=client_factory_for(fake_client),
            sleep=no_sleep,
        )
    )

    assert result.target_pod["uid"] == POD_UID
    assert len(result.pod_status_samples) == 2
    assert len(result.pod_logs) == 2
    assert result.recent_events is not None
    assert result.tool_errors == {}

    called_tools = [
        tool_name
        for tool_name, _ in fake_client.calls
    ]

    assert called_tools.count("list_pods") == 1
    assert called_tools.count("get_pod_status") == 2
    assert called_tools.count("get_pod_logs") == 2
    assert called_tools.count("get_recent_events") == 1


def test_collector_passes_previous_flag_for_both_log_calls():
    fake_client = FakeClient("http://test/mcp")

    asyncio.run(
        collect_from_mcp(
            pod_name=POD_NAME,
            status_samples=1,
            sample_interval_seconds=0,
            client_factory=client_factory_for(fake_client),
            sleep=no_sleep,
        )
    )

    log_calls = [
        arguments
        for name, arguments in fake_client.calls
        if name == "get_pod_logs"
    ]

    assert len(log_calls) == 2
    assert {call["previous"] for call in log_calls} == {
        True,
        False,
    }


def test_collector_rejects_a_different_pod_uid():
    fake_client = FakeClient(
        "http://test/mcp",
        wrong_status_uid=True,
    )

    with pytest.raises(
        MCPCollectionError,
        match="different Pod UID",
    ):
        asyncio.run(
            collect_from_mcp(
                pod_name=POD_NAME,
                status_samples=1,
                client_factory=client_factory_for(fake_client),
                sleep=no_sleep,
            )
        )


def test_collector_rejects_missing_mcp_tools():
    fake_client = FakeClient(
        "http://test/mcp",
        missing_tools={"get_recent_events"},
    )

    with pytest.raises(
        MCPCollectionError,
        match="missing required tools",
    ):
        asyncio.run(
            collect_from_mcp(
                pod_name=POD_NAME,
                status_samples=1,
                client_factory=client_factory_for(fake_client),
                sleep=no_sleep,
            )
        )


def test_log_tool_failure_is_recorded_and_collection_continues():
    fake_client = FakeClient(
        "http://test/mcp",
        failing_calls={"get_pod_logs"},
    )

    result = asyncio.run(
        collect_from_mcp(
            pod_name=POD_NAME,
            status_samples=1,
            client_factory=client_factory_for(fake_client),
            sleep=no_sleep,
        )
    )

    assert result.recent_events is not None
    assert result.pod_status_samples
    assert result.pod_logs == []
    assert "get_pod_logs" in result.tool_errors
