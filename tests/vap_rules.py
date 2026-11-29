"""A Python copy of the rules of the admission policy `hermes-sandbox-pod` of home-ops.

The source is `validatingadmissionpolicy.yaml` in home-ops. `fixtures/sandbox-good.yaml` is a
copy of `tests/hermes-sandbox/sandbox-good.yaml` there. Change this file with the policy.
The names of the rules: account, labels, host, scheduling, volume, template, init, image, pull-secret and
affinity. The quantities: only whole `Mi`, `Gi` and `Ti` values (the plugin sends `20Gi`).
"""

import re

GPU_NODES = ("home-ops-03", "home-ops-04")

IMAGE_PATTERN = re.compile(
    r"ghcr\.io/jaimemachadoneto/hermes-sandbox"
    r"(:[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?@sha256:[a-f0-9]{64}"
)
# The Secret of a profile (ADR 0008): the only Secret that a sandbox pod may mount.
SECRET_PATTERN = re.compile(r"hermes-sandbox-[a-z0-9]([-a-z0-9]*[a-z0-9])?")
_SCHEDULING_FIELDS = (
    "tolerations",
    "nodeSelector",
    "priorityClassName",
    "runtimeClassName",
    "schedulerName",
    "shareProcessNamespace",
)
# The labels of the pod that the policy accepts: the task label, and one allowance label for each
# service that has a CiliumNetworkPolicy in home-ops. For a new service, add a key here, in the
# admission policy and in the CiliumNetworkPolicy of the service.
ALLOWED_LABELS = frozenset({"hermes-task", "hermes-k8s/allow-litellm"})
_GIB = 1024**3


def _gibibytes(quantity: str) -> float:
    match = re.fullmatch(r"(\d+)(Gi|Mi|Ti)?", quantity)
    assert match, quantity
    factor = {None: 1 / _GIB, "Mi": 1 / 1024, "Gi": 1, "Ti": 1024}[match.group(2)]
    return int(match.group(1)) * factor


def violations(sandbox: dict) -> list[str]:
    """Return the names of the rules that the Sandbox breaks. An empty list means accepted."""
    spec = sandbox["spec"]
    pod = spec["podTemplate"]["spec"]
    found = []

    if pod.get("serviceAccountName") != "hermes-sandbox" or (
        pod.get("automountServiceAccountToken") is not False
    ):
        found.append("account")
    if "nodeName" in pod or any(pod.get(k) for k in ("hostNetwork", "hostPID", "hostIPC")):
        found.append("host")
    if any(k in pod for k in _SCHEDULING_FIELDS):
        found.append("scheduling")
    for volume in pod.get("volumes", []):
        if not _volume_ok(volume):
            found.append("volume")
    for template in spec.get("volumeClaimTemplates", []):
        if not _template_ok(template.get("spec", {})):
            found.append("template")
    init = pod.get("initContainers", [])
    if "ephemeralContainers" in pod or (
        "initContainers" in pod and (len(init) != 1 or init[0]["name"] != "copy-closure")
    ):
        found.append("init")
    for container in pod["containers"] + init:
        if (
            not IMAGE_PATTERN.fullmatch(container["image"])
            or any("valueFrom" in e for e in container.get("env", []))
            or "envFrom" in container
        ):
            found.append("image")
    if any(s["name"] != "ghcr-pull" for s in pod.get("imagePullSecrets", [])):
        found.append("pull-secret")
    labels = (spec["podTemplate"].get("metadata") or {}).get("labels") or {}
    labels = labels | (sandbox.get("metadata", {}).get("labels") or {})
    if not set(labels) <= ALLOWED_LABELS:
        found.append("labels")
    if not _affinity_ok(pod):
        found.append("affinity")
    return sorted(set(found))


def _volume_ok(volume: dict) -> bool:
    secret = volume.get("secret")
    if secret is not None:
        return bool(SECRET_PATTERN.fullmatch(secret.get("secretName", "")))
    empty_dir = volume.get("emptyDir")
    return empty_dir is not None and "sizeLimit" in empty_dir and not empty_dir.get("medium", "")


def _template_ok(spec: dict) -> bool:
    source = spec.get("dataSource")
    reference = spec.get("dataSourceRef")
    snapshot = ("snapshot.storage.k8s.io", "VolumeSnapshot")
    storage = spec.get("resources", {}).get("requests", {}).get("storage")
    return (
        spec.get("storageClassName") == "ceph-block"
        and "volumeName" not in spec
        and "selector" not in spec
        and (source is None or (source.get("apiGroup"), source["kind"]) == snapshot)
        and (
            reference is None
            or (
                (reference.get("apiGroup"), reference["kind"]) == snapshot
                and "namespace" not in reference
            )
        )
        and spec.get("volumeMode", "Filesystem") == "Filesystem"
        and spec.get("accessModes") == ["ReadWriteOnce"]
        and storage is not None
        and _gibibytes(storage) <= 20
    )


def _affinity_ok(pod: dict) -> bool:
    node = pod.get("affinity", {}).get("nodeAffinity", {})
    required = node.get("requiredDuringSchedulingIgnoredDuringExecution")
    if required is None:
        return False
    return all(
        any(
            e["key"] == "kubernetes.io/hostname"
            and e["operator"] == "NotIn"
            and all(n in e.get("values", []) for n in GPU_NODES)
            for e in term.get("matchExpressions", [])
        )
        for term in required["nodeSelectorTerms"]
    )
