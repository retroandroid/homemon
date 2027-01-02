import json
import subprocess

import pytest

from homemon.agent import workloads
from homemon.agent.workloads import WorkloadSettings, collect_workloads
from homemon.shared.schema import Sample


@pytest.fixture
def sample():
    return Sample(boot_id="test", uptime_s=1, specs={}, readings={}, interfaces=[])


def test_providers_are_opt_in(monkeypatch, sample):
    def unexpected(_):
        pytest.fail("an unconfigured provider was queried")

    monkeypatch.setattr(workloads.shutil, "which", unexpected)
    collect_workloads(sample, WorkloadSettings())
    assert not sample.specs and not sample.readings


def test_docker_lists_running_and_stopped_with_individual_counters(monkeypatch, sample):
    running = "a" * 64
    stopped = "b" * 64
    calls = []

    def query(executable, *args):
        assert executable == "/fixture/docker"
        calls.append(args)
        if args[0] == "ps":
            assert "--all" in args
            return "\n".join(
                json.dumps(row)
                for row in [
                    {"ID": stopped, "Names": "old-db", "State": "exited"},
                    {
                        "ID": running,
                        "Names": "web",
                        "State": "running",
                        "Image": "nginx",
                    },
                    {"ID": "--host=something", "State": "running"},
                ]
            )
        assert args[0] == "stats" and "--no-stream" in args and args[-1] == running
        assert stopped not in args
        return json.dumps(
            {
                "ID": running,
                "CPUPerc": "102.3%",
                "MemUsage": "3 MiB / 1GiB",
                "NetIO": "1.5KB / 20B",
                "BlockIO": "2MB / 0B",
            }
        )

    monkeypatch.setattr(workloads.shutil, "which", lambda name: f"/fixture/{name}")
    monkeypatch.setattr(workloads, "run_query", query)
    collect_workloads(sample, WorkloadSettings(docker=True))
    active = f"docker.{running}."
    assert sample.specs[active + "name"] == "web"
    assert sample.specs[active + "description"] == "nginx"
    assert sample.readings[active + "cpu"].value == pytest.approx(102.3)
    assert sample.readings[active + "ram"].value == 3 * 1024**2
    assert sample.readings[active + "ram_limit"].value == 1024**3
    assert sample.readings[active + "rx_total"].value == 1500
    assert sample.readings[active + "tx_total"].value == 20
    assert sample.readings[active + "read_total"].value == 2_000_000
    assert sample.readings[active + "write_total"].value == 0
    offline = sample.readings[f"docker.{stopped}.cpu"]
    assert offline.value is None and offline.reason
    assert len(calls) == 2


POD_UID = "04a82fb3-f1f8-4553-93c2-eb1027d63045"
POD_PREFIX = f"pod.{POD_UID}."


@pytest.mark.parametrize(
    "metric_time, metrics_available",
    [
        ("2027-01-01T01:00:03Z", True),
        ("2027-01-01T00:59:00Z", False),
        (None, False),
    ],
)
def test_namespace_scoped_kubernetes_metrics(
    monkeypatch, sample, metric_time, metrics_available
):
    def query(executable, *args):
        assert executable == "/fixture/kubectl"
        assert args[:4] == (
            "--context=home-cluster",
            "--namespace=media",
            "--request-timeout=4s",
            "get",
        )
        if args[4] == "pods":
            return json.dumps(
                {
                    "items": [
                        {
                            "metadata": {
                                "uid": POD_UID,
                                "name": "plex-0",
                                "namespace": "media",
                                "creationTimestamp": "2027-01-01T01:00:00Z",
                            },
                            "status": {
                                "phase": "Running",
                                "containerStatuses": [
                                    {"ready": True, "restartCount": 1},
                                    {"ready": False, "restartCount": 2},
                                ],
                            },
                        }
                    ]
                }
            )
        assert args[4] == "pods.metrics.k8s.io"
        if metric_time is None:
            raise subprocess.CalledProcessError(1, "kubectl")
        return json.dumps(
            {
                "items": [
                    {
                        "metadata": {"name": "plex-0", "namespace": "media"},
                        "timestamp": metric_time,
                        "containers": [
                            {"usage": {"cpu": "75m", "memory": "130Mi"}},
                            {"usage": {"cpu": "28000000n", "memory": "10Mi"}},
                        ],
                    }
                ]
            }
        )

    monkeypatch.setattr(workloads.shutil, "which", lambda name: f"/fixture/{name}")
    monkeypatch.setattr(workloads, "run_query", query)
    collect_workloads(
        sample, WorkloadSettings(kube_context="home-cluster", kube_namespace="media")
    )
    assert sample.specs[POD_PREFIX + "name"] == "plex-0"
    assert sample.readings[POD_PREFIX + "ready"].value == 1
    assert sample.readings[POD_PREFIX + "restarts"].value == 3
    cpu = sample.readings[POD_PREFIX + "cpu"]
    memory = sample.readings[POD_PREFIX + "memory"]
    if metrics_available:
        assert cpu.unit == "mCPU" and cpu.value == pytest.approx(103)
        assert memory.value == 140 * 1024**2
    else:
        assert cpu.value is None and cpu.reason
        assert memory.value is None and memory.reason


def test_query_failure_is_isolated_and_does_not_leak_credentials(monkeypatch, sample):
    monkeypatch.setattr(workloads.shutil, "which", lambda name: name)

    def query(executable, *_):
        if executable == "docker":
            raise subprocess.TimeoutExpired("docker", 1, stderr=b"secret")
        return '{"items": []}'

    monkeypatch.setattr(workloads, "run_query", query)
    collect_workloads(sample, WorkloadSettings(docker=True, kube_context="local"))
    assert "monitor.docker" in sample.specs
    assert "monitor.kubernetes" not in sample.specs
    assert "secret" not in sample.model_dump_json()


def test_limit_bounds_workload_sample(monkeypatch, sample):
    rows = [
        json.dumps({"ID": f"{index:064x}", "State": "exited", "Names": f"task-{index}"})
        for index in range(workloads.MAX_WORKLOADS + 5)
    ]
    monkeypatch.setattr(workloads.shutil, "which", lambda name: name)
    monkeypatch.setattr(workloads, "run_query", lambda *_: "\n".join(rows))
    collect_workloads(sample, WorkloadSettings(docker=True))
    assert (
        sum(name.endswith(".name") for name in sample.specs) == workloads.MAX_WORKLOADS
    )
    assert "Showing 64 of 69" in sample.specs["monitor.docker"]
    assert len(sample.model_dump_json()) < 1_048_576


@pytest.mark.parametrize(
    "endpoint",
    [
        "unix:///var/run/docker.sock",
        "npipe:////./pipe/dockerDesktopLinuxEngine",
        "ssh://host",
        "tcp://localhost:2375",
    ],
)
def test_automatic_docker_queries_only_local_sockets(monkeypatch, sample, endpoint):
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.setattr(workloads, "docker_executable", lambda: "/fixture/docker")
    calls = []

    def query(*args):
        calls.append(args)
        return json.dumps(endpoint) if args[1] == "context" else ""

    monkeypatch.setattr(workloads, "run_query", query)
    collect_workloads(sample, WorkloadSettings(docker="auto"))
    if endpoint.startswith(("unix:", "npipe:")):
        assert calls[1][1:4] == ("--host", endpoint, "ps")
        assert "no containers" in sample.specs["monitor.docker"]
    else:
        assert len(calls) == 1
        assert "remote" in sample.specs["monitor.docker"]
