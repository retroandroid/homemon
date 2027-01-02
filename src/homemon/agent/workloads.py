"""Optional, read-only collection from the user's Docker and Kubernetes clients."""

import json
import math
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from homemon.shared.schema import Reading, Sample

MAX_WORKLOADS = 64
DOCKER = "Docker stats"
KUBERNETES = "Kubernetes Metrics API"
DOCKER_BYTES = {
    prefix + "B": float(base**power)
    for base, prefixes in [
        (1000, ("", "k", "M", "G", "T", "P", "E")),
        (1024, ("", "Ki", "Mi", "Gi", "Ti", "Pi", "Ei")),
    ]
    for power, prefix in enumerate(prefixes)
}
DOCKER_BYTES["KB"] = DOCKER_BYTES["kB"]
KUBE_QUANTITIES = {
    "": 1.0,
    "n": 1e-9,
    "u": 1e-6,
    "m": 1e-3,
    "k": 1e3,
    **{
        prefix: float(1000**power)
        for power, prefix in enumerate(("M", "G", "T", "P", "E"), 2)
    },
    **{
        prefix: float(1024**power)
        for power, prefix in enumerate(("Ki", "Mi", "Gi", "Ti", "Pi", "Ei"), 1)
    },
}


@dataclass(frozen=True)
class WorkloadSettings:
    docker: bool | str = False
    kube_context: str = ""
    kube_namespace: str = "default"

    def __post_init__(self) -> None:
        if (type(self.docker) is not bool and self.docker != "auto") or not isinstance(
            self.kube_context, str
        ):
            raise ValueError("Invalid Docker or Kubernetes settings.")
        if len(self.kube_context) > 250 or any(
            not char.isprintable() for char in self.kube_context
        ):
            raise ValueError("Enter a valid Kubernetes context name.")
        if not isinstance(self.kube_namespace, str) or not re.fullmatch(
            r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", self.kube_namespace
        ):
            raise ValueError("Enter a valid Kubernetes namespace.")

    @classmethod
    def from_environment(cls, *, desktop: bool = False) -> "WorkloadSettings":
        docker = os.environ.get("HOMEMON_MONITOR_DOCKER")
        return cls(
            docker=("auto" if desktop else False)
            if docker is None
            else docker.lower() in {"1", "true"},
            kube_context=os.environ.get("HOMEMON_KUBE_CONTEXT", "").strip(),
            kube_namespace=os.environ.get("HOMEMON_KUBE_NAMESPACE", "default").strip(),
        )


def run_query(executable: str, *arguments: str) -> str:
    env = os.environ.copy()
    if original := env.pop("LD_LIBRARY_PATH_ORIG", None):
        env["LD_LIBRARY_PATH"] = original
    else:
        env.pop("LD_LIBRARY_PATH", None)
    env["LC_ALL"] = "C"
    return subprocess.run(
        [executable, *arguments],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        encoding="utf-8",
        errors="replace",
        check=True,
        timeout=6,
        env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stdout


def quantity(raw: object, scales: dict[str, float]) -> float | None:
    if not isinstance(raw, str) or len(raw) > 64:
        return None
    match = re.fullmatch(
        r"\s*(\+?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([A-Za-z%]*)\s*", raw
    )
    if not match or match[2] not in scales:
        return None
    value = float(match[1]) * scales[match[2]]
    return value if math.isfinite(value) else None


def object_value(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def object_list(value: object) -> list[dict[str, Any]]:
    return (
        [item for item in value if isinstance(item, dict)]
        if isinstance(value, list)
        else []
    )


def add_reading(
    sample: Sample,
    prefix: str,
    field: str,
    unit: str,
    value: float | None,
    source: str,
    reason: str,
) -> None:
    sample.readings[prefix + field] = Reading(
        value=value,
        unit=unit,
        source=source,
        reason=reason if value is None else None,
        scope="container" if source == DOCKER else "pod",
    )


def docker_rows(text: str) -> list[dict[str, Any]]:
    return [
        row
        for line in text.splitlines()
        if line.strip()
        if (row := object_value(json.loads(line)))
    ]


def docker_pair(row: dict[str, Any], key: str) -> tuple[float | None, float | None]:
    text = row.get(key)
    if not isinstance(text, str):
        return None, None
    first, separator, second = text.partition("/")
    if not separator:
        return None, None
    return quantity(first, DOCKER_BYTES), quantity(second, DOCKER_BYTES)


def docker_collect(sample: Sample, executable: str, endpoint: str = "") -> None:
    options = ("--host", endpoint) if endpoint else ()
    rows = docker_rows(
        run_query(
            executable, *options, "ps", "--all", "--no-trunc", "--format", "{{json .}}"
        )
    )
    candidates = [
        row
        for row in rows
        if isinstance(row.get("ID"), str)
        and re.fullmatch(r"[0-9a-f]{12,64}", row["ID"])
    ]
    candidates.sort(
        key=lambda row: (row.get("State") != "running", str(row.get("Names")))
    )
    if not candidates:
        sample.specs["monitor.docker"] = (
            "Docker is connected. This engine has no containers."
        )
    running = [
        row["ID"] for row in candidates[:MAX_WORKLOADS] if row.get("State") == "running"
    ]
    telemetry = {}
    if running:
        try:
            rows_with_stats = docker_rows(
                run_query(
                    executable,
                    *options,
                    "stats",
                    "--no-stream",
                    "--no-trunc",
                    "--format",
                    "{{json .}}",
                    *running,
                )
            )
            telemetry = {
                row["ID"]: row
                for row in rows_with_stats
                if isinstance(row.get("ID"), str)
            }
        except (OSError, subprocess.SubprocessError, ValueError):
            sample.specs["monitor.docker"] = (
                "Docker inventory is available. Statistics could not be read."
            )

    for row in candidates[:MAX_WORKLOADS]:
        prefix = f"docker.{row['ID']}."
        state = str(row.get("State") or "Unknown")[:32]
        sample.specs.update(
            {
                prefix + "name": str(row.get("Names") or row["ID"][:12])[:160],
                prefix + "state": state,
                prefix + "description": str(row.get("Image") or "")[:200],
            }
        )
        stats = telemetry.get(row["ID"], {})
        used, limit = docker_pair(stats, "MemUsage")
        rx, tx = docker_pair(stats, "NetIO")
        read, write = docker_pair(stats, "BlockIO")
        reason = (
            "Docker did not report this counter."
            if state == "running"
            else "Container is not running."
        )
        for field, unit, value in (
            ("cpu", "%", quantity(stats.get("CPUPerc"), {"%": 1.0})),
            ("ram", "bytes", used),
            ("ram_limit", "bytes", limit),
            ("rx_total", "bytes", rx),
            ("tx_total", "bytes", tx),
            ("read_total", "bytes", read),
            ("write_total", "bytes", write),
        ):
            add_reading(sample, prefix, field, unit, value, DOCKER, reason)
    if len(candidates) > MAX_WORKLOADS:
        sample.specs["monitor.docker"] = (
            f"Showing {MAX_WORKLOADS} of {len(candidates)} Docker containers."
        )


def timestamp(value: object) -> datetime | None:
    if isinstance(value, str) and len(value) <= 40:
        try:
            result = datetime.fromisoformat(value)
            return result if result.tzinfo else None
        except ValueError:
            pass
    return None


def pod_usage(metrics: dict[str, Any], creation: object, field: str) -> float | None:
    created_at = timestamp(creation)
    measured_at = timestamp(metrics.get("timestamp"))
    if created_at and (not measured_at or measured_at < created_at):
        return None  # A previous pod may have used the same name.
    containers = object_list(metrics.get("containers"))
    if not containers:
        return None
    total = 0.0
    for container in containers:
        value = quantity(
            object_value(container.get("usage")).get(field), KUBE_QUANTITIES
        )
        if value is None:
            return None
        total += value
    return total if math.isfinite(total) else None


def kube_collect(sample: Sample, executable: str, settings: WorkloadSettings) -> None:
    common = (
        f"--context={settings.kube_context}",
        f"--namespace={settings.kube_namespace}",
        "--request-timeout=4s",
    )
    inventory = object_value(
        json.loads(run_query(executable, *common, "get", "pods", "-o", "json"))
    )
    pods = object_list(inventory.get("items"))
    metrics = {}
    if pods:
        try:
            response = object_value(
                json.loads(
                    run_query(
                        executable, *common, "get", "pods.metrics.k8s.io", "-o", "json"
                    )
                )
            )
            for item in object_list(response.get("items")):
                meta = object_value(item.get("metadata"))
                name = meta.get("name")
                if meta.get("namespace") == settings.kube_namespace and isinstance(
                    name, str
                ):
                    metrics[name] = item
        except (OSError, subprocess.SubprocessError, ValueError):
            sample.specs["monitor.kubernetes"] = (
                "Pod inventory is available. Check Metrics Server and access to pods.metrics.k8s.io."
            )
    pods.sort(key=lambda pod: str(object_value(pod.get("metadata")).get("name", "")))
    for pod in pods[:MAX_WORKLOADS]:
        meta = object_value(pod.get("metadata"))
        name, uid = meta.get("name"), meta.get("uid")
        if (
            meta.get("namespace") != settings.kube_namespace
            or not isinstance(name, str)
            or not isinstance(uid, str)
        ):
            continue
        try:
            prefix = f"pod.{UUID(uid)}."
        except ValueError:
            continue
        status = object_value(pod.get("status"))
        sample.specs.update(
            {
                prefix + "name": name[:253],
                prefix
                + "description": f"{settings.kube_context} · {settings.kube_namespace}",
                prefix + "state": str(status.get("phase") or "Unknown")[:32],
            }
        )
        containers = object_list(status.get("containerStatuses"))
        restarts = sum(
            count
            for item in containers
            if type(count := item.get("restartCount")) is int and 0 <= count <= 2**31
        )
        add_reading(
            sample,
            prefix,
            "ready",
            "containers",
            sum(item.get("ready") is True for item in containers),
            "Kubernetes pod status",
            "",
        )
        add_reading(
            sample,
            prefix,
            "restarts",
            "restarts",
            restarts,
            "Kubernetes pod status",
            "",
        )
        for field, unit, scale in (("cpu", "mCPU", 1_000), ("memory", "bytes", 1)):
            value = pod_usage(
                metrics.get(name, {}), meta.get("creationTimestamp"), field
            )
            add_reading(
                sample,
                prefix,
                field,
                unit,
                value * scale
                if value is not None and math.isfinite(value * scale)
                else None,
                KUBERNETES,
                "No current Metrics Server reading for this pod.",
            )
    if len(pods) > MAX_WORKLOADS:
        sample.specs["monitor.kubernetes.limit"] = (
            f"Showing {MAX_WORKLOADS} of {len(pods)} Kubernetes pods."
        )


def docker_executable() -> str | None:
    executable = shutil.which("docker")
    if executable or os.name != "nt":
        return executable
    for variable, installation in (
        ("ProgramFiles", "Docker/Docker"),
        ("LOCALAPPDATA", "Programs/DockerDesktop"),
    ):
        if directory := os.environ.get(variable):
            candidate = Path(directory) / installation / "resources/bin/docker.exe"
            if candidate.is_file():
                return str(candidate)
    return None


def local_docker_endpoint(executable: str) -> str:
    endpoint = (
        "" if os.environ.get("DOCKER_CONTEXT") else os.environ.get("DOCKER_HOST", "")
    )
    if not endpoint:
        endpoint = json.loads(
            run_query(
                executable,
                "context",
                "inspect",
                "--format",
                "{{json .Endpoints.docker.Host}}",
            )
        )
    if isinstance(endpoint, str) and endpoint.startswith(
        ("unix:///", "npipe:////./pipe/")
    ):
        return endpoint
    return ""


def collect_workloads(sample: Sample, settings: WorkloadSettings) -> None:
    if settings.docker:
        try:
            if executable := docker_executable():
                if settings.docker == "auto":
                    if endpoint := local_docker_endpoint(executable):
                        docker_collect(sample, executable, endpoint)
                    else:
                        sample.specs["monitor.docker"] = (
                            "The active Docker context is remote. Select Active Docker context in Workloads to monitor it."
                        )
                else:
                    docker_collect(sample, executable)
            else:
                sample.specs["monitor.docker"] = (
                    "Docker CLI was not found on this computer."
                )
        except (OSError, subprocess.SubprocessError, ValueError):
            sample.specs["monitor.docker"] = (
                "Docker is unavailable. Start Docker on this computer and check engine access."
            )
    if settings.kube_context:
        try:
            if executable := shutil.which("kubectl"):
                kube_collect(sample, executable, settings)
            else:
                sample.specs["monitor.kubernetes"] = "kubectl was not found."
        except (OSError, subprocess.SubprocessError, ValueError):
            sample.specs["monitor.kubernetes"] = (
                "Pods could not be listed in the selected Kubernetes context and namespace."
            )
