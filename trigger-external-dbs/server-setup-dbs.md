# Database Server Setup

> **Run [`../SERVER-SETUP.md`](../SERVER-SETUP.md) first.** It covers system updates, Dokploy install, Docker daemon tuning, kernel parameters, file descriptors, swap, firewall, and NTP. Then come back here for database-specific tuning.

Run these commands on the dedicated database server (8 vCPU / 16GB RAM). This server runs: postgres, redis, clickhouse, electric, minio.

All commands require `sudo`.

## 1. Kernel Parameters

Apply immediately:

```bash
sudo sysctl -w vm.overcommit_memory=1
sudo sysctl -w vm.swappiness=1
sudo sysctl -w fs.file-max=2097152
sudo sysctl -w net.core.somaxconn=65535
sudo sysctl -w net.ipv4.tcp_keepalive_time=60
sudo sysctl -w net.ipv4.tcp_keepalive_intvl=10
sudo sysctl -w net.ipv4.tcp_keepalive_probes=6
sudo sysctl -w net.ipv4.tcp_tw_reuse=1
```

What each does:
- `vm.overcommit_memory=1` — Required for Redis BGSAVE. Without it Redis logs "WARNING Memory overcommit must be enabled!"
- `vm.swappiness=1` — Minimize swap. PostgreSQL and Redis on swap is catastrophically slow
- `fs.file-max=2097152` — ClickHouse needs 262144 per container, plus PG connections
- `net.core.somaxconn=65535` — Connection backlog for PG (1500 connections) and ClickHouse (300 queries)
- `tcp_keepalive_time/intvl/probes` — Detect dead connections in ~2 min instead of ~2.3 hours
- `tcp_tw_reuse=1` — Recycle TIME_WAIT sockets faster with many DB connections

## 2. Persist Across Reboots

Append to `/etc/sysctl.conf`:

```bash
echo "" | sudo tee -a /etc/sysctl.conf
echo "# --- Trigger.dev Database Server Tuning ---" | sudo tee -a /etc/sysctl.conf
echo "vm.overcommit_memory=1" | sudo tee -a /etc/sysctl.conf
echo "vm.swappiness=1" | sudo tee -a /etc/sysctl.conf
echo "fs.file-max=2097152" | sudo tee -a /etc/sysctl.conf
echo "net.core.somaxconn=65535" | sudo tee -a /etc/sysctl.conf
echo "net.ipv4.tcp_keepalive_time=60" | sudo tee -a /etc/sysctl.conf
echo "net.ipv4.tcp_keepalive_intvl=10" | sudo tee -a /etc/sysctl.conf
echo "net.ipv4.tcp_keepalive_probes=6" | sudo tee -a /etc/sysctl.conf
echo "net.ipv4.tcp_tw_reuse=1" | sudo tee -a /etc/sysctl.conf
```

## 3. File Descriptor Limits

Append to `/etc/security/limits.conf`:

```bash
echo "" | sudo tee -a /etc/security/limits.conf
echo "# --- Trigger.dev: ClickHouse + high-concurrency DB services ---" | sudo tee -a /etc/security/limits.conf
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

## 5. Optional: Huge Pages for PostgreSQL

Improves shared_buffers performance. Uncomment and run ONE line matching your `PG_SHARED_BUFFERS`:

```bash
sudo sysctl -w vm.nr_hugepages=2048      # 4GB shared_buffers (active config)
# sudo sysctl -w vm.nr_hugepages=4096    # 8GB shared_buffers
# sudo sysctl -w vm.nr_hugepages=8192    # 16GB shared_buffers
# sudo sysctl -w vm.nr_hugepages=16384   # 32GB shared_buffers
```

If you enable huge pages, also add to `/etc/sysctl.conf`:

```bash
echo "vm.nr_hugepages=2048" | sudo tee -a /etc/sysctl.conf
```

## 6. Network — Keep the Datastore Ports Private

The compose publishes the datastore ports on `DBS_BIND_ADDRESS` only, and refuses to deploy
without it. Set it to this server's **private network address** (Hetzner private network,
WireGuard, Tailscale), the address the webapp server connects to, and use the same address as
`DB_HOST` in `trigger-webapp.env`. The MinIO console (9001) is published on `127.0.0.1`; reach it
through an SSH tunnel.

Do not publish these ports on a public address and rely on `ufw`. Docker inserts its own
forwarding rules ahead of the `ufw` INPUT rules, so `ufw deny 5432` does **not** block a port that
Docker published. Postgres, Redis, ClickHouse, Electric and MinIO on a public address are
reachable by everyone, whatever `ufw status` says.

If the two servers share no private network and you have to use a public address:

1. Restrict the ports in a firewall outside the server (for example a Hetzner Cloud Firewall):
   allow 5432, 6379, 3000, 8123 and 9000 from the webapp server's address only.
2. Add the same restriction on the server in the chain Docker does honour. Replace `WEBAPP_IP`:

   ```bash
   for port in 5432 6379 3000 8123 9000; do
     sudo iptables -I DOCKER-USER -p tcp -m conntrack --ctorigdstport $port --ctdir ORIGINAL ! -s WEBAPP_IP -j DROP
   done
   ```

   A port published on `0.0.0.0` is also published on `[::]`. When the server has an IPv6 address
   and IPv6 forwarding is off (the default), Docker serves that side through its userland proxy, a
   host process behind `INPUT` that `DOCKER-USER` never sees. Close it there too. Replace
   `WEBAPP_IPV6_PREFIX` (for example `2001:db8:1:2::/64`), or remove the whole
   `! -s WEBAPP_IPV6_PREFIX` if the webapp connects over IPv4 only:

   ```bash
   sudo ip6tables -I INPUT -p tcp -m multiport --dports 5432,6379,3000,8123,9000,9001 ! -s WEBAPP_IPV6_PREFIX -j DROP
   # keep the rules across reboots
   sudo apt-get install -y iptables-persistent && sudo netfilter-persistent save
   ```

3. Check from a machine that is **not** the webapp server, over both protocols: `nc -zv -w 3
   <DB_SERVER_IP> 5432` and `nc -6 -zv -w 3 <DB_SERVER_IPV6> 5432` must time out, for every port.

## 7. Verify

```bash
sysctl vm.overcommit_memory vm.swappiness fs.file-max net.core.somaxconn
sysctl net.ipv4.tcp_keepalive_time net.ipv4.tcp_keepalive_intvl net.ipv4.tcp_keepalive_probes
sysctl net.ipv4.tcp_tw_reuse
swapon --show
ulimit -n
```

Check firewall rules:

```bash
# ufw
sudo ufw status | grep -E "5432|6379|3000|8123|9000|9001"

# firewalld
sudo firewall-cmd --list-rich-rules

# iptables
sudo iptables -L -n | grep -E "5432|6379|3000|8123|9000|9001"
```

Expected:
- `vm.overcommit_memory = 1`
- `vm.swappiness = 1`
- `fs.file-max = 2097152`
- `net.core.somaxconn = 65535`
- `tcp_keepalive_time = 60`, `intvl = 10`, `probes = 6`
- `tcp_tw_reuse = 1`
- No swap entries
- `ulimit -n` = 262144 (may need re-login)
- DB ports (5432, 6379, 3000, 8123, 9000, 9001) allowed from webapp IP only
