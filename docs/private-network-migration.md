# Migrating from Private Networks to VPC

Exoscale is retiring Private Networks, and VPC replaces them. This guide covers
who is affected, what changes, and how to migrate each kind of workload with
this connector. It is based on Exoscale's public documentation as of
2026-12-02 (see [Sources](#sources)) and on the APIv2 spec. Where Exoscale has
not documented something, the guide says so rather than guessing.

## Timeline

| Date | Event |
|---|---|
| 2026-10-28 | VPC is generally available in every zone. Private Networks are no longer available for new workloads. |
| Notice email | Exoscale emails the owners of each organization that uses Private Networks. |
| Notice + 180 days | **End of life.** Existing Private Networks keep working until then. For notices sent in early November 2026 this falls in **early May 2027**. The exact date is in your notice email. |

What happens to a network that still exists at end of life (deleted, detached,
or traffic dropped) is not documented. Plan to finish before that date.

Exoscale does **not** migrate anything for you. The migration can be done
without downtime, because an instance can be attached to a Private Network and
a VPC subnet at the same time.

## Who is affected

You are affected if your organization has any Private Network that is **not**
linked to Private Connect. Check with the connector:

```python
from exoscale_connector import ExoscaleClient
from exoscale_connector.resources.instance import InstanceClient
from exoscale_connector.resources.instance_pool import InstancePoolClient
from exoscale_connector.resources.private_network import PrivateNetworkClient
from exoscale_connector.resources.sks import SksClusterClient

client = ExoscaleClient.from_env(zone="de-fra-1")  # repeat for every zone you use

networks = PrivateNetworkClient(client).list()
instances = [i for i in InstanceClient(client).list() if i.private_networks]
pools = [p for p in InstancePoolClient(client).list() if p.private_networks]
nodepools = [
    (cluster.name, np.name)
    for cluster in SksClusterClient(client).list()
    for np in (cluster.nodepools or [])
    if np.private_networks
]
```

An empty result in every zone means nothing needs migrating. Otherwise, find
your scenarios below.

| Scenario | Affected? | Effort |
|---|---|---|
| Standalone instances talking over a Private Network | Yes | Low: attach, switch clients, detach |
| Managed Private Network (DHCP, static leases) | Yes | Low; addresses change, see [Addressing](#addressing) |
| Unmanaged Private Network (addresses set in netplan / cloud-init) | Yes | Low, plus OS clean-up afterwards |
| Instance pools attached to a Private Network | Yes | Medium; members must be rolled |
| SKS nodepools attached to a Private Network | Yes | Medium; nodes must be rolled |
| Karpenter-managed SKS nodes | Yes | Low; Karpenter replaces drifted nodes itself |
| Router, NAT or VPN gateway instances | Yes | **High: the instance must be recreated** (IP forwarding is creation-time only) |
| Layer-2 features: VRRP/keepalived multicast, gratuitous-ARP VIPs, your own DHCP or PXE, mDNS/NetBIOS, IPv6 on the Private Network | Yes | **High: redesign**; VPC is layer 3, IPv4 unicast only |
| Private Networks linked to Private Connect | **No** | None. VPC does not support Private Connect yet; stay put. |
| Network Load Balancers | Indirectly | None for the NLB itself; it targets pools. NLB services can now also target instances by label, which helps when you drop pools. |

## What is different in a VPC

| | Private Network | VPC |
|---|---|---|
| Layer | L2 segment | L3 routed, IPv4 unicast only |
| Structure | One network = one range | A VPC (one per zone or more) holds up to 50 subnets; instances attach to subnets |
| Security Groups | **Do not apply** to Private Network traffic | **Apply** to VPC interfaces, like public interfaces |
| Broadcast / multicast | Work | Not forwarded |
| ARP | Between instances | Answered by the platform |
| Sending from foreign addresses | Allowed | Dropped unless the instance was **created** with IP forwarding |
| IPv6 | Possible | Not supported (the spec lists it as beta; the docs say inet4 only) |
| Addresses | Your range | RFC 1918 only, at least a /29. Six addresses per subnet are reserved, including `.1`–`.4` |
| Limits | | 15 VPCs per organization, 7 subnet attachments per instance, an instance in one VPC only, 500 routes per subnet |
| Internet egress | n/a | Only through your own NAT instance and a `0.0.0.0/0` subnet route |
| Default network | None | One default VPC per zone, which cannot be deleted |

The Security Group row is the one that breaks things on the day you switch:
traffic that flows freely over the Private Network today is **dropped** in the
VPC until a rule allows it.

## Addressing

- **Do not reuse the Private Network range** for the subnet. With both
  networks attached, overlapping ranges create two routes and traffic leaves
  through the wrong interface.
- Keep the host part to simplify the move: `10.0.0.12` becomes `10.100.0.12`.
  Hosts that use `.1`–`.4` need a new host number, because those are reserved
  in a VPC subnet.
- Pin addresses with `attach_subnet(..., ipv4=...)`. Otherwise the platform
  picks one and hands it out over DHCP.

## Migration procedure

This follows Exoscale's migration recipe. Every step can be rolled back until
step 5: point clients back at the Private Network addresses.

### 1. Create the VPC and a subnet per Private Network

```python
from exoscale_connector.resources.vpc import VpcClient

vpcs = VpcClient(client)
vpc = vpcs.create({"name": "main"})  # or reuse the zone's default VPC
vpcs.create_subnet(
    vpc.id,
    {"name": "app", "addressfamily": "inet4", "address-space": "private",
     "ipv4-block": "10.100.0.0/24"},
)
subnet = next(s for s in vpcs.list_subnets(vpc.id) if s.name == "app")
```

### 2. Allow the private traffic in Security Groups first

List what talks over the Private Network today and add rules **before** moving
it. The simplest equivalent of "everything on the network may talk" is a
Security Group that allows all traffic from its own members:

```python
from exoscale_connector.resources.security_group import SecurityGroupClient

sgs = SecurityGroupClient(client)
internal = sgs.create({"name": "vpc-internal"})
sgs.add_rule(internal.id, {
    "flow-direction": "ingress", "protocol": "all",
    "security-group": {"id": internal.id},
})
for inst in instances:
    sgs.attach_instance(internal.id, inst.id)
```

Tighter rules can reference a client's Security Group or the subnet's CIDR. If
your groups have egress rules, add matching egress rules for VPC traffic too.

### 3. Attach the instances to the subnet

```python
for inst, ip in [(web, "10.100.0.12"), (db, "10.100.0.20")]:
    vpcs.attach_subnet(vpc.id, subnet.id, inst.id, ipv4=ip)
```

Attaching works on running instances without a reboot. Each attachment adds a
network interface configured over DHCP; on older templates you may have to
start the DHCP client yourself. Then, on each host:

- make services listen on the VPC address as well;
- update host firewall rules (nftables, iptables, ufw) that name the Private
  Network interface or range;
- check reachability: `ip route get 10.100.0.20`, `nc -zv 10.100.0.20 5432`.

### 4. Move clients one service at a time

Update DNS records, connection strings, `/etc/hosts` and service discovery to
the VPC addresses, and verify each service before the next. To roll back,
point the clients at the Private Network address again.

### 5. Remove the Private Network

Watch the Private Network interface counters (`ip -s link`) until no traffic
flows, then:

```python
pns = PrivateNetworkClient(client)
for inst in instances:
    for pn in inst.private_networks or []:
        pns.detach_instance(pn.id, inst.id)
for network in networks:
    pns.delete(network.id)
```

Finally, remove the static Private Network configuration from netplan or
cloud-init (unmanaged networks), along with the old firewall rules.

## Scenario notes

### Instance pools

The APIv2 spec accepts `vpc` on pool create and update, and
`reset_field(pool_id, "vpc")` clears it. Exoscale has **not documented** this
yet, and the Terraform provider does not support it yet either. Expect the
setting to apply to members created afterwards, so roll the pool once it is
set: scale up, then evict the old members.

```python
from exoscale_connector.resources.vpc import VpcAttachment, VpcAttachmentSubnet

pools_client = InstancePoolClient(client)
pools_client.update(pool.id, {"vpc": VpcAttachment(
    id=vpc.id, subnets=[VpcAttachmentSubnet(id=subnet.id)])})
old_members = [m.id for m in pool.instances]
pools_client.scale(pool.id, pool.size * 2)
# wait until the new members are running and serving, then:
pools_client.evict(pool.id, old_members)
```

Not live-verified by this connector. Try it on a non-production pool first.

### SKS nodepools

Documented by Exoscale. A nodepool can be attached to Private Networks and a
VPC at the same time, so you can migrate step by step. Set `vpc` on the
nodepool with at least one subnet. Passing the full subnet list again replaces
it, and an empty `vpc` detaches. Existing nodes are only affected once they
are replaced, so scale up and evict the old nodes:

```python
sks = SksClusterClient(client)
# The nodepool's instances are the members of its backing instance pool.
old_members = [
    m.id for m in InstancePoolClient(client).get(nodepool.instance_pool.id).instances
]
sks.update_nodepool(cluster.id, nodepool.id, {
    "vpc": {"id": vpc.id, "subnets": [{"id": subnet.id}]},
})
sks.scale_nodepool(cluster.id, nodepool.id, nodepool.size * 2)
# wait until the new nodes are Ready and workloads have moved, then:
sks.evict_nodepool_members(cluster.id, nodepool.id, old_members)
```

Karpenter nodes take `spec.vpcSelector` and `spec.vpcSubnetSelectorTerms` in
the `ExoscaleNodeClass` (up to 7 subnets). Changing them makes existing nodes
drift, and Karpenter replaces them. Allow node-to-service traffic in Security
Groups, for example with a rule that references the nodepool's group. The
connector's nodepool `vpc` field is not live-verified yet.

### Router, NAT and VPN gateways

A VPC drops packets an instance sends from any address other than its own,
unless the instance was **created** with IP forwarding. The setting cannot be
changed later, so an existing gateway must be rebuilt:

```python
from exoscale_connector.resources.instance import Instance

gw = InstanceClient(client).create(Instance(
    name="gw-1", instance_type=..., template=..., disk_size=10,
    ip_forwarding=True,
))
vpcs.attach_subnet(vpc.id, subnet.id, gw.id, ipv4="10.100.0.5")
vpcs.create_route(vpc.id, subnet.id, {"destination": "0.0.0.0/0",
                                      "target": "ip=10.100.0.5"})
```

You also need `net.ipv4.ip_forward=1` on the gateway, ingress rules for the
forwarded traffic on its Security Group, and OS routes on the clients. Exoscale
does not push subnet routes to instances. Routes are directional: add them on
both sides, or stateful firewalls drop the return half. A `0.0.0.0/0` route
through the VPC interface replaces the public default route and can cut off
SSH. Test from the console first.

### Layer-2 dependent setups

These do not survive the move unchanged:

- **keepalived / VRRP in multicast mode:** switch to unicast peers. A floating
  VIP that moves via gratuitous ARP does not work either. Use an Elastic IP, an
  NLB, or a subnet route whose next hop you repoint on failover
  (`create_route` / `delete_route`; it needs IP forwarding on the target).
- **Your own DHCP or PXE server:** not possible; the platform does DHCP. Use
  the VPC's `dhcp-options` (DNS servers, search domains, NTP).
- **mDNS, NetBIOS discovery, broadcast protocols:** replace them with DNS or
  explicit peer lists.
- **IPv6 on the Private Network:** not available in a VPC yet.

## What the connector automates, and what it doesn't

| Step | Connector | By hand / config management |
|---|---|---|
| Inventory | `list()` on networks, instances, pools, SKS | |
| VPC, subnets, routes | `VpcClient` (live-verified) | |
| Security Group rules | `SecurityGroupClient` | Deciding which flows to allow |
| Attach / detach | `attach_subnet(ipv4=...)` (live-verified), `detach_instance` | |
| Pools / nodepools to VPC | `update` / `update_nodepool` with `vpc` (not live-verified) | |
| Rolling members | `scale` + `evict`, `scale_nodepool` + `evict_nodepool_members` | |
| Gateway with IP forwarding | `Instance(ip_forwarding=True)` (not live-verified) | sysctl, OS routes |
| Services, host firewalls, DNS, client config | | Yes |

A migration script can do the inventory, the network side and the rollouts.
The host-side work in steps 3–5 belongs in your configuration management.

## Sources

- Exoscale changelog, "Virtual Private Cloud (VPC) is now available"
  (2026-10-28): <https://changelog.exoscale.com/virtual-private-cloud/>
- Private Network docs, end-of-life notice:
  <https://community.exoscale.com/product/networking/private-network/>
- Migration recipe:
  <https://community.exoscale.com/product/networking/vpc/recipes/migrating-from-private-network/>
- VPC overview, limits, routing and NAT/WireGuard recipes:
  <https://community.exoscale.com/product/networking/vpc/>
- SKS nodepools and Karpenter on VPC:
  <https://community.exoscale.com/product/compute/containers/how-to/sks-vpc/>
- Terraform provider changelog (VPC on instances and nodepools, NLB label
  selectors, `exoscale_private_network` deprecated in 0.78.0):
  <https://github.com/exoscale/terraform-provider-exoscale/blob/master/CHANGELOG.md>
