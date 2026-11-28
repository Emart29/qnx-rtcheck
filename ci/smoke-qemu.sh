# Sourced by install-qnx.sh after SDP install (QNX env set, licence active).
# Builds the periodic workload, boots a QNX 8.0 x86_64 QEMU VM, runs the
# workload over ssh while tracelogger records kernel events, and copies the
# results back to out/.
set -u
OUT="$GITHUB_WORKSPACE/out"; mkdir -p "$OUT"

echo "== build workload"
qcc -Vgcc_ntox86_64 -O2 -Wall -o "$OUT/periodic" workloads/periodic.c
file "$OUT/periodic"

echo "== create VM image"
[ -f ~/.ssh/id_ed25519 ] || ssh-keygen -q -t ed25519 -N '' -f ~/.ssh/id_ed25519
VM=/tmp/qnxvm; rm -rf "$VM"; mkdir -p "$VM"; cd "$VM"
mkqnximage --type=qemu --arch=x86_64 --ssh-ident="$HOME/.ssh/id_ed25519.pub" --noprompt --cpu=2 --ram=1G --build 2>&1 | tail -15

echo "== configure QEMU bridge networking (QNX check-net, needs root)"
CHECKNET="$QNX_HOST/../../common/mkqnximage/qemu/check-net"
echo "-- check-net interface (lines mentioning its arguments and network setup)"
grep -nE '\$1|\$2|\$3|net.?type|brctl|bridge|br[0-9]|dnsmasq|192\.168|10\.0|tap|nat|setuid|chmod' "$CHECKNET" | head -60
grep -rnE 'check-net' "$QNX_HOST/../../common/mkqnximage/qemu/" | grep -v '^.*check-net:' | head -10
yes | sudo -E env "PATH=$PATH" "$CHECKNET" /usr/lib/qemu/qemu-bridge-helper /etc/qemu/bridge.conf bridge 2>&1 | tail -20 || true
ls -l /usr/lib/qemu/qemu-bridge-helper; cat /etc/qemu/bridge.conf 2>/dev/null; ip -br addr | grep -i br || true

echo "== boot"
mkqnximage --noprompt --run=-h 2>&1 | tail -25
cat "$VM"/output/*.log 2>/dev/null | tail -20 || true
ip=""
for i in $(seq 1 40); do
  ip="$(mkqnximage --noprompt --getip 2>/dev/null | grep -oE '([0-9]+\.){3}[0-9]+' | head -1)"
  [ -n "$ip" ] && ssh -o StrictHostKeyChecking=no -o ConnectTimeout=5 -o BatchMode=yes root@"$ip" true 2>/dev/null && break
  ip=""; sleep 5
done
echo "vm ip: ${ip:-none}"
if [ -z "$ip" ]; then
  echo "VM did not come up; QEMU processes and logs:"; ps aux | grep -i qemu | grep -v grep | cut -c1-300
  ls -la "$VM" "$VM/output" 2>/dev/null; cd "$GITHUB_WORKSPACE"; return 1
fi
SSH="ssh -o StrictHostKeyChecking=no -o BatchMode=yes root@$ip"

echo "== target info"
$SSH 'uname -a; pidin info | head -5'

echo "== run workload with kernel trace"
scp -o StrictHostKeyChecking=no -o BatchMode=yes "$OUT/periodic" root@"$ip":/tmp/periodic
$SSH 'cd /tmp && (tracelogger -n 0 -s 3 -f /tmp/run.kev > /tmp/tl.log 2>&1 &) ; sleep 0.5; ./periodic 1000 2000 50 > /tmp/periodic.txt; sleep 3; traceprinter -f /tmp/run.kev > /tmp/run.txt 2>&1; ls -l /tmp/run.kev /tmp/run.txt; cat /tmp/tl.log'
scp -o StrictHostKeyChecking=no -o BatchMode=yes root@"$ip":/tmp/periodic.txt root@"$ip":/tmp/run.txt "$OUT/" || true
tail -1 "$OUT/periodic.txt"
echo "trace lines: $(wc -l < "$OUT/run.txt")"; head -40 "$OUT/run.txt"

mkqnximage --noprompt --stop >/dev/null 2>&1 || true
cd "$GITHUB_WORKSPACE"
