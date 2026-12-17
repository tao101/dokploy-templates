# Worker Server Setup

> **Run [`../SERVER-SETUP.md`](../SERVER-SETUP.md) first.** It covers system updates, Dokploy install, Docker daemon tuning, kernel parameters, file descriptors, swap, firewall, and NTP. Then come back here for worker-specific tuning: ephemeral port range (`ip_local_port_range`) and port 8020 firewall rules.

Run these commands on each worker server before deploying the worker compose. This server runs: supervisor, docker-proxy, and spawned task containers.

All commands require `sudo`.

## 1. Kernel Parameters

Apply immediately:

```bash
sudo sysctl -w vm.swappiness=1
sudo sysctl -w fs.file-max=2097152
sudo sysctl -w net.core.somaxconn=65535
sudo sysctl -w net.ipv4.tcp_keepalive_time=60
sudo sysctl -w net.ipv4.tcp_keepalive_intvl=10
sudo sysctl -w net.ipv4.tcp_keepalive_probes=6
sudo sysctl -w net.ipv4.tcp_tw_reuse=1
sudo sysctl -w net.ipv4.ip_local_port_range="1024 65535"
```

What each does:
- `vm.swappiness=1` — Task containers should never swap
- `fs.file-max=2097152` — Each task container needs many file descriptors
- `net.core.somaxconn=65535` — Connection backlog for many concurrent containers
- `tcp_keepalive_time/intvl/probes` — Detect dead connections in ~2 min instead of ~2.3 hours
- `tcp_tw_reuse=1` — Recycle TIME_WAIT sockets with many short-lived task containers
- `ip_local_port_range=1024 65535` — ~64K ephemeral ports (default ~28K is too few for many containers)

## 2. Persist Across Reboots

Append to `/etc/sysctl.conf`:

```bash
echo "" | sudo tee -a /etc/sysctl.conf
echo "# --- Trigger.dev Worker Server Tuning ---" | sudo tee -a /etc/sysctl.conf
echo "vm.swappiness=1" | sudo tee -a /etc/sysctl.conf
echo "fs.file-max=2097152" | sudo tee -a /etc/sysctl.conf
echo "net.core.somaxconn=65535" | sudo tee -a /etc/sysctl.conf
echo "net.ipv4.tcp_keepalive_time=60" | sudo tee -a /etc/sysctl.conf
echo "net.ipv4.tcp_keepalive_intvl=10" | sudo tee -a /etc/sysctl.conf
echo "net.ipv4.tcp_keepalive_probes=6" | sudo tee -a /etc/sysctl.conf
echo "net.ipv4.tcp_tw_reuse=1" | sudo tee -a /etc/sysctl.conf
echo "net.ipv4.ip_local_port_range=1024 65535" | sudo tee -a /etc/sysctl.conf
```

## 3. File Descriptor Limits

Append to `/etc/security/limits.conf`:

```bash
echo "" | sudo tee -a /etc/security/limits.conf
echo "# --- Trigger.dev: many task containers ---" | sudo tee -a /etc/security/limits.conf
echo "* soft nofile 262144" | sudo tee -a /etc/security/limits.conf
echo "* hard nofile 262144" | sudo tee -a /etc/security/limits.conf
echo "root soft nofile 262144" | sudo tee -a /etc/security/limits.conf
echo "root hard nofile 262144" | sudo tee -a /etc/security/limits.conf
```

## 4. Disable Swap

```bash
sudo swapoff -a
sudo sed -i '/\sswap\s/s/^/#/' /etc/fstab
```

## 5. Firewall — Nothing to Open

The supervisor's port 8020 (workload API) is used by the task containers on the same server, over
the Docker network they share with it. The webapp never connects to the worker: the supervisor pulls
work from the webapp over HTTPS (`TRIGGER_API_URL`). The compose therefore publishes 8020 on
`127.0.0.1` only, and a worker server needs **no inbound port** besides SSH.

If you have a reason to reach the workload API from another host, set `SUPERVISOR_BIND_ADDRESS`
to a private network address of the worker. Do not use `0.0.0.0`: Docker publishes ports ahead of
`ufw`, so a host firewall rule does not close a port published on a public address.

## 6. Verify

```bash
sysctl vm.swappiness fs.file-max net.core.somaxconn
sysctl net.ipv4.tcp_keepalive_time net.ipv4.tcp_keepalive_intvl net.ipv4.tcp_keepalive_probes
sysctl net.ipv4.tcp_tw_reuse net.ipv4.ip_local_port_range
swapon --show
ulimit -n
docker --version
```

Check that the supervisor port is only published on loopback:

```bash
docker ps --filter name=supervisor --format '{{.Ports}}'   # 127.0.0.1:8020->8020/tcp
```

Expected:
- `vm.swappiness = 1`
- `fs.file-max = 2097152`
- `net.core.somaxconn = 65535`
- `tcp_keepalive_time = 60`, `intvl = 10`, `probes = 6`
- `tcp_tw_reuse = 1`
- `ip_local_port_range = 1024 65535`
- No swap entries
- Port 8020 published on `127.0.0.1` only
