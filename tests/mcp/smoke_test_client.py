
"""Manual MCP integration test for all four OpsPilot tools."""

import asyncio
import json

from mcp import Client


MCP_URL = "http://127.0.0.1:8001/mcp"

EXPECTED_TOOLS = {
    "list_pods",
    "get_pod_status",
    "get_pod_logs",
    "get_recent_events",
}


async def main() -> None:
    async with Client(MCP_URL) as client:

        # 1. Discover all registered MCP tools.
        tools_result = await client.list_tools()
        tool_names = {tool.name for tool in tools_result.tools}

        print("Available tools:", sorted(tool_names))

        missing = EXPECTED_TOOLS - tool_names

        if missing:
            raise RuntimeError(f"Missing MCP tools: {sorted(missing)}")

        # 2. Discover a real Kubernetes Pod.
        pods_result = await client.call_tool("list_pods", {})

        if pods_result.is_error:
            raise RuntimeError("list_pods failed")

        pods = pods_result.structured_content

        if not isinstance(pods, dict) or not pods.get("pods"):
            raise RuntimeError("No Pods found in the Kubernetes namespace")

        pod = pods["pods"][0]
        pod_name = pod["name"]

        print("\nlist_pods: SUCCESS")
        print("Pod:", pod_name)
        print("Namespace:", pod.get("namespace"))
        print("Pod UID:", pod.get("uid"))

        # 3. Get detailed Pod and container status.
        status_result = await client.call_tool(
            "get_pod_status",
            {"pod_name": pod_name},
        )

        if status_result.is_error:
            raise RuntimeError("get_pod_status failed")

        status = status_result.structured_content

        if not isinstance(status, dict):
            raise RuntimeError("get_pod_status returned invalid structured content")

        print("\nget_pod_status: SUCCESS")

        # Display the complete raw status returned by MCP.
        print("\n========== FULL MCP POD STATUS ==========")
        print(json.dumps(status, indent=2, default=str))
        print("=========================================")

        print("\nPod phase:", status.get("phase"))

        containers = status.get("containers") or []

        if not containers:
            raise RuntimeError("No container statuses returned")

        # Display current and previous states separately.
        for container in containers:
            print("\nContainer:", container.get("name"))
            print("Image:", container.get("image"))
            print("Restart count:", container.get("restart_count"))
            print("Current state:")
            print(json.dumps(container.get("state"), indent=2))
            print("Previous state:")
            print(json.dumps(container.get("last_state"), indent=2))

        # Use the first container for the remaining tool checks.
        container_name = containers[0]["name"]

        # 4. Collect current container logs.
        logs_result = await client.call_tool(
            "get_pod_logs",
            {
                "pod_name": pod_name,
                "container_name": container_name,
                "previous": False,
                "tail_lines": 50,
                "timestamps": True,
            },
        )

        if logs_result.is_error:
            raise RuntimeError("get_pod_logs failed")

        logs = logs_result.structured_content

        if not isinstance(logs, dict):
            raise RuntimeError("get_pod_logs returned invalid structured content")

        if logs.get("collection_status") != "success":
            raise RuntimeError(
                f"Current log collection failed: {logs}"
            )

        print("\nget_pod_logs: SUCCESS")
        print("Lines:", logs.get("log_line_count"))
        print("Current logs:")
        print(logs.get("logs"))

        # 5. Collect recent Kubernetes Events for the selected Pod.
        events_result = await client.call_tool(
            "get_recent_events",
            {
                "pod_name": pod_name,
                "since_seconds": 86400,
                "limit": 50,
            },
        )

        if events_result.is_error:
            raise RuntimeError("get_recent_events failed")

        events = events_result.structured_content

        if not isinstance(events, dict):
            raise RuntimeError("get_recent_events returned invalid structured content")

        print("\nget_recent_events: SUCCESS")
        print("Events returned:", events.get("events_returned"))
        print(
            "Unknown timestamps:",
            events.get("events_with_unknown_timestamp"),
        )

        # Final result.
        print("\n" + "=" * 45)
        print("ALL FOUR MCP TOOLS PASSED")
        print("=" * 45)

        print("\nEvent response example:")
        print(json.dumps(events, indent=2, default=str))


if __name__ == "__main__":
    asyncio.run(main())
