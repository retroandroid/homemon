#!/usr/bin/env bash
set -euo pipefail

work=$(mktemp -d)
export KUBECONFIG="$work/kubeconfig"
cluster=homemon-workloads
namespace=homemon-smoke
image=python:3.12-alpine

cleanup() {
    if [[ -f $KUBECONFIG ]]; then
        kind delete cluster --name "$cluster" || true
    fi
    docker rm --force docker-small docker-large >/dev/null 2>&1 || true
    rm -rf "$work"
}
trap cleanup EXIT

# Allocate and touch different amounts of memory, then keep both workloads busy.
load=$(cat <<'PY'
import sys, time
buffer = bytearray(b"x") * (int(sys.argv[1]) * 1024**2)
while True:
    deadline = time.monotonic() + 0.05
    while time.monotonic() < deadline:
        sum(buffer[:4096])
    time.sleep(0.15)
PY
)
docker run --detach --name docker-small "$image" python -c "$load" 24
docker run --detach --name docker-large "$image" python -c "$load" 88

kind create cluster --name "$cluster" --wait 120s
node="$cluster-control-plane"
node_ip=$(kubectl get node "$node" -o json | jq -er '.status.addresses[] | select(.type == "InternalIP") | .address')

# Give the disposable kubelet a stable certificate signed by its cluster CA.
docker cp "$node:/etc/kubernetes/pki/ca.crt" "$work/kube-ca.crt"
docker cp "$node:/etc/kubernetes/pki/ca.key" "$work/kube-ca.key"
openssl req -new -newkey rsa:2048 -noenc -subj "/CN=system:node:$node" \
    -keyout "$work/kubelet.key" -out "$work/kubelet.csr" 2>/dev/null
openssl x509 -req -in "$work/kubelet.csr" -CA "$work/kube-ca.crt" -CAkey "$work/kube-ca.key" \
    -CAcreateserial -days 1 -extfile <(printf 'subjectAltName=IP:%s,DNS:%s\nextendedKeyUsage=serverAuth\n' "$node_ip" "$node") \
    -out "$work/kubelet.crt"
rm -f "$work/kube-ca.key"
docker cp "$work/kubelet.crt" "$node:/var/lib/kubelet/homemon-serving.crt"
docker cp "$work/kubelet.key" "$node:/var/lib/kubelet/homemon-serving.key"
docker exec "$node" sh -ec '
    chmod 600 /var/lib/kubelet/homemon-serving.key
    printf "tlsCertFile: /var/lib/kubelet/homemon-serving.crt\ntlsPrivateKeyFile: /var/lib/kubelet/homemon-serving.key\n" >> /var/lib/kubelet/config.yaml
    systemctl restart kubelet
'
for attempt in {1..30}; do
    if timeout 3 openssl s_client -connect "$node_ip:10250" -verify_ip "$node_ip" \
        -CAfile "$work/kube-ca.crt" -verify_return_error -brief </dev/null \
        > "$work/kubelet-tls.log" 2>&1; then
        break
    fi
    sleep 1
done
if ! grep -q 'Verification: OK' "$work/kubelet-tls.log"; then
    cat "$work/kubelet-tls.log"
    docker exec "$node" journalctl -u kubelet -n 50 --no-pager
    exit 1
fi

curl -fsSL --retry 2 https://github.com/kubernetes-sigs/metrics-server/releases/download/v0.8.0/components.yaml -o "$work/metrics-server.yaml"
echo "ff64d1a13b9ac3b0635f0dd985815fb44c23eed4706c04e5db1daadf6bc0a83b  $work/metrics-server.yaml" | sha256sum --check
openssl req -x509 -newkey rsa:2048 -noenc -days 1 -subj /CN=homemon-test-metrics-ca \
    -keyout "$work/ca.key" -out "$work/ca.crt" 2>/dev/null
openssl req -new -newkey rsa:2048 -noenc -subj /CN=metrics-server.kube-system.svc \
    -keyout "$work/tls.key" -out "$work/tls.csr" 2>/dev/null
openssl x509 -req -in "$work/tls.csr" -CA "$work/ca.crt" -CAkey "$work/ca.key" -CAcreateserial \
    -days 1 -extfile <(printf 'subjectAltName=DNS:metrics-server.kube-system.svc\nextendedKeyUsage=serverAuth\n') \
    -out "$work/tls.crt"
kubectl -n kube-system create secret tls homemon-metrics-serving --cert="$work/tls.crt" --key="$work/tls.key"
ca_bundle=$(base64 -w 0 "$work/ca.crt")
cat > "$work/kustomization.yaml" <<YAML
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
resources:
  - metrics-server.yaml
patches:
  - patch: |-
      apiVersion: apiregistration.k8s.io/v1
      kind: APIService
      metadata:
        name: v1beta1.metrics.k8s.io
      spec:
        insecureSkipTLSVerify: false
        caBundle: $ca_bundle
  - patch: |-
      apiVersion: apps/v1
      kind: Deployment
      metadata:
        name: metrics-server
        namespace: kube-system
      spec:
        template:
          spec:
            containers:
              - name: metrics-server
                args:
                  - --secure-port=10250
                  - --tls-cert-file=/serving/tls.crt
                  - --tls-private-key-file=/serving/tls.key
                  - --kubelet-preferred-address-types=InternalIP
                  - --kubelet-use-node-status-port
                  - --kubelet-certificate-authority=/var/run/secrets/kubernetes.io/serviceaccount/ca.crt
                  - --metric-resolution=15s
                volumeMounts:
                  - name: homemon-metrics-serving
                    mountPath: /serving
                    readOnly: true
            volumes:
              - name: homemon-metrics-serving
                secret:
                  secretName: homemon-metrics-serving
YAML
kubectl apply -k "$work"

kind load docker-image "$image" --name "$cluster"
kubectl create namespace "$namespace"
kubectl -n "$namespace" run pod-small --image="$image" --image-pull-policy=IfNotPresent \
    --restart=Never --command -- python -c "$load" 24
kubectl -n "$namespace" run pod-large --image="$image" --image-pull-policy=IfNotPresent \
    --restart=Never --command -- python -c "$load" 88
kubectl -n "$namespace" wait --for=condition=Ready pod/pod-small pod/pod-large --timeout=90s
if ! kubectl -n kube-system rollout status deployment/metrics-server --timeout=150s; then
    kubectl -n kube-system logs deployment/metrics-server
    exit 1
fi
kubectl wait --for=condition=Available apiservice/v1beta1.metrics.k8s.io --timeout=90s

kubectl -n "$namespace" create serviceaccount observer
kubectl -n "$namespace" create role observer --verb=list --resource=pods,pods.metrics.k8s.io
kubectl -n "$namespace" create rolebinding observer --role=observer --serviceaccount="$namespace:observer"
observer_token=$(kubectl -n "$namespace" create token observer)
printf '::add-mask::%s\n' "$observer_token"
kubectl config set-credentials homemon-observer --token="$observer_token"
kubectl config set-context homemon-observer --cluster="kind-$cluster" --user=homemon-observer

uv run --locked --with playwright==1.57.0 python scripts/check-workload-dashboard.py
