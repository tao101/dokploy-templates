#!/usr/bin/env bash
# Installs brute-force protection for published Supabase database ports:
# the failed-login collector (systemd service) and the fail2ban jail.
#
# Usage: sudo ./install.sh [--ignoreip "203.0.113.10 203.0.113.11"] [--ports "5432,6543"]
#
# --ignoreip  public addresses that must never be banned (your other servers,
#             an office). Only used when the jail file does not exist yet;
#             later, edit /etc/fail2ban/jail.d/supabase-db.local.
# --ports     database ports inside the containers that a ban blocks
#             (default "5432,6543"). Add a stack's POSTGRES_PORT if its env
#             changed it. Only used when the jail file does not exist yet.
#
# Safe to run again: it updates the collector and the filter, and keeps an
# existing jail file.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
EXTRA_IGNORE=""
PORTS="5432,6543"
while [ $# -gt 0 ]; do
  case "$1" in
    --ignoreip) EXTRA_IGNORE="${2:-}"; shift 2 ;;
    --ports) PORTS="${2:-}"; shift 2 ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done
PORTS_OK=1
if [[ "$PORTS" =~ ^[0-9]{1,5}(,[0-9]{1,5})*$ ]]; then
  IFS=, read -ra PORT_LIST <<< "$PORTS"
  # iptables multiport takes at most 15 ports; a longer list or an
  # out-of-range port makes every ban fail while the jail looks active.
  [ "${#PORT_LIST[@]}" -le 15 ] || PORTS_OK=0
  for p in "${PORT_LIST[@]}"; do
    if (( 10#$p < 1 || 10#$p > 65535 )); then PORTS_OK=0; fi
  done
else
  PORTS_OK=0
fi
if [ "$PORTS_OK" -ne 1 ]; then
  echo "--ports takes 1 to 15 port numbers (1-65535) separated by commas, e.g. 5432,6543" >&2
  exit 2
fi

if [ "$(id -u)" -ne 0 ]; then echo "run as root" >&2; exit 1; fi
command -v docker >/dev/null || { echo "docker not found" >&2; exit 1; }
command -v python3 >/dev/null || { echo "python3 not found" >&2; exit 1; }
if ! command -v fail2ban-client >/dev/null; then
  echo "fail2ban is not installed. Install it first (SERVER-SETUP.md, section 12):" >&2
  echo "  apt install -y fail2ban" >&2
  exit 1
fi
if ! iptables -S DOCKER-USER >/dev/null 2>&1; then
  echo "iptables chain DOCKER-USER not found: is Docker running with iptables enabled?" >&2
  exit 1
fi

install -m 0755 "$HERE/supabase_db_authlog.py" /usr/local/sbin/supabase-db-authlog
install -m 0644 "$HERE/supabase-db-authlog.service" /etc/systemd/system/supabase-db-authlog.service
install -m 0644 "$HERE/filter.d/supabase-db.conf" /etc/fail2ban/filter.d/supabase-db.conf
install -m 0644 "$HERE/logrotate.d/supabase-db-auth" /etc/logrotate.d/supabase-db-auth
# At boot, fail2ban restores unexpired bans into DOCKER-USER, which exists only
# once Docker has started. Ordering matters only at boot, so fail2ban is not
# restarted for it.
install -d -m 0755 /etc/systemd/system/fail2ban.service.d
printf '[Unit]\nAfter=docker.service\n' > /etc/systemd/system/fail2ban.service.d/supabase-db.conf
chmod 0644 /etc/systemd/system/fail2ban.service.d/supabase-db.conf

JAIL=/etc/fail2ban/jail.d/supabase-db.local
if [ -e "$JAIL" ]; then
  echo "keeping existing $JAIL"
else
  # Edit a copy and install it only once the port list is verified: a jail
  # left behind with the wrong ports would be kept as is by the next run.
  JAIL_TMP="$(mktemp)"
  trap 'rm -f "$JAIL_TMP"' EXIT
  cat "$HERE/jail.d/supabase-db.local" > "$JAIL_TMP"
  if [ -n "$EXTRA_IGNORE" ]; then
    sed -i "s|^ignoreip = .*|& $EXTRA_IGNORE|" "$JAIL_TMP"
  fi
  sed -i "s|port=\"5432,6543\"|port=\"$PORTS\"|" "$JAIL_TMP"
  if [[ "$(<"$JAIL_TMP")" != *"port=\"$PORTS\""* ]]; then
    echo "could not set port=\"$PORTS\" in $JAIL; set it by hand and restart fail2ban" >&2
    exit 1
  fi
  install -m 0644 "$JAIL_TMP" "$JAIL"
fi

# fail2ban refuses to start a jail whose log file is missing
[ -e /var/log/supabase-db-auth.log ] || install -m 0640 -o root -g adm /dev/null /var/log/supabase-db-auth.log

systemctl daemon-reload
systemctl enable supabase-db-authlog.service >/dev/null
systemctl restart supabase-db-authlog.service
systemctl enable fail2ban >/dev/null 2>&1 || true
if systemctl is-active --quiet fail2ban; then
  fail2ban-client reload >/dev/null
else
  systemctl start fail2ban
fi

sleep 2
systemctl is-active --quiet supabase-db-authlog.service || { echo "collector is not running: journalctl -u supabase-db-authlog" >&2; exit 1; }
fail2ban-client status supabase-db
echo
# Only this run of the service, and each container once: the collector logs
# "following" again when it follows a container anew.
INVOCATION="$(systemctl show -p InvocationID --value supabase-db-authlog.service)"
echo "Following: $(journalctl _SYSTEMD_INVOCATION_ID="$INVOCATION" --no-pager -o cat | sed -n 's/^following //p' | sort -u | wc -l | tr -d ' ') container(s). List: journalctl -u supabase-db-authlog | grep following"
