# instance-pool (+ scale)

A horizontally-scalable group of identical compute instances. Members are
created/destroyed automatically when you change the pool's `size`. Used as
the backing target for load-balancer services and for stateless
workloads.

## Model

```python
class InstancePool(ExoscaleModel):
    id: Optional[str]
    name: Optional[str]
    description: Optional[str]
    state: Optional[str]                  # "running" | "scaling-up" | "scaling-down" | ...
    size: Optional[int]                   # current desired size
    instance_type: Optional[Reference]
    template: Optional[Reference]
    disk_size: Optional[int]              # GiB
    instance_prefix: Optional[str]
    ipv6_enabled: Optional[bool]
    public_ip_assignment: Optional[str]
    security_groups: List[Reference]
    private_networks: List[Reference]
    anti_affinity_groups: List[Reference]   # spread members across distinct hosts
    instances: List[Reference]              # current pool members
    labels: Optional[dict]
    deploy_target: Optional[Reference]
    ssh_key: Optional[Reference]
    created_at: Optional[str]
    elastic_ips: Optional[List[Reference]]
    ssh_keys: Optional[List[SshKeyReference]]   # every key; ssh_key is the shorthand
    user_data: Optional[str]                    # cloud-init for new members, base64
    min_available: Optional[int]                # floor kept during rolling operations
    vpc: Optional[VpcAttachment]                # see instance.md; create/update, reset_field("vpc")
    ip_forwarding: Optional[bool]
```

## CLI

```bash
exoscale-instance-pool list
exoscale-instance-pool get --id <uuid>
exoscale-instance-pool find --name <name>
exoscale-instance-pool create --json '{"name":"web-pool","size":1,"instance-type":{"id":"<type-id>"},"template":{"id":"<template-id>"},"disk-size":10,"ssh-key":{"name":"laptop"},"security-groups":[{"id":"<sg-id>"}]}'
exoscale-instance-pool delete --id <uuid>
```

## Library

```python
from exoscale_connector import ExoscaleClient
from exoscale_connector.resources.instance_pool import InstancePoolClient

pools = InstancePoolClient(ExoscaleClient.from_env(zone="de-fra-1"))

pool = pools.create({
    "name": "web-pool",
    "size": 1,
    "instance-type": {"id": "<type-id>"},
    "template": {"id": "<template-id>"},
    "disk-size": 10,
    "ssh-key": {"name": "laptop"},
    "security-groups": [{"id": "<sg-id>"}],
    # Spread members across distinct physical hosts for HA. Set at create only.
    "anti-affinity-groups": [{"id": "<aag-id>"}],
})

pools.scale(pool.id, 3)        # async — wait until state == "running" and size == 3
pools.evict(pool.id, ["<member-instance-id>"])   # drop named members; size shrinks
pools.update(pool.id, {"description": "production web"})
pools.delete(pool.id)          # cascade-deletes member instances
```

## Gotchas

- **`scale` is the colon-action endpoint `PUT instance-pool/{id}:scale`** with
  `{"size": <n>}`. Calls return as soon as the operation is accepted; the
  pool transitions through `scaling-up` / `scaling-down` and back to
  `running` over ~1 min per added/removed member.
- **Pool delete cascades to member instances** — they're terminated as part
  of the pool deletion. Wait for the operation to complete before reusing
  the names.
- **Pool members are visible via the `instance` API**, with `manager`
  populated. Don't delete them individually if you want the pool's desired
  size to stay correct.
- **Pass `anti-affinity-groups: [{"id": ...}]` at create to spread members
  across distinct physical hosts** — this is the supported way an instance pool
  guarantees host spread for HA. Unlike on a single instance, the spec lets
  `update` change a pool's `anti-affinity-groups` (and `reset_field` clear
  it); this is not live-verified, so decide up front where you can.
- **Clear an optional field with `reset_field(id, "description")`.** It wraps
  `DELETE /instance-pool/{id}/{field}`. Resettable fields include
  `description`, `labels`, `anti-affinity-groups`, `security-groups`,
  `elastic-ips`, `private-networks`, `ssh-key`, `user-data`,
  `deploy-target` and `ipv6-enabled`. Use it instead of sending an empty value through `update`.
- **`evict` picks the members, `scale` does not.** `evict(pool_id, ids)`
  (`PUT instance-pool/{id}:evict`) destroys exactly those member instances and
  lowers `size` to match. Scaling down lets the API choose which members go.

## End-to-end example

Distilled from
[`tests/integration/test_tier_3.py::test_instance_pool_lifecycle`](../../tests/integration/test_tier_3.py):

```python
from exoscale_connector import ExoscaleClient
from exoscale_connector.resources.instance_pool import InstancePoolClient
from tests.integration._fixtures import (
    resolve_instance_type, resolve_linux_template, wait_for_state,
)

client = ExoscaleClient.from_env(zone="de-fra-1")
pools = InstancePoolClient(client)

pool = pools.create({
    "name": "demo-pool",
    "size": 1,
    "instance-type": {"id": resolve_instance_type(client, "standard.tiny")},
    "template": {"id": resolve_linux_template(client)},
    "disk-size": 10,
})

wait_for_state(lambda: pools.get(pool.id), "running", timeout=600)

pools.scale(pool.id, 2)
wait_for_state(lambda: pools.get(pool.id), "running", timeout=600)
assert pools.get(pool.id).size == 2

pools.scale(pool.id, 1)
wait_for_state(lambda: pools.get(pool.id), "running", timeout=600)

pools.delete(pool.id)
```
