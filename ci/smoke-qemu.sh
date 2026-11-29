# Sourced by install-qnx.sh after SDP install (QNX env set, licence active).
# Builds the periodic workload, boots a QNX 8.0 x86_64 QEMU VM, runs the
# workload over ssh while tracelogger records kernel events, and copies the
# results back to out/.
set -u
OUT="$GITHUB_WORKSPACE/out"; mkdir -p "$OUT"

echo "== build workload"
qcc -Vgcc_ntox86_64 -O2 -Wall -o "$OUT/periodic" workloads/periodic.c
qcc -Vgcc_ntox86_64 -O2 -Wall -o "$OUT/inversion" workloads/inversion.c
file "$OUT/periodic"

echo "== create VM image"
[ -f ~/.ssh/id_ed25519 ] || ssh-keygen -q -t ed25519 -N '' -f ~/.ssh/id_ed25519
VM=/tmp/qnxvm; rm -rf "$VM"; mkdir -p "$VM"; cd "$VM"
mkqnximage --type=qemu --arch=x86_64 --ssh-ident="$HOME/.ssh/id_ed25519.pub" --noprompt --cpu=2 --ram=1G --build 2>&1 | tail -15

echo "== configure QEMU NAT networking (br0 + dnsmasq, as QNX check-net expects)"
sudo chmod u+s /usr/lib/qemu/qemu-bridge-helper
sudo mkdir -p /etc/qemu && echo "allow br0" | sudo tee /etc/qemu/bridge.conf >/dev/null
sudo brctl addbr br0 2>/dev/null || true
sudo ip addr add 192.168.122.1/24 dev br0 2>/dev/null || true
sudo ip link set br0 up
sudo dnsmasq --interface=br0 --bind-interfaces --dhcp-range=192.168.122.10,192.168.122.60,12h \
  --dhcp-leasefile=/tmp/br0.leases --pid-file=/tmp/br0-dnsmasq.pid
sudo sysctl -qw net.ipv4.ip_forward=1

echo "== boot"
ps aux | grep -c [q]emu-system || true
# QEMU runs in the background and inherits stdout, so never pipe this into
# another command (the pipe would stay open for the life of the VM).
timeout 180 mkqnximage --noprompt --run=-h > /tmp/vm-run.log 2>&1 < /dev/null || true
tail -25 /tmp/vm-run.log
cat "$VM"/output/*.log 2>/dev/null | tail -20 || true
wait_for_vm() {  # $1 = number of 5 s polls; sets ip
  ip=""
  for i in $(seq 1 "$1"); do
    ip="$(awk '{print $3}' /tmp/br0.leases 2>/dev/null | tail -1 || true)"
    [ -n "$ip" ] || ip="$(timeout 10 mkqnximage --noprompt --getip 2>/dev/null | grep -oE '([0-9]+\.){3}[0-9]+' | head -1 || true)"
    [ -n "$ip" ] && timeout 15 ssh -o StrictHostKeyChecking=no -o ConnectTimeout=5 -o BatchMode=yes root@"$ip" true 2>/dev/null && return 0
    # the kernel printed a crash dump: no point waiting longer
    grep -q "^Shutdown\[" "$VM"/output/qemu.out 2>/dev/null && { echo "kernel crashed during boot"; ip=""; return 1; }
    ip=""; sleep 5
  done
  return 1
}
set +e  # polling: individual failures are expected until the VM is up
wait_for_vm 36
# Some runner CPUs make the QNX 8.0 kernel fault early in boot under KVM ("-cpu host"),
# and other KVM CPU models do not help. Fall back to software emulation (TCG), which
# does not depend on the host CPU ("max" under TCG advertises only what the emulator implements;
# a named model such as EPYC made sshd fault). Slower, but the scheduling behaviour is the same.
qemu_cmd="$(grep -m1 'QEMU Command:' /tmp/vm-run.log | sed 's/^.*QEMU Command: //')"
if [ -z "$ip" ] && [ -n "$qemu_cmd" ]; then
  echo "== retry boot with software emulation (TCG)"
  kill "$(cat "$VM"/output/qemu.pid 2>/dev/null)" 2>/dev/null; sleep 2
  : > "$VM"/output/qemu.out; sudo truncate -s0 /tmp/br0.leases 2>/dev/null
  cmd="${qemu_cmd/--enable-kvm --cpu host/-accel tcg,thread=multi -cpu max}"
  cmd="${cmd//-nographic/}"   # -daemonize can't be used with -nographic
  (cd "$VM" && $cmd -display none -daemonize > /tmp/vm-retry.log 2>&1 < /dev/null)
  cat /tmp/vm-retry.log
  wait_for_vm 60
  [ -n "$ip" ] && echo "booted under TCG" && echo "QNX_ACCEL=tcg" >> "${GITHUB_ENV:-/dev/null}"
fi
set -e
echo "vm ip: ${ip:-none}"
if [ -z "$ip" ]; then
  echo "VM did not come up; QEMU console, DHCP leases and processes:"
  tail -40 "$VM/output/qemu.out" 2>/dev/null || true; cat /tmp/br0.leases 2>/dev/null || true; ps aux | grep -i qemu | grep -v grep | cut -c1-300
  ls -la "$VM" "$VM/output" 2>/dev/null; cd "$GITHUB_WORKSPACE"; return 1
fi
SSH="timeout 120 ssh -o StrictHostKeyChecking=no -o BatchMode=yes root@$ip"

echo "== target info"
$SSH 'uname -a; pidin info | head -5'

echo "== run workload with kernel trace"
# traceprinter and its parser library are not in the default image; copy them in.
TP="$QNX_TARGET/x86_64/usr/bin/traceprinter"
TPLIB="$(find "$QNX_TARGET/x86_64" -name 'libtraceparser.so*' | head -2)"
echo "traceprinter: $TP"; echo "libs: $TPLIB"
$SSH 'mkdir -p /tmp/rt/lib'
timeout 60 scp -o StrictHostKeyChecking=no -o BatchMode=yes "$OUT/periodic" "$OUT/inversion" "$TP" root@"$ip":/tmp/rt/
for l in $TPLIB; do timeout 60 scp -o StrictHostKeyChecking=no -o BatchMode=yes "$l" root@"$ip":/tmp/rt/lib/; done
# run_traced <name> <command>: record a wide-mode kernel trace while the
# command runs, decode it on the target, copy both outputs back.
run_traced() {
  local name="$1"; shift
  $SSH "cd /tmp/rt && (tracelogger -w -n 0 -s 4 -f /tmp/$name.kev > /tmp/$name.tl 2>&1 &) ; sleep 0.5; $* > /tmp/$name.out 2>&1; sleep 4; LD_LIBRARY_PATH=/tmp/rt/lib ./traceprinter -f /tmp/$name.kev > /tmp/$name.trace 2>&1; ls -l /tmp/$name.kev /tmp/$name.trace"
  timeout 120 scp -o StrictHostKeyChecking=no -o BatchMode=yes root@"$ip":/tmp/$name.out root@"$ip":/tmp/$name.trace "$OUT/" || true
  echo "-- $name: $(tail -1 "$OUT/$name.out")  trace lines: $(wc -l < "$OUT/$name.trace")"
}
run_traced periodic ./periodic 1000 2000 50
run_traced inversion-sem ./inversion sem 200
run_traced inversion-mutex ./inversion mutex 200
grep -m5 -E "THREADY|THRUNNING" "$OUT/periodic.trace" || true

timeout 60 mkqnximage --noprompt --stop >/dev/null 2>&1 || true
cd "$GITHUB_WORKSPACE"
