# RustDesk server

`hbbs` (ID/rendezvous) and `hbbr` (relay) in one pod, sharing the
`rustdesk-data` PVC.

## Ports

| Port | Protocol | Service |
| --- | --- | --- |
| 21115 | TCP | hbbs NAT test |
| 21116 | TCP/UDP | hbbs ID registration and heartbeat |
| 21117 | TCP | hbbr relay |
| 21118 | TCP | hbbs web client |
| 21119 | TCP | hbbr web client |

The `rustdesk` Service is a MetalLB `LoadBalancer` at `172.16.0.30`.

## Data and keys

- Runtime data (SQLite DB, WAL, keys) lives on the `rustdesk-data` PVC under
  `/root`. Never commit a copy of it.
- The server keypair is in the SOPS-encrypted Secret `rustdesk-server-keys`
  and is mounted read-only over `/root/id_ed25519{,.pub}`.
- The public key is `VVd5ZBKf8DiXapFYs1aiKVyAR7ueZDcq52hIaM9yzFI=`. It must
  never change without reconfiguring every client.
- `hbbs -r` must advertise a relay address reachable by the clients. During
  the cutover it points at the old host, which proxies to this Service; after
  clients are moved it points at the cluster address.

## Migration

The old instance runs from Docker Compose on `ws.infra.fonzdm.xyz`. The
cutover keeps that address alive with a temporary proxy so clients do not
need to change their ID/relay server until they are updated one by one.
