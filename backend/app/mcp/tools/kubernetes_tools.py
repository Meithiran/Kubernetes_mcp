"""
Kubernetes MCP Tools
Production-grade tool implementations for Kubernetes operations.
The LLM can call these via tool/function calling.
"""

import logging
from typing import Any, Dict, List, Optional

from app.mcp.registry import ToolParameter, tool_registry
from app.core.config import settings

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────
# Helper: get k8s client
# ─────────────────────────────────────────────

async def _get_k8s_clients():
    """
    Returns (apps_v1, core_v1) k8s API clients.
    Supports both in-cluster (pod) and kubeconfig (local/dev).
    """
    try:
        from kubernetes_asyncio import client, config
        from kubernetes_asyncio.client import ApiClient

        if settings.K8S_IN_CLUSTER:
            await config.load_incluster_config()
        else:
            await config.load_kube_config(config_file=settings.KUBECONFIG_PATH)

        api_client = ApiClient()
        return (
            client.AppsV1Api(api_client),
            client.CoreV1Api(api_client),
            api_client,
        )
    except ImportError:
        raise RuntimeError(
            "kubernetes-asyncio not installed. "
            "Run: pip install kubernetes-asyncio"
        )


# ─────────────────────────────────────────────
# Tool 1: Deploy Application
# ─────────────────────────────────────────────

@tool_registry.register(
    name="k8s_deploy",
    description=(
        "Deploy or update an application in Kubernetes. "
        "Creates or patches a Deployment resource. "
        "Use when the user asks to deploy, update, or rollout an application."
    ),
    category="kubernetes",
    requires_confirmation=True,
    parameters=[
        ToolParameter(
            name="app_name",
            type="string",
            description="Name of the application/deployment (e.g. 'backend-api', 'frontend')",
            required=True,
        ),
        ToolParameter(
            name="image",
            type="string",
            description="Docker image to deploy (e.g. 'myrepo/backend:v1.2.3')",
            required=True,
        ),
        ToolParameter(
            name="namespace",
            type="string",
            description="Kubernetes namespace (default: 'default')",
            required=False,
            default="default",
        ),
        ToolParameter(
            name="replicas",
            type="integer",
            description="Number of pod replicas (default: 2)",
            required=False,
            default=2,
        ),
        ToolParameter(
            name="env_vars",
            type="object",
            description="Environment variables as key-value pairs",
            required=False,
            default={},
        ),
        ToolParameter(
            name="port",
            type="integer",
            description="Container port to expose (default: 8080)",
            required=False,
            default=8080,
        ),
    ],
)
async def k8s_deploy(
    app_name: str,
    image: str,
    namespace: str = "default",
    replicas: int = 2,
    env_vars: Dict[str, str] = None,
    port: int = 8080,
) -> Dict[str, Any]:
    """Deploy or update a Kubernetes Deployment."""
    from kubernetes_asyncio import client
    apps_v1, _, api_client = await _get_k8s_clients()

    env_list = []
    if env_vars:
        env_list = [
            client.V1EnvVar(name=k, value=v)
            for k, v in env_vars.items()
        ]

    container = client.V1Container(
        name=app_name,
        image=image,
        ports=[client.V1ContainerPort(container_port=port)],
        env=env_list,
        resources=client.V1ResourceRequirements(
            requests={"memory": "128Mi", "cpu": "100m"},
            limits={"memory": "512Mi", "cpu": "500m"},
        ),
        liveness_probe=client.V1Probe(
            http_get=client.V1HTTPGetAction(path="/health", port=port),
            initial_delay_seconds=30,
            period_seconds=10,
        ),
    )

    deployment = client.V1Deployment(
        api_version="apps/v1",
        kind="Deployment",
        metadata=client.V1ObjectMeta(
            name=app_name,
            namespace=namespace,
            labels={"app": app_name, "managed-by": "ai-chatbot-mcp"},
        ),
        spec=client.V1DeploymentSpec(
            replicas=replicas,
            selector=client.V1LabelSelector(match_labels={"app": app_name}),
            template=client.V1PodTemplateSpec(
                metadata=client.V1ObjectMeta(labels={"app": app_name}),
                spec=client.V1PodSpec(containers=[container]),
            ),
            strategy=client.V1DeploymentStrategy(
                type="RollingUpdate",
                rolling_update=client.V1RollingUpdateDeployment(
                    max_unavailable="25%",
                    max_surge="25%",
                ),
            ),
        ),
    )

    try:
        # Try to patch existing, create if not found
        result = await apps_v1.patch_namespaced_deployment(
            name=app_name,
            namespace=namespace,
            body=deployment,
        )
        action = "updated"
    except Exception:
        result = await apps_v1.create_namespaced_deployment(
            namespace=namespace,
            body=deployment,
        )
        action = "created"
    finally:
        await api_client.close()

    return {
        "status": "success",
        "action": action,
        "app_name": app_name,
        "namespace": namespace,
        "image": image,
        "replicas": replicas,
        "message": f"Deployment '{app_name}' {action} successfully in namespace '{namespace}'",
    }


# ─────────────────────────────────────────────
# Tool 2: Get Pod Status
# ─────────────────────────────────────────────

@tool_registry.register(
    name="k8s_pod_status",
    description=(
        "Get the status of pods in a Kubernetes namespace. "
        "Shows running, pending, failed, and crashed pods. "
        "Use when user asks about pod status, running services, or cluster health."
    ),
    category="kubernetes",
    parameters=[
        ToolParameter(
            name="namespace",
            type="string",
            description="Kubernetes namespace to query (use 'all' for all namespaces)",
            required=False,
            default="default",
        ),
        ToolParameter(
            name="app_name",
            type="string",
            description="Filter pods by app label (optional)",
            required=False,
            default=None,
        ),
    ],
)
async def k8s_pod_status(
    namespace: str = "default",
    app_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Get pod status from Kubernetes."""
    _, core_v1, api_client = await _get_k8s_clients()

    try:
        label_selector = f"app={app_name}" if app_name else None

        if namespace == "all":
            pods = await core_v1.list_pod_for_all_namespaces(
                label_selector=label_selector
            )
        else:
            pods = await core_v1.list_namespaced_pod(
                namespace=namespace,
                label_selector=label_selector,
            )

        pod_list = []
        summary = {"running": 0, "pending": 0, "failed": 0, "unknown": 0}

        for pod in pods.items:
            phase = pod.status.phase or "Unknown"
            phase_lower = phase.lower()

            if phase_lower in summary:
                summary[phase_lower] += 1
            else:
                summary["unknown"] += 1

            # Container statuses
            containers = []
            if pod.status.container_statuses:
                for cs in pod.status.container_statuses:
                    containers.append({
                        "name": cs.name,
                        "ready": cs.ready,
                        "restart_count": cs.restart_count,
                        "image": cs.image,
                    })

            pod_list.append({
                "name": pod.metadata.name,
                "namespace": pod.metadata.namespace,
                "phase": phase,
                "node": pod.spec.node_name,
                "ip": pod.status.pod_ip,
                "age": str(pod.metadata.creation_timestamp),
                "containers": containers,
            })

        return {
            "status": "success",
            "total_pods": len(pod_list),
            "summary": summary,
            "pods": pod_list,
        }
    finally:
        await api_client.close()


# ─────────────────────────────────────────────
# Tool 3: Fetch Logs
# ─────────────────────────────────────────────

@tool_registry.register(
    name="k8s_fetch_logs",
    description=(
        "Fetch logs from a Kubernetes pod or deployment. "
        "Use when user asks to see logs, debug errors, or investigate a service."
    ),
    category="kubernetes",
    parameters=[
        ToolParameter(
            name="app_name",
            type="string",
            description="Name of the app/deployment to get logs from",
            required=True,
        ),
        ToolParameter(
            name="namespace",
            type="string",
            description="Kubernetes namespace",
            required=False,
            default="default",
        ),
        ToolParameter(
            name="tail_lines",
            type="integer",
            description="Number of recent log lines to return (default: 100)",
            required=False,
            default=100,
        ),
        ToolParameter(
            name="container",
            type="string",
            description="Container name (if pod has multiple containers)",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="since_seconds",
            type="integer",
            description="Get logs from the last N seconds",
            required=False,
            default=3600,
        ),
    ],
)
async def k8s_fetch_logs(
    app_name: str,
    namespace: str = "default",
    tail_lines: int = 100,
    container: Optional[str] = None,
    since_seconds: int = 3600,
) -> Dict[str, Any]:
    """Fetch logs from a Kubernetes pod."""
    _, core_v1, api_client = await _get_k8s_clients()

    try:
        # Find pods for this app
        pods = await core_v1.list_namespaced_pod(
            namespace=namespace,
            label_selector=f"app={app_name}",
        )

        if not pods.items:
            return {
                "status": "error",
                "message": f"No pods found for app '{app_name}' in namespace '{namespace}'",
            }

        # Get logs from the first running pod
        target_pod = None
        for pod in pods.items:
            if pod.status.phase == "Running":
                target_pod = pod
                break

        if not target_pod:
            target_pod = pods.items[0]  # Fallback to first pod

        logs = await core_v1.read_namespaced_pod_log(
            name=target_pod.metadata.name,
            namespace=namespace,
            container=container,
            tail_lines=tail_lines,
            since_seconds=since_seconds,
            timestamps=True,
        )

        log_lines = logs.split("\n") if logs else []

        return {
            "status": "success",
            "pod_name": target_pod.metadata.name,
            "namespace": namespace,
            "app_name": app_name,
            "total_lines": len(log_lines),
            "logs": log_lines,
            "message": f"Retrieved {len(log_lines)} log lines from pod '{target_pod.metadata.name}'",
        }
    finally:
        await api_client.close()


# ─────────────────────────────────────────────
# Tool 4: Scale Deployment
# ─────────────────────────────────────────────

@tool_registry.register(
    name="k8s_scale",
    description=(
        "Scale a Kubernetes deployment up or down. "
        "Use when user asks to scale, increase replicas, or reduce instances."
    ),
    category="kubernetes",
    requires_confirmation=True,
    parameters=[
        ToolParameter(
            name="app_name",
            type="string",
            description="Name of the deployment to scale",
            required=True,
        ),
        ToolParameter(
            name="replicas",
            type="integer",
            description="Desired number of replicas",
            required=True,
        ),
        ToolParameter(
            name="namespace",
            type="string",
            description="Kubernetes namespace",
            required=False,
            default="default",
        ),
    ],
)
async def k8s_scale(
    app_name: str,
    replicas: int,
    namespace: str = "default",
) -> Dict[str, Any]:
    """Scale a Kubernetes deployment."""
    from kubernetes_asyncio import client

    apps_v1, _, api_client = await _get_k8s_clients()

    try:
        scale = client.V1Scale(
            spec=client.V1ScaleSpec(replicas=replicas)
        )
        result = await apps_v1.patch_namespaced_deployment_scale(
            name=app_name,
            namespace=namespace,
            body=scale,
        )
        return {
            "status": "success",
            "app_name": app_name,
            "namespace": namespace,
            "replicas": replicas,
            "message": f"Deployment '{app_name}' scaled to {replicas} replica(s)",
        }
    finally:
        await api_client.close()


# ─────────────────────────────────────────────
# Tool 5: List Deployments
# ─────────────────────────────────────────────

@tool_registry.register(
    name="k8s_list_deployments",
    description=(
        "List all deployments in a Kubernetes namespace. "
        "Use when user asks about services, deployments, or what's running."
    ),
    category="kubernetes",
    parameters=[
        ToolParameter(
            name="namespace",
            type="string",
            description="Kubernetes namespace (use 'all' for all namespaces)",
            required=False,
            default="default",
        ),
    ],
)
async def k8s_list_deployments(namespace: str = "default") -> Dict[str, Any]:
    """List all Kubernetes deployments."""
    apps_v1, _, api_client = await _get_k8s_clients()

    try:
        if namespace == "all":
            deployments = await apps_v1.list_deployment_for_all_namespaces()
        else:
            deployments = await apps_v1.list_namespaced_deployment(namespace=namespace)

        result = []
        for dep in deployments.items:
            result.append({
                "name": dep.metadata.name,
                "namespace": dep.metadata.namespace,
                "replicas": dep.spec.replicas,
                "ready_replicas": dep.status.ready_replicas or 0,
                "available_replicas": dep.status.available_replicas or 0,
                "image": dep.spec.template.spec.containers[0].image if dep.spec.template.spec.containers else "unknown",
                "age": str(dep.metadata.creation_timestamp),
            })

        return {
            "status": "success",
            "total": len(result),
            "deployments": result,
        }
    finally:
        await api_client.close()