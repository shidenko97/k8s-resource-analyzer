# Kubernetes Resource Utilization Analyzer

A standalone Python tool that analyzes Kubernetes workload resource utilization using Prometheus metrics. It identifies underutilized deployments and provides detailed statistical analysis for both CPU and memory usage, with optional email notifications via webhook.

## Features

- **Prometheus Integration**: Queries historical resource usage data (CPU and memory)
- **Per-Pod Metrics**: Calculates average resource usage per pod (not total across all pods)
- **Statistical Analysis**: Provides p95, p99, min, max, median, mean for CPU and memory
- **Smart Filtering**: Excludes small workloads below configurable thresholds (default: 100m CPU, 100Mi memory)
- **Underutilization Scoring**: Ranks workloads by resource waste (100% = completely unused)
- **Multiple Output Formats**:
  - Beautiful CLI output with colored tables (Rich library)
  - Compact HTML email report with color-coded metrics
  - Webhook integration for automated email delivery
- **Kubernetes Native**: Ready for CronJob deployment with RBAC configuration
- **Configurable**: Adjustable time ranges, query resolution, and analysis parameters

## Prerequisites

- Python 3.12+
- Access to a Prometheus server with Kubernetes metrics
- Required Prometheus metrics:
  - `node_namespace_pod_container:container_cpu_usage_seconds_total:sum_irate`
  - `container_memory_working_set_bytes`
  - `kube_pod_container_resource_requests`
  - `kube_pod_container_resource_limits`
  - `namespace_workload_pod:kube_pod_owner:relabel`

## Installation

### Local Installation

```bash
# Install dependencies
pip install -r requirements.txt

# Make script executable
chmod +x k8s_resource_analyzer.py
```

### Docker Build

```bash
# Build the Docker image
docker build -f Dockerfile -t your-registry/k8s-resource-analyzer:latest .

# Push to your registry
docker push your-registry/k8s-resource-analyzer:latest
```

## Usage

### Command Line

```bash
python k8s_resource_analyzer.py \
  --prometheus-url http://prometheus:9090 \
  --namespace default \
  --workload-type deployment \
  --days 7 \
  --step 5m \
  --top 5 \
  --min-cpu 0.1 \
  --min-memory 104857600 \
  --webhook-url https://your-webhook.com/send-email
```

### Command Line Arguments

| Argument | Required | Default | Description |
|----------|----------|---------|-------------|
| `--prometheus-url` | Yes | - | Prometheus server URL (e.g., `http://prometheus:9090`) |
| `--namespace` | Yes | - | Kubernetes namespace to analyze |
| `--workload-type` | No | `deployment` | Workload type (deployment, statefulset, daemonset, etc.) |
| `--days` | No | `7` | Number of days to analyze (looking back from now) |
| `--step` | No | `5m` | Query resolution step (e.g., `1m`, `5m`, `15m`, `1h`) |
| `--top` | No | `5` | Number of top underutilized workloads to display |
| `--min-cpu` | No | `0.1` | Minimum CPU request in cores to analyze (filters out tiny workloads) |
| `--min-memory` | No | `104857600` | Minimum memory request in bytes to analyze (100Mi default) |
| `--webhook-url` | No | - | Webhook URL for HTML email reports (optional) |

### Docker Run

```bash
docker run --rm \
  your-registry/k8s-resource-analyzer:latest \
  --prometheus-url http://prometheus:9090 \
  --namespace default \
  --days 7 \
  --top 20 \
  --webhook-url https://your-webhook.com/send-email
```

## Kubernetes Deployment

### Deploy as CronJob

The included manifest deploys the analyzer as a weekly CronJob (every Monday at 9:00 AM UTC).

1. **Update the manifest** (`k8s-resource-analyzer-cronjob.yaml`):
   - Replace `your-registry/k8s-resource-analyzer:latest` with your image
   - Update Prometheus URL
   - Set correct cluster name and namespace
   - Adjust schedule if needed (cron format)

2. **Deploy to cluster**:
```bash
kubectl apply -f k8s-resource-analyzer-cronjob.yaml
```

3. **Verify deployment**:
```bash
# Check CronJob status
kubectl get cronjob k8s-resource-analyzer

# View job history
kubectl get jobs --selector=app=k8s-resource-analyzer

# Check logs from latest run
kubectl logs -l app=k8s-resource-analyzer --tail=100
```

4. **Manual trigger** (for testing):
```bash
kubectl create job --from=cronjob/k8s-resource-analyzer manual-test-1
```

### Configuration Options

Edit the CronJob manifest to customize:

- **Schedule**: Change `spec.schedule` (uses cron format)
  - Weekly: `"0 9 * * 1"` (Monday 9 AM)
  - Daily: `"0 9 * * *"` (Every day 9 AM)
  - Bi-weekly: `"0 9 * * 1/2"` (Every other Monday)

- **Namespace**: Change `metadata.namespace` to deploy in different namespace

- **Resources**: Adjust CPU/memory requests and limits based on your cluster size:
  ```yaml
  resources:
    requests:
      cpu: 100m
      memory: 256Mi
    limits:
      cpu: 500m
      memory: 512Mi
  ```

- **Arguments**: Modify script arguments in `spec.jobTemplate.spec.template.spec.containers[0].args`

## Understanding the Output

### Underutilization Score

The script calculates an underutilization score (0-100) for each workload:
- **Higher score = more underutilized** (resources are wasted)
- Score is based on: `100 - average(cpu_utilization%, memory_utilization%)`
- Uses p95 values to avoid being skewed by temporary spikes
- Workloads are ranked by this score

### Statistics Explained

- **Min/Max**: Lowest and highest observed values
- **Median**: Middle value (50th percentile)
- **Mean**: Average value across the time range
- **P95**: 95th percentile (only 5% of values are higher)
- **P99**: 99th percentile (only 1% of values are higher)

### Example Output

```
Top 5 Underutilized Workloads

1. my-service
   Underutilization Score: 72.45%

   CPU Statistics
   ┌─────────────┬──────────────┐
   │ Metric      │        Value │
   ├─────────────┼──────────────┤
   │ Min         │  0.005 cores │
   │ Max         │  0.120 cores │
   │ Median      │  0.045 cores │
   │ Mean        │  0.048 cores │
   │ P95         │  0.089 cores │
   │ P99         │  0.105 cores │
   │ Avg Request │  0.500 cores │
   │ P95 vs Req  │       17.8%  │
   └─────────────┴──────────────┘

   Memory Statistics
   ┌─────────────┬──────────────┐
   │ Metric      │        Value │
   ├─────────────┼──────────────┤
   │ Min         │   45.21 MiB  │
   │ Max         │  156.89 MiB  │
   │ Median      │   98.45 MiB  │
   │ Mean        │  102.33 MiB  │
   │ P95         │  142.11 MiB  │
   │ P99         │  151.23 MiB  │
   │ Avg Request │  512.00 MiB  │
   │ P95 vs Req  │       27.8%  │
   └─────────────┴──────────────┘
```

In this example, `my-service` is only using ~18% of its CPU request and ~28% of its memory request at p95, indicating significant overprovisioning.

### HTML Email Report

When using `--webhook-url`, the script generates a compact HTML table report perfect for emails:

**Features:**
- Single table showing all workloads (easily displays 20-30+ resources)
- Color-coded metrics:
  - **Red**: < 50% utilization (high waste)
  - **Orange**: 50-70% utilization (moderate waste)
  - **Green**: > 70% utilization (good)
- Columns: Workload, Score, CPU P95, CPU Request, CPU Usage %, Memory P95, Memory Request, Memory Usage %
- Compact design optimized for email clients

**Webhook Payload:**
```json
{
  "namespace": "production",
  "html": "<!DOCTYPE html>...",
  "html_base64": "PCFET0NUWVBFIGh0bWw+...",
  "timestamp": "2026-01-30T10:00:00.123456"
}
```

Your webhook endpoint should:
1. Receive POST request with JSON payload
2. Extract `html` or `html_base64` field
3. Send email with HTML content
4. Return 200 status on success

**Example webhook implementation:**
```python
import base64
from email.mime.text import MIMEText

# Decode HTML
html = base64.b64decode(payload["html_base64"]).decode("utf-8")

# Send email
msg = MIMEText(html, "html")
msg["Subject"] = f"K8s Resource Report - {payload['namespace']}"
msg["From"] = "alerts@example.com"
msg["To"] = "team@example.com"
# ... send via SMTP
```

## Filtering and Thresholds

The script automatically filters out small workloads to focus on meaningful optimizations:

- **Default CPU Threshold**: 100m (0.1 cores)
- **Default Memory Threshold**: 100Mi (104857600 bytes)

**Why filter small workloads?**
- Optimizing a 50m CPU workload saves minimal resources
- Focus on high-impact optimizations (500m+ CPU, 512Mi+ memory)
- Reduces noise in reports

**Customize thresholds:**
```bash
# Only analyze workloads with 250m+ CPU and 256Mi+ memory
python k8s_resource_analyzer.py \
  --prometheus-url http://prometheus:9090 \
  --namespace default \
  --min-cpu 0.25 \
  --min-memory 268435456
```

## Per-Pod Metrics

**Important:** The script calculates **average per-pod** metrics, not total across all pods.

**Example:**
- Deployment with 3 replicas
- Pod 1: 0.2 cores, Pod 2: 0.25 cores, Pod 3: 0.15 cores
- **Reported**: 0.2 cores (average per pod)
- **NOT**: 0.6 cores (sum of all pods)

This gives you the actual resource usage per replica, making it easy to right-size your deployment specs.

## Troubleshooting

### "No workloads found"

**Possible causes:**
1. Incorrect cluster or namespace name
2. No workloads of specified type in namespace
3. Prometheus missing required metrics
4. Time range too short or no data available

**Solution:** Verify your parameters and check Prometheus directly:
```bash
# Test query in Prometheus UI
sum(node_namespace_pod_container:container_cpu_usage_seconds_total:sum_irate{cluster="production", namespace="default"}) by (workload)
```

### "Query timeout" or slow performance

**Possible causes:**
1. Time range too large (e.g., 30+ days)
2. Step resolution too fine (e.g., `1m` over 7 days)
3. Prometheus server under heavy load

**Solutions:**
- Reduce `--days` (try 3-5 days instead of 7)
- Increase `--step` (use `15m` or `30m` instead of `5m`)
- Increase timeout in script if needed (modify `PrometheusClient` constructor)

### Permission errors in Kubernetes

**Cause:** ServiceAccount lacks required permissions

**Solution:** Verify RBAC resources were created:
```bash
kubectl get serviceaccount k8s-resource-analyzer
kubectl get clusterrole k8s-resource-analyzer
kubectl get clusterrolebinding k8s-resource-analyzer
```

### Missing metrics in Prometheus

**Required exporters:**
- `kube-state-metrics` - for resource requests/limits
- Node exporter or cAdvisor - for actual usage metrics
- Recording rules for `namespace_workload_pod:kube_pod_owner:relabel`

Check if metrics are available:
```bash
# Check in Prometheus UI or via API
curl 'http://prometheus:9090/api/v1/label/__name__/values' | grep -E 'kube_pod_container_resource|container_cpu_usage|container_memory_working'
```

## Customization

### Modify Underutilization Algorithm

Edit the `calculate_underutilization_score()` method in `ResourceMetrics` class to adjust scoring logic:

```python
def calculate_underutilization_score(self) -> float:
    # Current: uses p95 utilization vs requests
    # Alternative: use mean instead of p95
    # Alternative: weight CPU and memory differently
    # Alternative: consider limits instead of requests
    ...
```

### Add Additional Metrics

To track more metrics (e.g., network I/O, disk usage):

1. Add new query template in `K8sResourceAnalyzer`
2. Add storage fields in `ResourceMetrics`
3. Update `analyze()` method to fetch new metrics
4. Update `print_report()` to display them

### Export to Different Formats

Modify `print_report()` to support JSON, CSV, or send to external systems:

```python
import json

def export_json(metrics: list[ResourceMetrics], filename: str) -> None:
    data = []
    for m in metrics:
        data.append({
            "workload": m.workload,
            "score": m.calculate_underutilization_score(),
            "cpu_stats": m.get_cpu_stats(),
            "memory_stats": m.get_memory_stats(),
        })

    with open(filename, 'w') as f:
        json.dump(data, f, indent=2)
```

## Monitoring and Alerts

### Capture Output in Kubernetes

To save reports, modify the CronJob to use a persistent volume or send output to external storage:

```yaml
# Add volume mount
volumeMounts:
  - name: reports
    mountPath: /reports

# Run with output redirection
command: ["/bin/sh", "-c"]
args:
  - |
    python k8s_resource_analyzer.py \
      --prometheus-url http://prometheus:9090 \
      --cluster production \
      --namespace default \
      > /reports/report-$(date +%Y%m%d).txt
```

### Send Alerts

Add notification logic to the script (e.g., Slack, email) when underutilization exceeds threshold:

```python
def send_slack_alert(metrics: list[ResourceMetrics], webhook_url: str) -> None:
    high_waste = [m for m in metrics if m.calculate_underutilization_score() > 70]
    if high_waste:
        # Send Slack message with details
        ...
```

## License

This script is provided as-is for internal use.

## Contributing

For issues or feature requests, contact your platform team or submit a pull request.