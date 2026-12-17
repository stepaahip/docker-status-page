# Prometheus metrics

`GET /metrics` exposes the latest snapshot in the Prometheus text format (built by
`frontend/app/metrics.py`, no extra dependency).

| Metric | Meaning |
| --- | --- |
| `docker_status_build_info{version,revision}` | Dashboard version and git commit, value always `1` |
| `docker_status_data_available` | `1` if the collector database has data |
| `docker_status_last_pass_timestamp_seconds`, `docker_status_data_age_seconds` | Freshness of the data (alert if the collector stops) |
| `docker_status_containers{status}` | Number of containers per status |
| `docker_status_containers_needing_attention` | Same rules as the "Needs attention" block |
| `docker_status_container_info{name,id,image,compose_project,compose_service}` | Metadata, value always `1` |
| `docker_status_container_running`, `_needs_attention`, `_oom_killed` | `0`/`1` per container |
| `docker_status_container_health_status{health}` | One series per health state (only containers with a healthcheck) |
| `docker_status_container_cpu_percent`, `_memory_usage_bytes`, `_memory_limit_bytes` | Point-in-time resource usage |
| `docker_status_container_disk_rw_bytes`, `_disk_root_fs_bytes` | Disk usage (if collected) |
| `docker_status_container_network_receive_bytes_total`, `_network_transmit_bytes_total` | Network traffic since the container started (counter, all interfaces; none without an own network stack) |
| `docker_status_container_block_read_bytes_total`, `_block_write_bytes_total` | Block device I/O since the container started (counter) |
| `docker_status_container_pids`, `_pids_limit` | Processes and threads; the limit only for containers that have one |
| `docker_status_container_restart_count`, `_exit_code` | State details |
| `docker_status_container_started_timestamp_seconds`, `_created_timestamp_seconds` | Lifecycle times |
| `docker_status_images`, `_images_unused`, `_images_dangling` | Number of images (all / not used by any container / untagged) |
| `docker_status_images_size_bytes`, `_images_unused_size_bytes`, `_images_dangling_size_bytes` | Sums of image sizes (shared layers counted per image) |
| `docker_status_images_disk_usage_bytes` | Real disk usage of all images, shared layers counted once (`docker system df`) |
| `docker_status_volumes`, `_volumes_unused`, `_volumes_anonymous` | Number of volumes |
| `docker_status_volumes_size_bytes`, `_volumes_unused_size_bytes` | Sums of measured volume sizes |
| `docker_status_volume_size_bytes{name}` | Measured size of each volume |
| `docker_status_networks`, `_networks_unused` | Number of networks (all / no container connected, built-in ones included) |
| `docker_status_compose_projects` | Number of Compose projects |
| `docker_status_compose_project_containers{project}`, `_containers_running{project}` | Containers per Compose project (all / running) |
| `docker_status_disk_usage_measured_timestamp_seconds` | When sizes were last measured |
| `docker_status_container_events_last_hour{action}` | Docker container events in the last hour per action (`create`, `start`, `health_status`, `kill`, `die`, `oom`, `restart`, `destroy`); every action is listed, also with `0` |

- Per-container series use only `name` and a 12-character `id` as labels; Docker labels are not
  exported (cardinality and possible secrets).
- Images and networks are exported as totals only; volumes also get one size series per volume,
  so a growing volume can be alerted on.
- Unknown values (e.g. CPU of a stopped container) are omitted, not reported as `0`.
- Values are as fresh as the last collector pass (every 30 s by default), so a scrape interval of
  30 s is enough.

## Scrape config

Prometheus on the same host (the dashboard listens on `127.0.0.1:8000`):

```yaml
scrape_configs:
  - job_name: docker-status-page
    scrape_interval: 30s
    metrics_path: /metrics             # Prometheus' default, written out for clarity
    static_configs:
      - targets: ["127.0.0.1:8000"]    # host:port only; the path comes from metrics_path
```

- `targets` take only `host:port`; the URL path is set by `metrics_path`, which is `/metrics` by
  default, so the line can be left out.
- `127.0.0.1` works only for Prometheus installed directly on the host (or a container with
  `network_mode: host`). Inside an ordinary container, `127.0.0.1` is the Prometheus container
  itself, and the dashboard is not reachable there while it is published on `127.0.0.1`.

## Alert ideas

| Expression | Meaning |
| --- | --- |
| `docker_status_data_age_seconds > 120` | The collector stopped |
| `docker_status_container_needs_attention == 1` | A container crashed, is unhealthy, OOM-killed or restarting |
| `docker_status_container_health_status{health="unhealthy"} == 1` | A healthcheck fails |
| `docker_status_compose_project_containers_running < docker_status_compose_project_containers` | A stack is not fully up |
| `docker_status_container_events_last_hour{action="oom"} > 0` | Something was killed by the OOM killer in the last hour |
| `docker_status_container_events_last_hour{action="die"} > 10` | Containers keep crashing or restarting |
| `docker_status_images_unused_size_bytes > 20e9` | Time to prune images |
| `delta(docker_status_volume_size_bytes[1d]) > 5e9` | A volume grows fast |
| `rate(docker_status_container_network_transmit_bytes_total[5m]) > 10e6` | A container sends more than 10 MB/s |
| `docker_status_container_pids / docker_status_container_pids_limit > 0.9` | A container is close to its PIDs limit |
