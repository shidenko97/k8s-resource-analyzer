#!/usr/bin/env python3
"""
Kubernetes Resource Utilization Analyzer

Analyzes Prometheus metrics to identify underutilized deployments in a Kubernetes cluster.
Calculates min/max/median/mean/p95/p99 statistics for CPU and RAM usage over a specified time range.
"""

import argparse
import base64
import sys
from datetime import datetime, timedelta
from typing import Any

import httpx
import numpy as np
from rich.console import Console
from rich.table import Table


class PrometheusClient:
    """Client for querying Prometheus API."""

    def __init__(self, url: str, timeout: int = 300):
        """Initialize Prometheus client.

        Args:
            url: Base URL of Prometheus server
            timeout: Request timeout in seconds
        """
        self.url = url.rstrip("/")
        self.timeout = timeout

    def query_range(
        self,
        query: str,
        start: datetime,
        end: datetime,
        step: str = "5m",
    ) -> dict[str, Any]:
        """Execute a range query against Prometheus.

        Args:
            query: PromQL query string
            start: Start time for the query range
            end: End time for the query range
            step: Query resolution step (e.g., "5m", "1h")

        Returns:
            Query results as a dictionary

        Raises:
            httpx.HTTPError: If the request fails
        """
        # Convert datetime to Unix timestamp (Prometheus expects this format)
        params = {
            "query": query,
            "start": start.timestamp(),
            "end": end.timestamp(),
            "step": step,
        }

        with httpx.Client(timeout=self.timeout) as client:
            response = client.get(f"{self.url}/api/v1/query_range", params=params)

            # Better error handling to show what went wrong
            if response.status_code != 200:
                error_detail = response.text
                try:
                    error_json = response.json()
                    if "error" in error_json:
                        error_detail = error_json["error"]
                except Exception:
                    pass
                raise ValueError(
                    f"Prometheus API error (HTTP {response.status_code}): {error_detail}\n"
                    f"Query: {query[:200]}..."
                )

            data = response.json()

            if data["status"] != "success":
                error_msg = data.get("error", "Unknown error")
                raise ValueError(
                    f"Prometheus query failed: {error_msg}\n"
                    f"Query: {query[:200]}..."
                )

            return data["data"]


class ResourceMetrics:
    """Container for resource metrics and statistics."""

    def __init__(self, workload: str):
        """Initialize resource metrics.

        Args:
            workload: Name of the workload (deployment, statefulset, etc.)
        """
        self.workload = workload
        self.cpu_usage_values: list[float] = []
        self.memory_usage_values: list[float] = []
        self.cpu_requests_values: list[float] = []
        self.cpu_limits_values: list[float] = []
        self.memory_requests_values: list[float] = []
        self.memory_limits_values: list[float] = []

    def add_cpu_usage(self, values: list[float]) -> None:
        """Add CPU usage data points."""
        self.cpu_usage_values.extend(values)

    def add_memory_usage(self, values: list[float]) -> None:
        """Add memory usage data points."""
        self.memory_usage_values.extend(values)

    def add_cpu_requests(self, values: list[float]) -> None:
        """Add CPU requests data points."""
        self.cpu_requests_values.extend(values)

    def add_cpu_limits(self, values: list[float]) -> None:
        """Add CPU limits data points."""
        self.cpu_limits_values.extend(values)

    def add_memory_requests(self, values: list[float]) -> None:
        """Add memory requests data points."""
        self.memory_requests_values.extend(values)

    def add_memory_limits(self, values: list[float]) -> None:
        """Add memory limits data points."""
        self.memory_limits_values.extend(values)

    def calculate_stats(self, values: list[float]) -> dict[str, float] | None:
        """Calculate statistical metrics for a set of values.

        Args:
            values: List of metric values

        Returns:
            Dictionary with min, max, median, mean, p95, p99 or None if no values
        """
        if not values:
            return None

        arr = np.array(values)
        return {
            "min": float(np.min(arr)),
            "max": float(np.max(arr)),
            "median": float(np.median(arr)),
            "mean": float(np.mean(arr)),
            "p95": float(np.percentile(arr, 95)),
            "p99": float(np.percentile(arr, 99)),
        }

    def get_cpu_stats(self) -> dict[str, float] | None:
        """Get CPU usage statistics."""
        return self.calculate_stats(self.cpu_usage_values)

    def get_memory_stats(self) -> dict[str, float] | None:
        """Get memory usage statistics."""
        return self.calculate_stats(self.memory_usage_values)

    def get_avg_cpu_request(self) -> float | None:
        """Get average CPU request."""
        return float(np.mean(self.cpu_requests_values)) if self.cpu_requests_values else None

    def get_avg_cpu_limit(self) -> float | None:
        """Get average CPU limit."""
        return float(np.mean(self.cpu_limits_values)) if self.cpu_limits_values else None

    def get_avg_memory_request(self) -> float | None:
        """Get average memory request."""
        return float(np.mean(self.memory_requests_values)) if self.memory_requests_values else None

    def get_avg_memory_limit(self) -> float | None:
        """Get average memory limit."""
        return float(np.mean(self.memory_limits_values)) if self.memory_limits_values else None

    def calculate_underutilization_score(self) -> float:
        """Calculate underutilization score.

        Higher score = more underutilized.
        Score is based on the gap between usage and requests/limits.

        Returns:
            Underutilization score (0-100)
        """
        cpu_stats = self.get_cpu_stats()
        memory_stats = self.get_memory_stats()

        if not cpu_stats or not memory_stats:
            return 0.0

        cpu_request = self.get_avg_cpu_request()
        memory_request = self.get_avg_memory_request()

        if not cpu_request or not memory_request:
            return 0.0

        # Calculate utilization percentages (using p95 to avoid spikes)
        cpu_utilization = (cpu_stats["p95"] / cpu_request * 100) if cpu_request > 0 else 0
        memory_utilization = (memory_stats["p95"] / memory_request * 100) if memory_request > 0 else 0

        # Underutilization score: 100 - avg(utilization)
        # Capped at 0-100 range
        score = 100 - ((cpu_utilization + memory_utilization) / 2)
        return max(0.0, min(100.0, score))


class K8sResourceAnalyzer:
    """Analyzer for Kubernetes resource utilization."""

    # PromQL query templates (using avg to get per-pod metrics)
    CPU_USAGE_QUERY = """
avg(
    sum(
        node_namespace_pod_container:container_cpu_usage_seconds_total:sum_irate{{namespace="{namespace}"}}
    ) by (namespace, pod)
  * on(namespace,pod)
    group_left(workload, workload_type) namespace_workload_pod:kube_pod_owner:relabel{{namespace="{namespace}", workload_type=~"{workload_type}"}}
) by (workload)
"""

    MEMORY_USAGE_QUERY = """
avg(
    sum(
        container_memory_working_set_bytes{{namespace="{namespace}", container!="", image!=""}}
    ) by (namespace, pod)
  * on(namespace,pod)
    group_left(workload, workload_type) namespace_workload_pod:kube_pod_owner:relabel{{namespace="{namespace}", workload_type=~"{workload_type}"}}
) by (workload)
"""

    CPU_REQUESTS_QUERY = """
avg(
    sum(
        kube_pod_container_resource_requests{{job="kube-state-metrics", namespace="{namespace}", resource="cpu"}}
    ) by (namespace, pod)
  * on(namespace,pod)
    group_left(workload, workload_type) namespace_workload_pod:kube_pod_owner:relabel{{namespace="{namespace}", workload_type=~"{workload_type}"}}
) by (workload)
"""

    CPU_LIMITS_QUERY = """
avg(
    sum(
        kube_pod_container_resource_limits{{job="kube-state-metrics", namespace="{namespace}", resource="cpu"}}
    ) by (namespace, pod)
  * on(namespace,pod)
    group_left(workload, workload_type) namespace_workload_pod:kube_pod_owner:relabel{{namespace="{namespace}", workload_type=~"{workload_type}"}}
) by (workload)
"""

    MEMORY_REQUESTS_QUERY = """
avg(
    sum(
        kube_pod_container_resource_requests{{job="kube-state-metrics", namespace="{namespace}", resource="memory"}}
    ) by (namespace, pod)
  * on(namespace,pod)
    group_left(workload, workload_type) namespace_workload_pod:kube_pod_owner:relabel{{namespace="{namespace}", workload_type=~"{workload_type}"}}
) by (workload)
"""

    MEMORY_LIMITS_QUERY = """
avg(
    sum(
        kube_pod_container_resource_limits{{job="kube-state-metrics", namespace="{namespace}", resource="memory"}}
    ) by (namespace, pod)
  * on(namespace,pod)
    group_left(workload, workload_type) namespace_workload_pod:kube_pod_owner:relabel{{namespace="{namespace}", workload_type=~"{workload_type}"}}
) by (workload)
"""

    def __init__(
        self,
        prometheus_url: str,
        namespace: str,
        workload_type: str = "deployment",
        min_cpu_threshold: float = 0.0,
        min_memory_threshold: float = 0.0,
    ):
        """Initialize the analyzer.

        Args:
            prometheus_url: URL of Prometheus server
            namespace: Kubernetes namespace to analyze
            workload_type: Type of workload (deployment, statefulset, etc.)
            min_cpu_threshold: Minimum CPU request (in cores) to consider (default: 0.0)
            min_memory_threshold: Minimum memory request (in bytes) to consider (default: 0.0)
        """
        self.client = PrometheusClient(prometheus_url)
        self.namespace = namespace
        self.workload_type = workload_type
        self.min_cpu_threshold = min_cpu_threshold
        self.min_memory_threshold = min_memory_threshold

    def _extract_values_from_result(self, result: dict[str, Any]) -> dict[str, list[float]]:
        """Extract time series values from Prometheus result.

        Args:
            result: Prometheus query result

        Returns:
            Dictionary mapping workload names to lists of values
        """
        workload_values: dict[str, list[float]] = {}

        for series in result.get("result", []):
            workload = series["metric"].get("workload", "unknown")
            values = [float(value) for _, value in series.get("values", [])]

            if workload not in workload_values:
                workload_values[workload] = []

            workload_values[workload].extend(values)

        return workload_values

    def analyze(
        self,
        days: int = 7,
        step: str = "5m",
    ) -> list[ResourceMetrics]:
        """Analyze resource utilization for the specified time range.

        Args:
            days: Number of days to analyze (looking back from now)
            step: Query resolution step

        Returns:
            List of ResourceMetrics objects
        """
        end = datetime.now()
        start = end - timedelta(days=days)

        console = Console()
        console.print(f"[bold blue]Analyzing {self.namespace} namespace from {start} to {end}[/bold blue]")

        # Prepare query parameters
        query_params = {
            "namespace": self.namespace,
            "workload_type": self.workload_type,
        }

        # Execute all queries
        console.print("[yellow]Querying CPU usage...[/yellow]")
        cpu_usage_result = self.client.query_range(
            self.CPU_USAGE_QUERY.format(**query_params),
            start,
            end,
            step,
        )

        console.print("[yellow]Querying memory usage...[/yellow]")
        memory_usage_result = self.client.query_range(
            self.MEMORY_USAGE_QUERY.format(**query_params),
            start,
            end,
            step,
        )

        console.print("[yellow]Querying CPU requests...[/yellow]")
        cpu_requests_result = self.client.query_range(
            self.CPU_REQUESTS_QUERY.format(**query_params),
            start,
            end,
            step,
        )

        console.print("[yellow]Querying CPU limits...[/yellow]")
        cpu_limits_result = self.client.query_range(
            self.CPU_LIMITS_QUERY.format(**query_params),
            start,
            end,
            step,
        )

        console.print("[yellow]Querying memory requests...[/yellow]")
        memory_requests_result = self.client.query_range(
            self.MEMORY_REQUESTS_QUERY.format(**query_params),
            start,
            end,
            step,
        )

        console.print("[yellow]Querying memory limits...[/yellow]")
        memory_limits_result = self.client.query_range(
            self.MEMORY_LIMITS_QUERY.format(**query_params),
            start,
            end,
            step,
        )

        # Extract values
        cpu_usage_values = self._extract_values_from_result(cpu_usage_result)
        memory_usage_values = self._extract_values_from_result(memory_usage_result)
        cpu_requests_values = self._extract_values_from_result(cpu_requests_result)
        cpu_limits_values = self._extract_values_from_result(cpu_limits_result)
        memory_requests_values = self._extract_values_from_result(memory_requests_result)
        memory_limits_values = self._extract_values_from_result(memory_limits_result)

        # Combine all workloads
        all_workloads = set()
        all_workloads.update(cpu_usage_values.keys())
        all_workloads.update(memory_usage_values.keys())
        all_workloads.update(cpu_requests_values.keys())
        all_workloads.update(memory_requests_values.keys())

        # Build ResourceMetrics objects
        metrics: list[ResourceMetrics] = []
        filtered_count = 0

        for workload in all_workloads:
            resource_metric = ResourceMetrics(workload)

            if workload in cpu_usage_values:
                resource_metric.add_cpu_usage(cpu_usage_values[workload])

            if workload in memory_usage_values:
                resource_metric.add_memory_usage(memory_usage_values[workload])

            if workload in cpu_requests_values:
                resource_metric.add_cpu_requests(cpu_requests_values[workload])

            if workload in cpu_limits_values:
                resource_metric.add_cpu_limits(cpu_limits_values[workload])

            if workload in memory_requests_values:
                resource_metric.add_memory_requests(memory_requests_values[workload])

            if workload in memory_limits_values:
                resource_metric.add_memory_limits(memory_limits_values[workload])

            # Apply threshold filters
            avg_cpu_request = resource_metric.get_avg_cpu_request()
            avg_memory_request = resource_metric.get_avg_memory_request()

            # Skip workloads below thresholds
            if avg_cpu_request and avg_cpu_request < self.min_cpu_threshold:
                filtered_count += 1
                continue

            if avg_memory_request and avg_memory_request < self.min_memory_threshold:
                filtered_count += 1
                continue

            metrics.append(resource_metric)

        console.print(f"[green]Found {len(metrics)} workloads[/green]")
        if filtered_count > 0:
            console.print(
                f"[yellow]Filtered out {filtered_count} workloads below resource thresholds[/yellow]"
            )
        return metrics


def format_bytes(bytes_value: float) -> str:
    """Format bytes to human-readable string.

    Args:
        bytes_value: Number of bytes

    Returns:
        Formatted string (e.g., "1.5 GiB")
    """
    for unit in ["B", "KiB", "MiB", "GiB", "TiB"]:
        if bytes_value < 1024.0:
            return f"{bytes_value:.2f} {unit}"
        bytes_value /= 1024.0
    return f"{bytes_value:.2f} PiB"


def format_cpu(cpu_cores: float) -> str:
    """Format CPU cores to human-readable string.

    Args:
        cpu_cores: Number of CPU cores

    Returns:
        Formatted string (e.g., "1.5 cores" or "500m")
    """
    if cpu_cores < 0.01:
        return f"{cpu_cores * 1000:.0f}m"
    return f"{cpu_cores:.3f} cores"


def generate_html_report(metrics: list[ResourceMetrics], top_n: int = 5, namespace: str = "") -> str:
    """Generate HTML report for underutilized workloads.

    Args:
        metrics: List of ResourceMetrics objects
        top_n: Number of top underutilized workloads to show
        namespace: Kubernetes namespace being analyzed

    Returns:
        HTML string containing the report
    """
    # Sort by underutilization score (descending)
    sorted_metrics = sorted(
        metrics,
        key=lambda m: m.calculate_underutilization_score(),
        reverse=True,
    )

    # Take top N
    top_underutilized = sorted_metrics[:top_n]

    html = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <style>
        body {{
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Arial, sans-serif;
            margin: 0;
            padding: 20px;
            background-color: #f5f7fa;
            font-size: 13px;
        }}
        .container {{
            max-width: 1000px;
            margin: 0 auto;
            background-color: white;
            padding: 20px;
            border-radius: 6px;
            box-shadow: 0 1px 3px rgba(0,0,0,0.1);
        }}
        h1 {{
            color: #d32f2f;
            font-size: 20px;
            margin: 0 0 15px 0;
            border-bottom: 2px solid #d32f2f;
            padding-bottom: 8px;
        }}
        .summary {{
            background-color: #e3f2fd;
            padding: 10px 12px;
            border-radius: 4px;
            margin-bottom: 15px;
            font-size: 12px;
        }}
        .summary strong {{
            font-weight: 600;
        }}
        table {{
            width: 100%;
            border-collapse: collapse;
            margin-bottom: 10px;
            font-size: 12px;
        }}
        th {{
            background-color: #37474f;
            color: white;
            padding: 8px;
            text-align: left;
            font-weight: 600;
            font-size: 11px;
            text-transform: uppercase;
            letter-spacing: 0.5px;
        }}
        td {{
            padding: 6px 8px;
            border-bottom: 1px solid #e0e0e0;
        }}
        tr:nth-child(even) {{
            background-color: #fafafa;
        }}
        tr:hover {{
            background-color: #f5f5f5;
        }}
        .workload-name {{
            font-weight: 600;
            color: #1565c0;
        }}
        .score {{
            font-weight: 600;
        }}
        .score-high {{
            color: #d32f2f;
        }}
        .score-medium {{
            color: #f57c00;
        }}
        .score-low {{
            color: #388e3c;
        }}
        .metric-good {{
            color: #388e3c;
        }}
        .metric-warning {{
            color: #f57c00;
        }}
        .metric-bad {{
            color: #d32f2f;
        }}
        .footer {{
            margin-top: 20px;
            padding-top: 10px;
            border-top: 1px solid #e0e0e0;
            color: #757575;
            font-size: 11px;
            text-align: center;
        }}
    </style>
</head>
<body>
    <div class="container">
        <h1>🔍 K8s Resource Utilization Report</h1>
        <div class="summary">
            <strong>Namespace:</strong> {namespace} |
            <strong>Analyzed:</strong> {len(metrics)} workloads |
            <strong>Top underutilized:</strong> {len(top_underutilized)}
        </div>

        <table>
            <thead>
                <tr>
                    <th>#</th>
                    <th>Workload</th>
                    <th>Score</th>
                    <th>CPU P95</th>
                    <th>CPU Request</th>
                    <th>CPU Usage</th>
                    <th>Memory P95</th>
                    <th>Mem Request</th>
                    <th>Mem Usage</th>
                </tr>
            </thead>
            <tbody>
"""

    for idx, metric in enumerate(top_underutilized, 1):
        score = metric.calculate_underutilization_score()
        cpu_stats = metric.get_cpu_stats()
        memory_stats = metric.get_memory_stats()

        # Determine score color class
        if score >= 70:
            score_class = "score-high"
        elif score >= 50:
            score_class = "score-medium"
        else:
            score_class = "score-low"

        cpu_p95 = format_cpu(cpu_stats["p95"]) if cpu_stats else "N/A"
        cpu_request = metric.get_avg_cpu_request()
        cpu_request_str = format_cpu(cpu_request) if cpu_request else "N/A"

        memory_p95 = format_bytes(memory_stats["p95"]) if memory_stats else "N/A"
        memory_request = metric.get_avg_memory_request()
        memory_request_str = format_bytes(memory_request) if memory_request else "N/A"

        # Calculate utilization percentages
        cpu_utilization = 0
        if cpu_stats and cpu_request and cpu_request > 0:
            cpu_utilization = (cpu_stats["p95"] / cpu_request * 100)

        memory_utilization = 0
        if memory_stats and memory_request and memory_request > 0:
            memory_utilization = (memory_stats["p95"] / memory_request * 100)

        # Determine metric color classes
        cpu_class = "metric-good" if cpu_utilization >= 70 else ("metric-warning" if cpu_utilization >= 50 else "metric-bad")
        mem_class = "metric-good" if memory_utilization >= 70 else ("metric-warning" if memory_utilization >= 50 else "metric-bad")

        html += f"""
                <tr>
                    <td>{idx}</td>
                    <td class="workload-name">{metric.workload}</td>
                    <td class="score {score_class}">{score:.1f}%</td>
                    <td>{cpu_p95}</td>
                    <td>{cpu_request_str}</td>
                    <td class="{cpu_class}">{cpu_utilization:.1f}%</td>
                    <td>{memory_p95}</td>
                    <td>{memory_request_str}</td>
                    <td class="{mem_class}">{memory_utilization:.1f}%</td>
                </tr>
"""

    html += f"""
            </tbody>
        </table>

        <div class="footer">
            Generated on {datetime.now().strftime("%Y-%m-%d %H:%M:%S UTC")} |
            🤖 Automated K8s Resource Analyzer
        </div>
    </div>
</body>
</html>
"""

    return html


def send_webhook(webhook_url: str, html_content: str, namespace: str) -> None:
    """Send HTML report to webhook endpoint.

    Args:
        webhook_url: URL of the webhook endpoint
        html_content: HTML content to send
        namespace: Kubernetes namespace being analyzed

    Raises:
        httpx.HTTPError: If the webhook request fails
    """
    console = Console()
    console.print(f"[yellow]Sending report to webhook: {webhook_url}[/yellow]")

    # Encode HTML as base64
    html_bytes = html_content.encode("utf-8")
    html_base64 = base64.b64encode(html_bytes).decode("utf-8")

    payload = {
        "namespace": namespace,
        "html": html_content,
        "html_base64": html_base64,
        "timestamp": datetime.now().isoformat(),
    }

    try:
        with httpx.Client(timeout=30) as client:
            response = client.post(webhook_url, json=payload)
            response.raise_for_status()

        console.print("[green]✓ Report sent successfully to webhook[/green]")
    except httpx.HTTPError as e:
        console.print(f"[red]✗ Failed to send report to webhook: {e}[/red]")
        raise


def print_report(metrics: list[ResourceMetrics], top_n: int = 5) -> None:
    """Print underutilization report.

    Args:
        metrics: List of ResourceMetrics objects
        top_n: Number of top underutilized workloads to show
    """
    console = Console()

    # Sort by underutilization score (descending)
    sorted_metrics = sorted(
        metrics,
        key=lambda m: m.calculate_underutilization_score(),
        reverse=True,
    )

    # Take top N
    top_underutilized = sorted_metrics[:top_n]

    console.print(f"\n[bold red]Top {top_n} Underutilized Workloads[/bold red]\n")

    for idx, metric in enumerate(top_underutilized, 1):
        score = metric.calculate_underutilization_score()
        cpu_stats = metric.get_cpu_stats()
        memory_stats = metric.get_memory_stats()

        console.print(f"[bold cyan]{idx}. {metric.workload}[/bold cyan]")
        console.print(f"   Underutilization Score: [red]{score:.2f}%[/red]\n")

        # CPU Table
        if cpu_stats:
            cpu_table = Table(title="CPU Statistics", show_header=True, header_style="bold magenta")
            cpu_table.add_column("Metric", style="cyan")
            cpu_table.add_column("Value", justify="right", style="green")

            cpu_table.add_row("Min", format_cpu(cpu_stats["min"]))
            cpu_table.add_row("Max", format_cpu(cpu_stats["max"]))
            cpu_table.add_row("Median", format_cpu(cpu_stats["median"]))
            cpu_table.add_row("Mean", format_cpu(cpu_stats["mean"]))
            cpu_table.add_row("P95", format_cpu(cpu_stats["p95"]))
            cpu_table.add_row("P99", format_cpu(cpu_stats["p99"]))

            cpu_request = metric.get_avg_cpu_request()
            cpu_limit = metric.get_avg_cpu_limit()

            if cpu_request:
                cpu_table.add_row("Avg Request", format_cpu(cpu_request))
                utilization = (cpu_stats["p95"] / cpu_request * 100) if cpu_request > 0 else 0
                cpu_table.add_row("P95 vs Request", f"{utilization:.1f}%")

            if cpu_limit:
                cpu_table.add_row("Avg Limit", format_cpu(cpu_limit))

            console.print(cpu_table)

        # Memory Table
        if memory_stats:
            memory_table = Table(title="Memory Statistics", show_header=True, header_style="bold magenta")
            memory_table.add_column("Metric", style="cyan")
            memory_table.add_column("Value", justify="right", style="green")

            memory_table.add_row("Min", format_bytes(memory_stats["min"]))
            memory_table.add_row("Max", format_bytes(memory_stats["max"]))
            memory_table.add_row("Median", format_bytes(memory_stats["median"]))
            memory_table.add_row("Mean", format_bytes(memory_stats["mean"]))
            memory_table.add_row("P95", format_bytes(memory_stats["p95"]))
            memory_table.add_row("P99", format_bytes(memory_stats["p99"]))

            memory_request = metric.get_avg_memory_request()
            memory_limit = metric.get_avg_memory_limit()

            if memory_request:
                memory_table.add_row("Avg Request", format_bytes(memory_request))
                utilization = (memory_stats["p95"] / memory_request * 100) if memory_request > 0 else 0
                memory_table.add_row("P95 vs Request", f"{utilization:.1f}%")

            if memory_limit:
                memory_table.add_row("Avg Limit", format_bytes(memory_limit))

            console.print(memory_table)

        console.print()


def main() -> int:
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="Analyze Kubernetes resource utilization using Prometheus metrics",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    parser.add_argument(
        "--prometheus-url",
        required=True,
        help="Prometheus server URL (e.g., http://prometheus:9090)",
    )
    parser.add_argument(
        "--namespace",
        required=True,
        help="Kubernetes namespace to analyze",
    )
    parser.add_argument(
        "--workload-type",
        default="deployment",
        help="Workload type to analyze (default: deployment)",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=7,
        help="Number of days to analyze (default: 7)",
    )
    parser.add_argument(
        "--step",
        default="5m",
        help="Query resolution step (default: 5m)",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=5,
        help="Number of top underutilized workloads to show (default: 5)",
    )
    parser.add_argument(
        "--min-cpu",
        type=float,
        default=0.1,
        help="Minimum CPU request in cores to consider a workload (default: 0.1 = 100m)",
    )
    parser.add_argument(
        "--min-memory",
        type=float,
        default=104857600,
        help="Minimum memory request in bytes to consider a workload (default: 104857600 = 100Mi)",
    )
    parser.add_argument(
        "--webhook-url",
        type=str,
        help="Webhook URL to send HTML report for email notification (optional)",
    )

    args = parser.parse_args()

    try:
        analyzer = K8sResourceAnalyzer(
            prometheus_url=args.prometheus_url,
            namespace=args.namespace,
            workload_type=args.workload_type,
            min_cpu_threshold=args.min_cpu,
            min_memory_threshold=args.min_memory,
        )

        metrics = analyzer.analyze(days=args.days, step=args.step)

        if not metrics:
            Console().print("[yellow]No workloads found[/yellow]")
            return 0

        # Always print to console
        print_report(metrics, top_n=args.top)

        # Send webhook if URL provided
        if args.webhook_url:
            html_report = generate_html_report(metrics, top_n=args.top, namespace=args.namespace)
            send_webhook(args.webhook_url, html_report, args.namespace)

        return 0

    except Exception as e:
        Console().print(f"[bold red]Error: {e}[/bold red]")
        return 1


if __name__ == "__main__":
    sys.exit(main())
