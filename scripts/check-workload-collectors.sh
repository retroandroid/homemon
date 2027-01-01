#!/usr/bin/env bash
set -euo pipefail

export KUBECONFIG
KUBECONFIG=$(mktemp)
cluster=homemon-workloads
container=homemon-workload-smoke
image=alpine:3.22

cleanup() {
    kind delete cluster --name "$cluster" || true
    docker rm --force "$container" >/dev/null 2>&1 || true
    rm -f "$KUBECONFIG"
}
trap cleanup EXIT

docker run --detach --name "$container" "$image" sleep 600
kind create cluster --name "$cluster" --wait 120s
kind load docker-image "$image" --name "$cluster"
kubectl create namespace homemon-smoke
kubectl --namespace homemon-smoke run fixture --image="$image"     --image-pull-policy=IfNotPresent --restart=Never --command -- sleep 600
kubectl --namespace homemon-smoke wait --for=condition=Ready pod/fixture --timeout=90s
kubectl --namespace homemon-smoke create serviceaccount observer
kubectl --namespace homemon-smoke create role observer --verb=list --resource=pods
kubectl --namespace homemon-smoke create rolebinding observer --role=observer --serviceaccount=homemon-smoke:observer
observer_token=$(kubectl --namespace homemon-smoke create token observer)
printf '::add-mask::%s\n' "$observer_token"
kubectl config set-credentials homemon-observer --token="$observer_token"
kubectl config set-context homemon-observer --cluster="kind-$cluster" --user=homemon-observer

uv run --locked python - <<'PY'
from homemon.agent.workloads import WorkloadSettings, collect_workloads
from homemon.shared.schema import Sample

sample = Sample(boot_id="workload-ci", uptime_s=1, specs={}, readings={}, interfaces=[])
collect_workloads(sample, WorkloadSettings(
    docker=True,
    kube_context="homemon-observer",
    kube_namespace="homemon-smoke",
))
container = next(key.removesuffix("name") for key, value in sample.specs.items()
                 if key.startswith("docker.") and key.endswith(".name") and value == "homemon-workload-smoke")
assert sample.specs[container + "state"] == "running"
assert sample.readings[container + "cpu"].value is not None
assert sample.readings[container + "ram"].value > 0
for metric in ("rx_total", "tx_total", "read_total", "write_total"):
    assert sample.readings[container + metric].value is not None, metric

pod = next(key.removesuffix("name") for key, value in sample.specs.items()
           if key.startswith("pod.") and key.endswith(".name") and value == "fixture")
assert sample.specs[pod + "state"] == "Running"
assert sample.readings[pod + "ready"].value == 1
assert sample.readings[pod + "restarts"].value == 0
# This disposable cluster has no Metrics Server.
for metric in ("cpu", "memory"):
    reading = sample.readings[pod + metric]
    assert reading.value is None and reading.reason
print("Live Docker metrics and namespace-scoped Kubernetes inventory verified.")
PY
