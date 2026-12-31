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

## Startup

Run the existing limited helper as Brian on Hermes. It has to be running before Colima starts. Leave its terminal open for the lifetime of the VM. A reboot or logout may require a manual restart. Never start a second copy against the same socket.

    sudo /opt/socket_vmnet/bin/socket_vmnet --vmnet-mode bridged --socket-group brian --vmnet-interface en7 /opt/socket_vmnet/run/hermes-qa.sock

In a second terminal, check the helper and start the existing default VM as Brian if it is stopped. The storage bridge is supplied by the Lima override under Brian's Colima home. This affects additional profiles that share that home. Do not start a second profile there.

    test -S /opt/socket_vmnet/run/hermes-qa.sock
    colima start default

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

1. Check that the helper executable and its parent and run directories are root-owned and protected against unprivileged modification. Have a macOS administrator review [the example rule](host/hermes-nfs.sudoers.example) with visudo. Keep Colima running as Brian.
2. With Colima stopped, compare [the Lima override](host/override.yaml) to the host file and preserve any unrelated settings. Reserve the IP and MAC exclusively for this guest. Keep host filesystem mounts disabled in the default profile.
3. With Docker and docker.socket stopped and prevented from starting during recovery, check for stale mounts and back up fstab. Remove only the obsolete QA and PROD VirtioFS entries after confirming their identity. Compare each file under guest/ with the corresponding absolute path in the VM. Install reviewed files as root, mode 0755 for forge-nfs, 0600 for netplan and 0644 for systemd files. Never copy these over unreviewed local edits.
4. Run netplan generate and systemctl daemon-reload in the guest as root. Reboot with workloads held back. Check the interface and run systemctl start forge-nfs.service followed by forge-nfs verify using the absolute path above. Inspect the actual nftables rules as well. Verification checks table presence only. Restore Docker startup only after both mounts pass. Check node readiness and cluster identities after restart. QA previously restarted during node address reconciliation.

## QA native NFS status

On 30 December the disposable static PV and PVC bound. The pod volume remained unmounted through the probe timeout. Cleanup removed the pod, claim, volume, namespace and empty fixture. The timeout alone does not identify the cause. The node lacks a separate mount.nfs helper and the VM deliberately drops forwarded bridge traffic. Diagnose the node mount path independently before changing any network policy.

Erwin resolves supplemental groups server-side with manage-gids. UID 1000 with primary GID 1000 did not obtain QA access through supplemental GID 11002 alone. The probe used primary GID 11002. Verify the actual Step identity separately before enrollment. Preserve the existing storage ledger, ownership and fencing checks. Do not substitute the node bind mount for the retained NFS PV.
