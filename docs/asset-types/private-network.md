# private-network

An L2/L3 private network attached to a zone. Two flavours: **unmanaged**
(simple shared L2, no IP allocation) or **managed** (DHCP with API-allocated
IPs from `start-ip`/`end-ip`).

> **Being retired.** Private networks are no longer available for new
> workloads (since 2026-10-28). Existing ones stop at end of life, 180 days
> after Exoscale's notice email to each organization (early May 2027 for the
> first notices). Networks linked to Private Connect are exempt. Use a
> [VPC](vpc.md) instead. The
> [migration guide](../private-network-migration.md) covers who is affected
> and how to move each kind of workload.

## Model

```python
class PrivateNetworkLease(ExoscaleModel):
    instance_id: Optional[str]
    ip: Optional[str]


class PrivateNetworkOptions(ExoscaleModel):   # DHCP options
    dns_servers: Optional[List[str]]
    ntp_servers: Optional[List[str]]
    routers: Optional[List[str]]
    domain_search: Optional[List[str]]


class PrivateNetwork(ExoscaleModel):
    id: Optional[str]
    name: Optional[str]
    description: Optional[str]
    start_ip: Optional[str]   # managed networks only
    end_ip: Optional[str]     # managed networks only
    netmask: Optional[str]    # managed networks only
    labels: Optional[Dict[str, str]]
    options: Optional[PrivateNetworkOptions]
    leases: Optional[List[PrivateNetworkLease]]   # read-only
    vni: Optional[int]                            # VXLAN ID, read-only
```

## CLI

```bash
exoscale-private-network list
exoscale-private-network get --id <uuid>
exoscale-private-network find --name <name>
exoscale-private-network create --json '{"name": "internal", "description": "service mesh"}'
exoscale-private-network delete --id <uuid>
```

## Library

```python
from exoscale_connector import ExoscaleClient
from exoscale_connector.resources.private_network import PrivateNetworkClient

pn = PrivateNetworkClient(ExoscaleClient.from_env(zone="de-fra-1"))

# Unmanaged (shared L2)
network = pn.create({"name": "internal", "description": "service mesh"})

# Managed (DHCP)
network = pn.create({
    "name": "managed-internal",
    "start-ip": "10.0.0.10",
    "end-ip":   "10.0.0.250",
    "netmask":  "255.255.255.0",
})

# Update + delete
pn.update(network.id, {"description": "updated"})
pn.delete(network.id)

# Join / remove an instance (east-west networking)
pn.attach_instance(network.id, instance_id)                 # DHCP / unmanaged
pn.attach_instance(network.id, instance_id, ip="10.0.0.42") # static lease (managed)
pn.update_instance_ip(network.id, instance_id, "10.0.0.43")  # move the lease
pn.detach_instance(network.id, instance_id)
```

## Gotchas

- **Instance membership lives on the network, not the instance.** Join an
  instance with `attach_instance(network_id, instance_id)` and remove it with
  `detach_instance(network_id, instance_id)` — these wrap the colon-actions
  `PUT private-network/{id}:attach` / `:detach`, not the instance's own update
  endpoint. Both return the async operation and are awaited by default.
- **Static leases are managed-network only.** Pass `ip=` to `attach_instance`
  to pin a fixed address from the network's `start-ip`/`end-ip` range; omit it
  for DHCP, and it has no effect on an unmanaged (shared-L2) network.
- **Managed networks need all three of `start-ip`, `end-ip`, `netmask`**;
  unmanaged networks need none.
- **Clear an optional field with `reset_field(id, "labels")`.** It wraps
  `DELETE /private-network/{id}/{field}`; the spec allows `labels`. Use it
  instead of sending an empty value through `update`.
- **Change a static lease with `update_instance_ip`** (`PUT
  private-network/{id}:update-ip`). Managed networks only, and the new address
  must sit inside `start-ip`..`end-ip`. The network's `leases` list shows the
  result.
- **Creation can be disabled per tenant.** On 2026-11-09 the test tenant
  answered `403 Operation 'create-private-network' not enabled` while listing
  still worked. That is a product gate on the account, not an IAM-role
  refusal. CRUD was live-verified on 2026-06-01; `attach_instance` /
  `detach_instance`, the `ip=` static lease, `update_instance_ip` and
  `reset_field` are not live-verified (unit-tested only) until creation is
  possible again.

## End-to-end example

Distilled from
[`tests/integration/test_tier_1.py::test_private_network_lifecycle`](../../tests/integration/test_tier_1.py):

```python
from exoscale_connector import ExoscaleClient
from exoscale_connector.resources.private_network import PrivateNetworkClient

pn = PrivateNetworkClient(ExoscaleClient.from_env(zone="de-fra-1"))

# 1. Create + verify
network = pn.create({"name": "internal", "description": "tier-1 smoke"})
assert pn.get(network.id).name == "internal"

# 2. Update
pn.update(network.id, {"description": "updated"})
assert pn.get(network.id).description == "updated"

# 3. Cleanup
pn.delete(network.id)
```
