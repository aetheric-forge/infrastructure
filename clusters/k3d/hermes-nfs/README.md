# Hermes shared VM • NFS bridge

The shared Colima VM owns 192.168.1.90/32 on nfsbridge0, MAC 52:55:55:f6:c9:38. Only traffic to 192.168.1.1 TCP port 2049 takes this path. Its rule has priority 1090 and uses table 190. The default route stays on eth0. Never assign the same IP or MAC to a second active guest. Leave the disposable instance stopped. The main macOS address remains 192.168.1.40. No LAN DHCP is needed. The internal management adapter keeps its own address and DHCP route.

## Installed configuration

- Hermes uses ~/.colima/_lima/_config/override.yaml for the bridged adapter and ~/.colima/default/colima.yaml with mounts set to null. No extra host shares are required.
- The guest uses /etc/netplan/99-forge-nfs.yaml and /etc/systemd/network/05-forge-nfs.network to avoid waiting for LAN DHCP.
- /etc/systemd/system/forge-nfs.service starts /usr/local/sbin/forge-nfs prepare. It sets up the firewall, bridge address, policy route and both NFS mounts. Docker requires this service and checks again via /etc/systemd/system/docker.service.d/90-forge-nfs.conf. Failure of either storage path blocks Docker for both clusters.
- Guest /etc/fstab.before-forge-nfs preserves the two obsolete VirtioFS entries removed from /etc/fstab. Do not reinstate them over live NFS mounts.
- ~/hermes-nfs-review/bridge.tar.gz contains the five guest files. The host override is also saved there as bridge-override.yaml. These local files are outside the infrastructure Git repository. Recreating the guest requires restoring the guest configuration before starting workloads.

## Verified on 30 December 2026

The second default startup completed with systemd running and clean fstab validation. Both cluster nodes were Ready, and Erwin saw 192.168.1.90:1004. The port can vary within the reserved range. The original k3d server and load-balancer container IDs were preserved. The isolated probe confirmed Docker startup was denied when the bridge was missing or a mount was removed. Failed port-forward attempts for 53 and 111 appeared in the Colima logs. Both cluster APIs and VM DNS resolution worked after startup. The storage path uses TCP 2049.

## Boot on Hermes

The shared VM serves QA and PROD. Keep the existing guest, Docker volumes, node IDs and enrolled storage directories. Changes to either socket or the VM require a shared maintenance window. Do not run the former manual bridge helper against a launchd socket.

The root-owned [boot helper](host/forge-boot) is installed at /opt/socket_vmnet/bin/forge-boot, mode 0644, invoked by /bin/bash. Keep its parent directories and socket_vmnet binary root-owned and protected. Validate the three host plists with plutil and install each under /Library/LaunchDaemons using its Label plus .plist, owner root:wheel, mode 0644. Preserve the previous helper, plists and override before making changes. Never start a second VM with this override.

1. The nfs job matches the en7 MAC and runs `ifconfig en7 192.168.1.40 netmask 255.255.255.0 up`. It verifies the route and pins Erwin 192.168.1.1 to 88:a2:9e:07:0d:22 on en7. Proxy ARP has returned another MAC. Reconfirm the real MAC on Erwin before a hardware change.
2. Both privileged jobs require the permanent mapping before starting their respective socket_vmnet processes. The sockets are /opt/socket_vmnet/run/forge-nfs.sock and forge-qa.sock in the same directory. To repair just the mapping with the installed helper, use `sudo /bin/bash /opt/socket_vmnet/bin/forge-boot pin-erwin`. This leaves both helpers and Colima running.
3. The colima job runs as Brian at boot and waits for both sockets and the [two-adapter override](host/override.yaml). It starts only the existing default profile. The guest verifies both Erwin mounts before Docker starts. The pinned node helpers then restore the two child binds.
4. Verify `arp -n -i en7 192.168.1.1` shows permanent. Check both cluster identities, the services below and an authenticated S3 read. Shared VM restart has been exercised. A macOS cold boot remains untested.

## QA ingress and S3

- Keep 192.168.1.90/32 dedicated to NFS. Reserve 192.168.1.91 for qalan0 and 192.168.1.230 for the QA Traefik Service. Exclude all three from future DHCP ranges. Keep the Docker node address pinned to 172.18.0.3 on k3d-aetheric-qa. Dynamic assignment previously swapped the server and serverlb addresses and prevented K3s startup.
- In the guest, install iputils-arping. The [LAN directory](lan/) contains the networkd file for /etc/systemd/network, optional static adapter configuration for /etc/netplan and the service for /etc/systemd/system. Install attach.py and ingress.nft under root-owned /usr/local/lib/forge-qa-lan. The helper reuses /usr/local/lib/forge-step/qa_node.py and its protected container pin. It moves only the dedicated adapter into QA, filters inbound traffic and preserves the default route on eth0. Keep the LAN adapter optional at boot. Inspect proxy ARP replies if duplicate detection fails. Do not bypass failed checks.
- The macOS pin does not propagate into Linux. A runtime-only neighbor entry was also needed on qalan0. After node replacement or restart check `docker exec k3d-aetheric-qa-server-0 ip neigh show 192.168.1.1 dev qalan0` and verify DNS from a QA workload. If necessary, after checking Erwin's hardware address, restore the entry in that node namespace using `ip neigh replace 192.168.1.1 lladdr 88:a2:9e:07:0d:22 nud permanent dev qalan0`. Leave the NFS path alone.
- [K3s configuration](lan/k3s-config.yaml) belongs at /etc/rancher/k3s/config.yaml inside the QA server only. Preserve other settings. Keep Flannel on eth0 and disable ServiceLB before introducing MetalLB. QA runs MetalLB chart 0.15.2 in metallb-system. The [QA manifests](qa/) select only Traefik on the pinned node and pass qa-s3.int.aethericforge.ca TLS through port 443 to SeaweedFS on 8334. Keep PROD separate.
- The SeaweedFS manifest captures the reviewed standalone chart 4.48.0 rendering with a single Recreate writer, non-root QA identity, network policy and explicit HTTPS flag. It requires the existing bound seaweedfs-all-in-one-data claim, S3 config and TLS Secrets. Preserve the 50 GiB Retain PV and /run/forge-weed-qa bind. Verify with `colima ssh -- sudo python3 -I /usr/local/lib/forge-weed/qa_node.py verify`. The guest-specific bind implementation and enrolled ledger remain on Hermes. These manifests alone cannot rebuild an empty guest. Never reinitialize a retained directory.
- Verify registration with a signed read after a rollout. The TCP readiness probe can succeed before volume registration. A test object survived pod replacement, with a transient HTTP 500 before successful readback. Keep backup writes and schedules gated separately.
- Erwin has a manually updated private QA S3 A record at .230. The temporary CoreDNS override was removed. ExternalDNS is not running. The historical Phase 4 renderer targets .40 and emits create-only DNSEndpoints. Do not use that plan for this ingress. Ownership migration and annotation-driven reconciliation are separate work. Preserve the public-domain Pi-hole overrides.

## Verify

    colima ssh -- sudo -n /usr/local/sbin/forge-nfs verify
    colima ssh -- ip route get 192.168.1.1 ipproto tcp dport 2049
    colima ssh -- findmnt -nt nfs4 -o TARGET,SOURCE,OPTIONS
    colima ssh -- ss -tn dst 192.168.1.1 dport = 2049
    docker --context colima ps
    for env in qa prod; do
        docker --context colima exec "k3d-aetheric-${env}-server-0" sh -c 'grep " /storage " /proc/mounts; stat -c "%u:%g %a" /storage'
    done

Expect NFSv4.2, hard TCP, sec=sys, the corresponding Erwin export, a reserved source port, QA 0:11002 and PROD 0:11003, both mode 2770. The bridge filter blocks new inbound connections and forwarding across the storage adapter. Only NFS to Erwin uses the dedicated route. A node bind mount does not prove kubelet can mount a native Kubernetes NFS PV.

## If startup stops

Keep workloads stopped if verification fails. Never allow Docker to fall back to VirtioFS or empty local directories. The service checks at startup. It does not fence an already running workload if storage fails. Hard-mounted clients can stall during an outage.

    colima ssh -- sudo -n journalctl -b -u forge-nfs -u docker --no-pager -n 60
    colima ssh -- ip -br addr
    colima ssh -- ip rule list
    colima ssh -- sudo -n nft list table inet forge_nfs

Check the helper, en7, route, reserved address, export policy and numeric ownership. Restore connectivity before retrying. During a maintenance window with Docker stopped, verify the correct guest mount directories are clear or already correct. If any unexpected mount or data exists, stop and investigate. After fixing the cause, start the storage service and verify it before starting Docker.

    colima ssh -- sudo -n systemctl restart forge-nfs.service
    colima ssh -- sudo -n /usr/local/sbin/forge-nfs verify
    colima ssh -- sudo -n systemctl start docker.service

## Recovery boundary

Pre-change files and container IDs are in ~/hermes-nfs-review/baseline on Hermes. The previous config used VirtioFS for both paths. Restoring it cannot satisfy the NFS startup requirement. Keep Docker stopped and workloads fenced during any restoration. Preserve the VM disk, k3d volumes, NFS data, marker files and recovery ledger. Do not use colima delete, remove volumes or change export ownership to recover connectivity.

## Restoring the configuration

These files capture the existing Hermes installation. Review changes in a shared QA and PROD maintenance window. Fence both clusters and back up the host and guest configuration first. Stop on any unexpected differences, including another use of rule 1090, table 190 or the forge_nfs nftables table.

1. Check that the helper executable and its parent and run directories are root-owned and protected against unprivileged modification. Use the root-owned launchd jobs above. The legacy sudoers example refers to the old manual socket. Keep Colima running as Brian.
2. With Colima stopped, compare [the Lima override](host/override.yaml) to the host file and preserve any unrelated settings. Reserve the IP and MAC exclusively for this guest. Keep host filesystem mounts disabled in the default profile.
3. With Docker and docker.socket stopped and prevented from starting during recovery, check for stale mounts and back up fstab. Remove only the obsolete QA and PROD VirtioFS entries after confirming their identity. Compare each file under guest/ with the corresponding absolute path in the VM. Install reviewed files as root, mode 0755 for forge-nfs, 0600 for netplan and 0644 for systemd files. Never copy these over unreviewed local edits.
4. Run netplan generate and systemctl daemon-reload in the guest as root. Reboot with workloads held back. Check the interface and run systemctl start forge-nfs.service followed by forge-nfs verify using the absolute path above. Inspect the actual nftables rules as well. Verification checks table presence only. Restore Docker startup only after both mounts pass. Check node readiness and cluster identities after restart. QA previously restarted during node address reconciliation.

## QA native NFS status

On 30 December the disposable static PV and PVC bound. The pod volume remained unmounted through the probe timeout. Cleanup removed the pod, claim, volume, namespace and empty fixture. The timeout alone does not identify the cause. The node lacks a separate mount.nfs helper and the VM deliberately drops forwarded bridge traffic. Diagnose the node mount path independently before changing any network policy.

Erwin resolves supplemental groups server-side with manage-gids. UID 1000 with primary GID 1000 did not obtain QA access through supplemental GID 11002 alone. The probe used primary GID 11002. Verify the actual Step identity separately before enrollment. Preserve the existing storage ledger, ownership and fencing checks. Do not substitute the node bind mount for the retained NFS PV.
