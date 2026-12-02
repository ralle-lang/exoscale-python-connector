# load-balancer (+ services)

A Network Load Balancer (NLB). Services are sub-resources that define
how incoming traffic on a port maps to a backing instance pool.

## Model

```python
class LoadBalancerServiceHealthcheck(ExoscaleModel):
    mode: Optional[str]                      # "tcp" | "http" | "https"
    port: Optional[int]
    uri: Optional[str]                       # http/https only
    interval: Optional[int]                  # seconds, >= timeout
    timeout: Optional[int]
    retries: Optional[int]
    tls_sni: Optional[str]                   # https only


class LoadBalancerServerStatus(ExoscaleModel):
    public_ip: Optional[str]
    status: Optional[str]                    # "success" | "failure"


class LoadBalancerServiceLabelSelector(ExoscaleModel):
    labels: Optional[Dict[str, str]]         # instances carrying all of these are backends


class LoadBalancerService(ExoscaleModel):
    id: Optional[str]
    name: Optional[str]
    description: Optional[str]
    protocol: Optional[str]                  # "tcp" | "udp"
    port: Optional[int]                      # public-facing port
    target_port: Optional[int]               # port on the backing instances
    strategy: Optional[str]                  # "round-robin" | "source-hash"
    instance_pool: Optional[Reference]       # the backend pool, or ...
    label_selector: Optional[LoadBalancerServiceLabelSelector]   # ... backends by label
    healthcheck: Optional[LoadBalancerServiceHealthcheck]
    healthcheck_status: Optional[List[LoadBalancerServerStatus]]   # read-only
    state: Optional[str]


class LoadBalancer(ExoscaleModel):
    id: Optional[str]
    name: Optional[str]
    description: Optional[str]
    ip: Optional[str]                        # public IP allocated to the LB
    state: Optional[str]
    labels: Optional[Dict[str, str]]
    services: Optional[List[LoadBalancerService]]
```

## CLI

```bash
exoscale-load-balancer list
exoscale-load-balancer get --id <uuid>
exoscale-load-balancer find --name <name>
exoscale-load-balancer create --json '{"name": "web-lb", "description": "public web LB"}'
exoscale-load-balancer delete --id <uuid>
```

> Service management and field resets are library-only (`add_service` /
> `get_service` / `update_service` / `reset_service_field` / `delete_service`,
> plus `reset_field`).

## Library

```python
from exoscale_connector import ExoscaleClient
from exoscale_connector.resources.load_balancer import LoadBalancerClient

lbs = LoadBalancerClient(ExoscaleClient.from_env(zone="de-fra-1"))

# Create the LB
lb = lbs.create({"name": "web-lb", "description": "public web LB"})

# Add a service pointing at a pool (a dict or a LoadBalancerService model;
# both serialise to the same wire shape).
lbs.add_service(lb.id, {
    "name": "http",
    "protocol": "tcp",
    "port": 80,
    "target-port": 80,
    "strategy": "round-robin",
    "instance-pool": {"id": "<pool-id>"},
    "healthcheck": {"mode": "tcp", "port": 80, "interval": 10, "timeout": 5, "retries": 2},
})

# Update — must send the full service spec; PUT is a replace, not a patch
lbs.update_service(lb.id, service_id, {
    "name": "http", "protocol": "tcp", "port": 80, "target-port": 80,
    "strategy": "round-robin", "instance-pool": {"id": "<pool-id>"},
    "healthcheck": {"mode": "tcp", "port": 80, "interval": 20, "timeout": 5, "retries": 2},
})

svc = lbs.get_service(lb.id, service_id)       # one service, typed
lbs.reset_service_field(lb.id, service_id, "description")

lbs.delete_service(lb.id, service_id)
lbs.delete(lb.id)
```

## Gotchas

- **`update_service` is a FULL-RESOURCE PUT**, not a partial PATCH. Sending
  only the field you want to change is rejected by the API with a
  confusing error (the server tries to default missing required fields
  from the request line itself — yielding `"HTTP/1.1"` as the value at
  `protocol`). Always resend the full service spec on update.
- **Backends: an `instance-pool` or a `label-selector`.** Pass
  `{"instance-pool": {"id": ...}}`, or, since 2026-11,
  `{"label-selector": {"labels": {"role": "web"}}}` to target every instance
  carrying those labels, which also covers standalone VPC instances. Only the
  instance-pool form is live-verified so far.
- **Service path is `/service` (singular)**, e.g.
  `POST /load-balancer/<id>/service`. Confirmed against the live API; it's not
  always reflected in the OpenAPI index.
- **`healthcheck` is a nested object** (`svc.healthcheck.mode`), matching the
  wire. Before 0.7.0 the model flattened it into `healthcheck_*` fields that
  never received data; those are gone. Dict payloads and
  `LoadBalancerService(...)` models now serialise to the same shape.
- **Delete the LB before deleting the backing pool** — the API rejects
  deleting a pool that has an LB pointing at it.
- **Clear optional fields with `reset_field(lb_id, "labels")`** (LB:
  `description`, `labels`) and `reset_service_field(lb_id, service_id,
  "description")` (service: `description`). Read a single service with
  `get_service(lb_id, service_id)`. All three are live-verified (2026-11-09).
- **Wait for the service to settle after a reset.** The reset operation
  succeeds while the service is still `updating`, and deleting it in that
  state fails with `409 Cannot transition service ... from state :updating to
  :deleting`. Poll `get_service(...)` until `state` is `running` first.

## End-to-end example

Distilled from
[`tests/integration/test_tier_4.py::test_load_balancer_lifecycle`](../../tests/integration/test_tier_4.py):

```python
from exoscale_connector import ExoscaleClient
from exoscale_connector.resources.instance_pool import InstancePoolClient
from exoscale_connector.resources.load_balancer import LoadBalancerClient
from tests.integration._fixtures import (
    resolve_instance_type, resolve_linux_template, wait_for_state,
)

client = ExoscaleClient.from_env(zone="de-fra-1")
pools = InstancePoolClient(client)
lbs = LoadBalancerClient(client)

# 1. Backing pool
pool = pools.create({
    "name": "lb-pool",
    "size": 1,
    "instance-type": {"id": resolve_instance_type(client, "standard.tiny")},
    "template": {"id": resolve_linux_template(client)},
    "disk-size": 10,
})
wait_for_state(lambda: pools.get(pool.id), "running", timeout=600)

# 2. Load balancer
lb = lbs.create({"name": "demo-lb", "description": "demo"})
wait_for_state(lambda: lbs.get(lb.id), "running", timeout=300)

# 3. Service
svc_payload = {
    "name": "http", "protocol": "tcp", "port": 80, "target-port": 80,
    "strategy": "round-robin", "instance-pool": {"id": pool.id},
    "healthcheck": {"mode": "tcp", "port": 80, "interval": 10, "timeout": 5, "retries": 2},
}
lbs.add_service(lb.id, svc_payload)
svc = next(s for s in lbs.get(lb.id).services if s.name == "http")

# 4. Update (full-spec replace)
lbs.update_service(lb.id, svc.id, {**svc_payload,
    "healthcheck": {**svc_payload["healthcheck"], "interval": 20},
})

# 4b. Single-service read and field resets; let the service settle before delete
assert lbs.get_service(lb.id, svc.id).id == svc.id
lbs.reset_service_field(lb.id, svc.id, "description")
lbs.reset_field(lb.id, "description")
wait_for_state(lambda: lbs.get_service(lb.id, svc.id), "running", timeout=300)

# 5. Cleanup in order: service -> LB -> pool
lbs.delete_service(lb.id, svc.id)
lbs.delete(lb.id)
pools.delete(pool.id)
```
