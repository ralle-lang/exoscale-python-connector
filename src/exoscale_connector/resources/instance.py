"""Compute Instance resource client.

API reference: https://openapi-v2.exoscale.com/group/endpoint-compute
"""

from __future__ import annotations

from typing import Any

from pydantic import Field

from ..models import ExoscaleModel, Operation, Reference
from ._base import ResourceClient
from ._reset_field import ResetFieldMixin
from ._reverse_dns import ReverseDNSMixin
from .vpc import VpcAttachment


class SshKeyReference(ExoscaleModel):
    """Lightweight SSH key reference (name-keyed, not id-keyed)."""

    name: str | None = None


class InstancePrivateNetwork(ExoscaleModel):
    """A private network attachment on an instance, with its interface MAC."""

    id: str | None = None
    mac_address: str | None = None


class Instance(ExoscaleModel):
    """An Exoscale compute instance."""

    id: str | None = None
    name: str | None = None
    state: str | None = None  # "running" | "stopped" | "starting" | "stopping" | ...
    instance_type: Reference | None = None
    template: Reference | None = None
    # disk-size is reported in GiB by the API
    disk_size: int | None = None
    # Public IPv4 address (present when the instance has inet4 assignment)
    public_ip: str | None = None
    ipv6_address: str | None = None
    ssh_key: SshKeyReference | None = None
    security_groups: list[Reference] = Field(default_factory=list)
    labels: dict | None = None
    # manager carries pool/cluster membership ({"type": "...", "id": "..."})
    manager: Reference | None = None
    # Placement target the instance is pinned to. Set at create time by passing
    # {"deploy-target": {"id": ...}} in the create payload; discover valid ids
    # with DeployTargetClient. Round-tripped on the response.
    deploy_target: Reference | None = None
    created_at: str | None = None
    # Attachments. Response-side; manage them through the dedicated
    # attach/detach endpoints (or the create payload), not via update().
    anti_affinity_groups: list[Reference] | None = None
    elastic_ips: list[Reference] | None = None
    private_networks: list[InstancePrivateNetwork] | None = None
    # Every key on the instance; `ssh_key` above is the single-key shorthand.
    ssh_keys: list[SshKeyReference] | None = None
    # Cloud-init user data, base64-encoded.
    user_data: str | None = None
    public_ip_assignment: str | None = None  # "inet4" | "dual" | "none"
    mac_address: str | None = None
    disk_encrypted: bool | None = None
    secureboot_enabled: bool | None = None
    tpm_enabled: bool | None = None
    # VPC placement, the replacement for private networks. Set on create; the
    # response also names the VPC and lists the leased address per subnet.
    vpc: VpcAttachment | None = None
    # Lets the instance route traffic for others inside its VPC.
    ip_forwarding: bool | None = None


class InstanceClient(ResetFieldMixin, ReverseDNSMixin, ResourceClient[Instance]):
    """Manage compute instances.

    Besides CRUD this client covers lifecycle actions (start/stop/reboot),
    vertical scaling, and the instance's reverse-DNS PTR record
    (via :class:`~exoscale_connector.resources._reverse_dns.ReverseDNSMixin`).
    """

    collection_path = "instance"
    model = Instance
    list_key = "instances"
    _rdns_kind = "instance"

    # ------------------------------------------------------------------ #
    # Lifecycle helpers
    # ------------------------------------------------------------------ #

    def start(
        self,
        instance_id: str,
        *,
        rescue_profile: str | None = None,
        zone: str | None = None,
        wait: bool | None = None,
    ) -> Operation:
        """Start a stopped instance.

        The API uses colon-action syntax with HTTP PUT: ``PUT instance/{id}:start``.
        Returns the async operation, awaited by default.

        Pass ``rescue_profile`` (``"netboot"`` for legacy boot, ``"netboot-efi"``
        for UEFI templates) to boot into Rescue Mode instead of the disk.
        """
        zone = self._zone(zone)
        body = {"rescue-profile": rescue_profile} if rescue_profile is not None else None
        response = self.client.put(
            f"{self.collection_path}/{instance_id}:start", zone=zone, json=body
        )
        return self._wait_lifecycle_operation(response, zone=zone, wait=wait)

    def stop(
        self,
        instance_id: str,
        *,
        zone: str | None = None,
        wait: bool | None = None,
    ) -> Operation:
        """Stop a running instance gracefully (``PUT instance/{id}:stop``)."""
        zone = self._zone(zone)
        response = self.client.put(f"{self.collection_path}/{instance_id}:stop", zone=zone)
        return self._wait_lifecycle_operation(response, zone=zone, wait=wait)

    def reboot(
        self,
        instance_id: str,
        *,
        zone: str | None = None,
        wait: bool | None = None,
    ) -> Operation:
        """Reboot a running instance (``PUT instance/{id}:reboot``)."""
        zone = self._zone(zone)
        response = self.client.put(f"{self.collection_path}/{instance_id}:reboot", zone=zone)
        return self._wait_lifecycle_operation(response, zone=zone, wait=wait)

    def scale(
        self,
        instance_id: str,
        instance_type_id: str,
        *,
        zone: str | None = None,
        wait: bool | None = None,
    ) -> Operation:
        """Change the instance's compute offering (``PUT instance/{id}:scale``).

        The instance must be **stopped** before scaling. ``instance_type_id``
        is the target offering's UUID (resolve a ``family.size`` slug with
        :meth:`~exoscale_connector.resources.instance_type.InstanceTypeClient.find`).

        Live-verified 2026-06-10 (tier-3 ``test_instance_scale``:
        ``standard.tiny`` → ``standard.small`` on a stopped instance).
        """
        zone = self._zone(zone)
        response = self.client.put(
            f"{self.collection_path}/{instance_id}:scale",
            zone=zone,
            json={"instance-type": {"id": instance_type_id}},
        )
        return self._wait_lifecycle_operation(response, zone=zone, wait=wait)

    def resize_disk(
        self,
        instance_id: str,
        disk_size: int,
        *,
        zone: str | None = None,
        wait: bool | None = None,
    ) -> Operation:
        """Grow the instance's root disk to ``disk_size`` GiB.

        Endpoint: ``PUT instance/{id}:resize-disk``. Disks only grow; a smaller
        size is rejected by the API.
        """
        zone = self._zone(zone)
        response = self.client.put(
            f"{self.collection_path}/{instance_id}:resize-disk",
            zone=zone,
            json={"disk-size": disk_size},
        )
        return self._wait_lifecycle_operation(response, zone=zone, wait=wait)

    def reset(
        self,
        instance_id: str,
        *,
        template_id: str | None = None,
        disk_size: int | None = None,
        zone: str | None = None,
        wait: bool | None = None,
    ) -> Operation:
        """Re-install the instance from its template, **wiping the disk**.

        Endpoint: ``PUT instance/{id}:reset``. Pass ``template_id`` to re-install
        from a different template and ``disk_size`` (GiB) to change the disk.
        The instance must be stopped (the API answers 400 otherwise).
        """
        body: dict[str, Any] = {}
        if template_id is not None:
            body["template"] = {"id": template_id}
        if disk_size is not None:
            body["disk-size"] = disk_size
        zone = self._zone(zone)
        response = self.client.put(
            f"{self.collection_path}/{instance_id}:reset", zone=zone, json=body
        )
        return self._wait_lifecycle_operation(response, zone=zone, wait=wait)

    def revert_to_snapshot(
        self,
        instance_id: str,
        snapshot_id: str,
        *,
        zone: str | None = None,
        wait: bool | None = None,
    ) -> Operation:
        """Roll the instance's disk back to one of its snapshots.

        Endpoint: ``POST instance/{id}:revert-snapshot`` with ``{"id": snapshot_id}``.
        The instance must be stopped.
        """
        zone = self._zone(zone)
        response = self.client.post(
            f"{self.collection_path}/{instance_id}:revert-snapshot",
            zone=zone,
            json={"id": snapshot_id},
        )
        return self._wait_lifecycle_operation(response, zone=zone, wait=wait)

    def add_protection(
        self, instance_id: str, *, zone: str | None = None, wait: bool | None = None
    ) -> Operation:
        """Turn on destruction protection (``PUT instance/{id}:add-protection``).

        A protected instance cannot be deleted until :meth:`remove_protection`.
        """
        zone = self._zone(zone)
        response = self.client.put(
            f"{self.collection_path}/{instance_id}:add-protection", zone=zone
        )
        return self._wait_lifecycle_operation(response, zone=zone, wait=wait)

    def remove_protection(
        self, instance_id: str, *, zone: str | None = None, wait: bool | None = None
    ) -> Operation:
        """Turn off destruction protection (``PUT instance/{id}:remove-protection``)."""
        zone = self._zone(zone)
        response = self.client.put(
            f"{self.collection_path}/{instance_id}:remove-protection", zone=zone
        )
        return self._wait_lifecycle_operation(response, zone=zone, wait=wait)

    def reset_password(
        self, instance_id: str, *, zone: str | None = None, wait: bool | None = None
    ) -> Operation:
        """Generate a new password for the template's default user.

        Endpoint: ``PUT instance/{id}:reset-password``. The instance must be
        stopped (the API answers 409 otherwise). Read the new value with
        :meth:`reveal_password`.
        """
        zone = self._zone(zone)
        response = self.client.put(
            f"{self.collection_path}/{instance_id}:reset-password", zone=zone
        )
        return self._wait_lifecycle_operation(response, zone=zone, wait=wait)

    def reveal_password(self, instance_id: str, *, zone: str | None = None) -> str | None:
        """Return the instance's current password (``GET instance/{id}:password``).

        The value is a credential: do not log or print it.
        """
        payload = self.client.get(
            f"{self.collection_path}/{instance_id}:password", zone=self._zone(zone)
        )
        value = payload.get("password")
        return value if isinstance(value, str) else None

    def enable_tpm(
        self, instance_id: str, *, zone: str | None = None, wait: bool | None = None
    ) -> Operation:
        """Add a virtual TPM to the instance (``POST instance/{id}:enable-tpm``)."""
        zone = self._zone(zone)
        response = self.client.post(f"{self.collection_path}/{instance_id}:enable-tpm", zone=zone)
        return self._wait_lifecycle_operation(response, zone=zone, wait=wait)

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #

    def _wait_lifecycle_operation(
        self,
        response: dict,
        *,
        zone: str | None,
        wait: bool | None,
    ) -> Operation:
        """Parse a lifecycle-action response and await completion unless suppressed."""
        operation = Operation.model_validate(response)
        if self._should_wait(wait) and operation.id:
            operation = self.client.wait_operation(operation, zone=zone)
        return operation
