"""Unit tests for SksClusterClient.

All HTTP is intercepted by ``responses``; no network calls are made.
Covers: cluster list/get/create(operation)/delete + nodepool create(operation)/delete
and kebab-case payload serialisation.
"""

from __future__ import annotations

import json

import pytest
import responses

from exoscale_connector.resources.sks import (  # noqa: E402
    SksCluster,
    SksClusterClient,
    SksNodepool,
    SksNodepoolTaint,
)
from exoscale_connector.resources.vpc import VpcAttachment, VpcAttachmentSubnet  # noqa: E402

# ------------------------------------------------------------------ #
# Cluster tests
# ------------------------------------------------------------------ #


@responses.activate
def test_list_clusters_returns_typed_models(client, base_url) -> None:
    responses.add(
        responses.GET,
        f"{base_url}/sks-cluster",
        json={
            "sks-clusters": [
                {"id": "cl1", "name": "prod", "state": "running"},
                {"id": "cl2", "name": "staging", "state": "running"},
            ]
        },
        status=200,
    )
    clusters = SksClusterClient(client).list()
    assert [c.name for c in clusters] == ["prod", "staging"]
    assert clusters[0].id == "cl1"


@responses.activate
def test_list_versions_returns_string_list(client, base_url) -> None:
    responses.add(
        responses.GET,
        f"{base_url}/sks-cluster-version",
        json={"sks-cluster-versions": ["1.31.0", "1.30.4", "1.29.8"]},
        status=200,
    )
    versions = SksClusterClient(client).list_versions()
    assert versions == ["1.31.0", "1.30.4", "1.29.8"]


@responses.activate
def test_list_versions_handles_missing_key(client, base_url) -> None:
    responses.add(
        responses.GET,
        f"{base_url}/sks-cluster-version",
        json={},
        status=200,
    )
    assert SksClusterClient(client).list_versions() == []


@responses.activate
def test_get_cluster_returns_typed_model(client, base_url) -> None:
    responses.add(
        responses.GET,
        f"{base_url}/sks-cluster/cl1",
        json={"id": "cl1", "name": "prod", "state": "running", "version": "1.29.0"},
        status=200,
    )
    cluster = SksClusterClient(client).get("cl1")
    assert cluster.id == "cl1"
    assert cluster.version == "1.29.0"


@responses.activate
def test_create_cluster_awaits_operation_and_refetches(client, base_url) -> None:
    # POST returns an async operation referencing the new cluster
    responses.add(
        responses.POST,
        f"{base_url}/sks-cluster",
        json={"id": "op1", "state": "success", "reference": {"id": "cl-new"}},
        status=200,
    )
    # After the operation settles the client re-fetches the resource
    responses.add(
        responses.GET,
        f"{base_url}/sks-cluster/cl-new",
        json={"id": "cl-new", "name": "test-cluster", "state": "running"},
        status=200,
    )
    created = SksClusterClient(client).create({"name": "test-cluster", "cni": "calico"})
    assert created.id == "cl-new"
    assert created.name == "test-cluster"


@responses.activate
def test_delete_cluster_returns_settled_operation(client, base_url) -> None:
    responses.add(
        responses.DELETE,
        f"{base_url}/sks-cluster/cl1",
        json={"id": "op9", "state": "pending"},
        status=200,
    )
    responses.add(
        responses.GET,
        f"{base_url}/operation/op9",
        json={"id": "op9", "state": "success"},
        status=200,
    )
    op = SksClusterClient(client).delete("cl1")
    assert op.state == "success"


# ------------------------------------------------------------------ #
# Nodepool tests
# ------------------------------------------------------------------ #


@responses.activate
def test_list_nodepools_returns_typed_models(client, base_url) -> None:
    # list_nodepools fetches the parent cluster and extracts embedded nodepools
    responses.add(
        responses.GET,
        f"{base_url}/sks-cluster/cl1",
        json={
            "id": "cl1",
            "name": "prod",
            "nodepools": [
                {"id": "np1", "name": "workers", "size": 3},
                {"id": "np2", "name": "gpu", "size": 1},
            ],
        },
        status=200,
    )
    nodepools = SksClusterClient(client).list_nodepools("cl1")
    assert len(nodepools) == 2
    assert nodepools[0].id == "np1"
    assert nodepools[1].name == "gpu"


@responses.activate
def test_create_nodepool_returns_settled_operation(client, base_url) -> None:
    # POST to the nodepool sub-resource path returns an async operation
    responses.add(
        responses.POST,
        f"{base_url}/sks-cluster/cl1/nodepool",
        json={"id": "op2", "state": "pending"},
        status=200,
    )
    responses.add(
        responses.GET,
        f"{base_url}/operation/op2",
        json={"id": "op2", "state": "success", "reference": {"id": "np-new"}},
        status=200,
    )
    op = SksClusterClient(client).create_nodepool(
        "cl1",
        {
            "name": "workers",
            "size": 3,
            "disk-size": 100,
            "instance-type": {"id": "itype-xyz"},
        },
    )
    assert op.state == "success"
    assert op.reference_id == "np-new"


@responses.activate
def test_delete_nodepool_returns_settled_operation(client, base_url) -> None:
    responses.add(
        responses.DELETE,
        f"{base_url}/sks-cluster/cl1/nodepool/np1",
        json={"id": "op3", "state": "pending"},
        status=200,
    )
    responses.add(
        responses.GET,
        f"{base_url}/operation/op3",
        json={"id": "op3", "state": "success"},
        status=200,
    )
    op = SksClusterClient(client).delete_nodepool("cl1", "np1")
    assert op.state == "success"


@responses.activate
def test_create_nodepool_sends_kebab_case_payload(client, base_url) -> None:
    """Verify that snake_case model fields are serialised as kebab-case on the wire."""
    responses.add(
        responses.POST,
        f"{base_url}/sks-cluster/cl1/nodepool",
        json={"id": "op4", "state": "success"},
        status=200,
    )
    # Use a typed model to exercise the alias generator
    nodepool = SksNodepool(
        name="typed-workers",
        size=2,
        disk_size=50,
        instance_type={"id": "itype-abc"},
        public_ip_assignment="inet4",
    )
    SksClusterClient(client).create_nodepool("cl1", nodepool)
    sent = responses.calls[0].request.body
    # snake_case attributes must appear as kebab-case keys in the request
    assert b'"disk-size": 50' in sent
    assert b'"public-ip-assignment": "inet4"' in sent
    assert b'"instance-type"' in sent


@responses.activate
def test_nodepool_nvidia_mig_profiles_round_trips(client, base_url) -> None:
    """nvidia-mig-profiles parses on the nodepool object and serialises kebab-case."""
    responses.add(
        responses.GET,
        f"{base_url}/sks-cluster/cl1/nodepool/np1",
        json={
            "id": "np1",
            "name": "gpu",
            "nvidia-mig-profiles": {"a30.24gb": {"enabled": True}},
        },
        status=200,
    )
    np = SksClusterClient(client).get_nodepool("cl1", "np1")
    assert np.nvidia_mig_profiles == {"a30.24gb": {"enabled": True}}
    # And it serialises back under the kebab-case alias.
    typed = SksNodepool(name="gpu", nvidia_mig_profiles={"a30.24gb": {"enabled": True}})
    assert typed.to_api_payload()["nvidia-mig-profiles"] == {"a30.24gb": {"enabled": True}}


@responses.activate
def test_tainted_nodepool_parses_through_cluster_reads(client, base_url) -> None:
    # A taint is a {value, effect} object, never a string; one tainted pool
    # must not break cluster get/list for the whole zone.
    tainted = {
        "id": "np1",
        "name": "gpu",
        "taints": {"dedicated": {"value": "gpu", "effect": "NoSchedule"}},
    }
    cluster = {"id": "cl1", "name": "prod", "nodepools": [tainted]}
    responses.add(responses.GET, f"{base_url}/sks-cluster", json={"sks-clusters": [cluster]})
    responses.add(responses.GET, f"{base_url}/sks-cluster/cl1", json=cluster)
    responses.add(responses.GET, f"{base_url}/sks-cluster/cl1/nodepool/np1", json=tainted)

    sks = SksClusterClient(client)
    assert sks.list()[0].nodepools[0].taints["dedicated"].effect == "NoSchedule"
    assert sks.get("cl1").nodepools[0].taints["dedicated"].value == "gpu"
    assert sks.get_nodepool("cl1", "np1").taints["dedicated"] == SksNodepoolTaint(
        value="gpu", effect="NoSchedule"
    )


@responses.activate
def test_create_nodepool_serialises_taints(client, base_url) -> None:
    responses.add(
        responses.POST,
        f"{base_url}/sks-cluster/cl1/nodepool",
        json={"id": "op5", "state": "success"},
        status=200,
    )
    nodepool = SksNodepool(
        name="gpu", taints={"dedicated": SksNodepoolTaint(value="gpu", effect="NoSchedule")}
    )
    SksClusterClient(client).create_nodepool("cl1", nodepool)
    sent = json.loads(responses.calls[0].request.body)
    assert sent["taints"] == {"dedicated": {"value": "gpu", "effect": "NoSchedule"}}


def test_cluster_service_level_maps_to_level_wire_field() -> None:
    # The API field is "level" (verified live); "service-level" was never sent back.
    cluster = SksCluster.model_validate({"id": "cl1", "level": "pro"})
    assert cluster.service_level == "pro"
    payload = SksCluster(name="c", version="1.31", service_level="starter").to_api_payload()
    assert payload["level"] == "starter"
    assert "service-level" not in payload


def test_cluster_payload_omits_empty_readonly_nodepools() -> None:
    assert "nodepools" not in SksCluster(name="c", version="1.31").to_api_payload()
    with_pools = SksCluster.model_validate({"id": "cl1", "nodepools": [{"id": "np1"}]})
    assert with_pools.model_dump(by_alias=True)["nodepools"][0]["id"] == "np1"


@responses.activate
def test_list_deprecated_resources_parses_bare_array(client, base_url) -> None:
    responses.add(
        responses.GET,
        f"{base_url}/sks-cluster-deprecated-resources/c-1",
        json=[
            {
                "group": "policy",
                "version": "v1beta1",
                "resource": "podsecuritypolicies",
                "removed-release": "1.25",
            }
        ],
    )
    found = SksClusterClient(client).list_deprecated_resources("c-1")
    assert [(r.resource, r.removed_release) for r in found] == [("podsecuritypolicies", "1.25")]


@responses.activate
def test_list_deprecated_resources_accepts_keyed_body(client, base_url) -> None:
    responses.add(
        responses.GET,
        f"{base_url}/sks-cluster-deprecated-resources/c-1",
        json={"sks-cluster-deprecated-resources": [{"resource": "ingresses"}]},
    )
    found = SksClusterClient(client).list_deprecated_resources("c-1")
    assert [r.resource for r in found] == ["ingresses"]


@responses.activate
def test_list_deprecated_resources_empty(client, base_url) -> None:
    responses.add(responses.GET, f"{base_url}/sks-cluster-deprecated-resources/c-1", json=[])
    assert SksClusterClient(client).list_deprecated_resources("c-1") == []


def test_sks_cluster_parses_oidc_and_api_server_options() -> None:
    cluster = SksCluster.model_validate(
        {
            "id": "c-1",
            "oidc": {
                "client-id": "k8s",
                "issuer-url": "https://idp.example",
                "groups-claim": "groups",
                "required-claim": {"aud": "k8s"},
            },
            "feature-gates": ["InPlacePodVerticalScaling"],
            "enable-kube-proxy": False,
            "default-security-group-id": "sg-1",
        }
    )
    assert cluster.oidc.issuer_url == "https://idp.example"
    assert cluster.oidc.required_claim == {"aud": "k8s"}
    assert cluster.feature_gates == ["InPlacePodVerticalScaling"]
    assert cluster.enable_kube_proxy is False
    assert cluster.default_security_group_id == "sg-1"


def test_sks_oidc_serialises_kebab_case_on_create() -> None:
    from exoscale_connector.resources.sks import SksOidc

    payload = SksCluster(
        name="c", oidc=SksOidc(client_id="k8s", issuer_url="https://idp.example")
    ).to_api_payload()
    assert payload["oidc"] == {"client-id": "k8s", "issuer-url": "https://idp.example"}


@pytest.mark.parametrize(
    ("call", "path", "body"),
    [
        (lambda c: c.upgrade("c-1", "1.32.1"), "c-1/upgrade", {"version": "1.32.1"}),
        (lambda c: c.upgrade_service_level("c-1"), "c-1/upgrade-service-level", None),
        (lambda c: c.rotate_ccm_credentials("c-1"), "c-1/rotate-ccm-credentials", None),
        (lambda c: c.rotate_csi_credentials("c-1"), "c-1/rotate-csi-credentials", None),
        (lambda c: c.rotate_karpenter_credentials("c-1"), "c-1/rotate-karpenter-credentials", None),
        (lambda c: c.rotate_operators_ca("c-1"), "c-1/rotate-operators-ca", None),
        (lambda c: c.scale_nodepool("c-1", "np-1", 3), "c-1/nodepool/np-1:scale", {"size": 3}),
        (
            lambda c: c.evict_nodepool_members("c-1", "np-1", ["i-1"]),
            "c-1/nodepool/np-1:evict",
            {"instances": ["i-1"]},
        ),
    ],
)
@responses.activate
def test_sks_operations(client, base_url, call, path, body) -> None:
    responses.add(
        responses.PUT, f"{base_url}/sks-cluster/{path}", json={"id": "op", "state": "success"}
    )
    assert call(SksClusterClient(client)).state == "success"
    sent = responses.calls[0].request.body
    assert (json.loads(sent) if sent else None) == body


@responses.activate
def test_sks_reads(client, base_url) -> None:
    base = f"{base_url}/sks-cluster/c-1"
    responses.add(responses.GET, f"{base}/authority/kubelet/cert", json={"cacert": "PEM"})
    responses.add(responses.GET, f"{base}/inspection", json={"nodes": []})
    responses.add(
        responses.PUT,
        f"{base}/generate-karpenter-exoscale-nodeclass",
        json={"exoscale-nodeclass": "nc"},
    )
    responses.add(responses.PUT, f"{base}/generate-karpenter-nodepool", json={"nodepool": "np"})
    sks = SksClusterClient(client)
    assert sks.get_authority_cert("c-1", "kubelet") == "PEM"
    assert sks.get_inspection("c-1") == {"nodes": []}
    assert sks.generate_karpenter_nodeclass("c-1") == "nc"
    assert sks.generate_karpenter_nodepool("c-1") == "np"


def test_nodepool_types_deploy_target_and_image_gc() -> None:
    np = SksNodepool.model_validate(
        {
            "deploy-target": {"id": "dt-1"},
            "kubelet-image-gc": {"high-threshold": 85, "low-threshold": 80, "min-age": "2m"},
        }
    )
    assert np.deploy_target is not None and np.deploy_target.id == "dt-1"
    assert np.kubelet_image_gc is not None and np.kubelet_image_gc.high_threshold == 85
    assert np.model_dump(by_alias=True, exclude_none=True)["kubelet-image-gc"]["min-age"] == "2m"


@responses.activate
def test_get_inspection_returns_none_before_first_run(client, base_url) -> None:
    responses.add(
        responses.GET,
        f"{base_url}/sks-cluster/c-1/inspection",
        json={"message": "Couldn't find last inspection"},
        status=404,
    )
    assert SksClusterClient(client).get_inspection("c-1") is None


def test_nodepool_addons_are_typed() -> None:
    np = SksNodepool.model_validate({"id": "np-1", "addons": ["storage-lvm"]})
    assert np.addons == ["storage-lvm"]
    assert np.to_api_payload()["addons"] == ["storage-lvm"]


@responses.activate
def test_create_nodepool_in_vpc_sends_typed_attachment(client, base_url) -> None:
    responses.add(
        responses.POST,
        f"{base_url}/sks-cluster/cl1/nodepool",
        json={"id": "op9", "state": "success", "reference": {"id": "np-vpc"}},
        status=200,
    )
    SksClusterClient(client).create_nodepool(
        "cl1",
        SksNodepool(
            name="workers",
            size=2,
            vpc=VpcAttachment(id="vpc-1", subnets=[VpcAttachmentSubnet(id="sn-1")]),
            ip_forwarding=True,
        ),
    )
    sent = json.loads(responses.calls[0].request.body)
    assert sent["vpc"] == {"id": "vpc-1", "subnets": [{"id": "sn-1"}]}
    assert sent["ip-forwarding"] is True


def test_nodepool_parses_vpc() -> None:
    np = SksNodepool.model_validate(
        {"id": "np1", "vpc": {"id": "vpc-1", "subnets": [{"id": "sn-1"}]}, "ip-forwarding": False}
    )
    assert np.vpc is not None and np.vpc.subnets is not None
    assert np.vpc.subnets[0].id == "sn-1"
    assert np.ip_forwarding is False
