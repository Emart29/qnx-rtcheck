# Codelab: Real-time timing checks for QNX 8.0 in GitHub Actions

**What you'll build:** a CI pipeline that installs QNX SDP 8.0 on a GitHub runner, boots QNX 8.0 in QEMU, runs your program under the QNX kernel tracer, and fails the build when a thread misses its timing budget. By the end you will catch a real priority inversion automatically, and watch the fix make the build pass.

**Time:** about 45 minutes. **Cost:** free (QNX Everywhere licence + free GitHub Actions minutes for public repositories). **No local QNX install needed.**

**What you'll learn**

1. Installing QNX SDP 8.0 unattended, with the licence activated only for the job
2. Building for QNX with `qcc` and making a bootable QEMU image with `mkqnximage`
3. Networking a QNX VM on a CI runner so you can `ssh` and `scp` to it
4. Recording kernel traces with `tracelogger` and decoding them with `traceprinter`
5. What the trace tells you: thread states, priorities, who held each CPU
6. Turning timing requirements into rules that pass or fail a build

---

## 0. Before you start

You need:

- A **myQNX account** with the free **QNX Everywhere** licence: request it at <https://qnx.software/en/developers/get-started/qnx-everywhere>, then in *License Manager* accept the licence and deploy it to yourself.
- A **GitHub account**.

Copy this repository (`Use this template` or fork it), or follow along in an empty public repository and create the files as we go. Every file named below exists in this repository in its final, tested form.

---

## 1. Store your myQNX credentials as secrets

The Software Center needs your myQNX login to download SDP 8.0. Never put it in a file or a chat. In your repository go to **Settings → Secrets and variables → Actions → New repository secret** and add:

| Name | Value |
|---|---|
| `MYQNX_USER` | your myQNX email |
| `MYQNX_PASSWORD` | your myQNX password |

GitHub masks these values in logs. As you'll see in step 2, that is not quite enough on its own.

---

## 2. Install QNX SDP 8.0 on the runner (`ci/install-qnx.sh`)

The install has four parts. Open `ci/install-qnx.sh` alongside this section.

### 2.1 Download the Software Center installer

The Linux installer (`qnx-setup-…-linux.run`) sits behind the myQNX web login. Log in with `curl`, keep the cookie, download, and **check the MD5** published on qnx.com: if the login failed you get an HTML page instead, and the checksum catches it.

```bash
curl -sS -c "$jar" -b "$jar" --form-string "userlogin=$MYQNX_USER" \
     --form-string "password=$MYQNX_PASSWORD" https://www.qnx.com/account/login.html
curl -sS -L --retry 4 --retry-all-errors -C - -b "$jar" -o qnx-setup.run "$QSC_URL"
```

Use `--form-string` (not `-F`) so a password containing `@` or `<` is sent literally. The QNX download server sometimes times out on connect, hence `--retry` and `-C -` to resume.

### 2.2 Install it headless

```bash
./qnx-setup.run force-override disable-auto-start agree-to-license-terms ~/qnxinstall
CLT=~/qnxinstall/qnxsoftwarecenter/qnxsoftwarecenter_clt
```

### 2.3 Pass credentials safely, and scrub the logs

`qnxsoftwarecenter_clt` writes passwords given as `-myqnx.password=…` into its log, so put them in an **options file** (one argument per line, mode 600) and pass `@file`:

```bash
umask 077
printf -- '-myqnx.user=%s\n-myqnx.password=%s\n' "$MYQNX_USER" "$MYQNX_PASSWORD" > "$opts"
"$CLT" @"$opts" -mirrorBaseline qnx800
```

**Lesson learned the hard way:** GitHub masks the exact secret text, but the Software Center prints your email in a *rewritten* form inside cache paths (`name_gmail_com`), and prints your **licence key** in error messages. In a public repository those logs are public. So every line the tool prints goes through a filter:

```bash
scrub() {
  sed -u -E -e "s/<your email, escaped>/<user>/g" -e "s/<email with @ and . as _>/<user>/g" \
         -e 's/[A-Z0-9]{4}(-[A-Z0-9]{4}){4}/<licence-key>/g' -e '/[Pp]assword/d'
}
```

### 2.4 Activate the licence for this job only, then release it

A CI runner is a brand-new machine every time. Activating your licence on each one could use up activations, so the script activates on demand and **always releases on exit**:

```bash
trap 'clt @"$opts" -deactivateAll; rm -rf "$secret_dir"' EXIT
```

`-syncLicenseKeys` may report *no registered keys* for a QNX Everywhere licence. The baseline install then fails with *"License key … is not activated"* and names the key. The script reads the key from that message (never printing it), runs `-addLicenseKey`, and retries:

```bash
"$CLT" @"$opts" -cleanInstall -destination ~/qnx800 -installBaseline com.qnx.qnx800
```

The SDP 8.0 baseline ID is `com.qnx.qnx800`. A successful run ends with `qcc` listing `gcc_ntox86_64` and `gcc_ntoaarch64le`, and `mkqnximage` on the `PATH` after `source ~/qnx800/qnxsdp-env.sh`. Install takes about 2–3 minutes.

---

## 3. Build for QNX and make a bootable image (`ci/smoke-qemu.sh`)

```bash
qcc -Vgcc_ntox86_64 -O2 -Wall -o out/inversion workloads/inversion.c
ssh-keygen -q -t ed25519 -N '' -f ~/.ssh/id_ed25519
mkdir /tmp/qnxvm && cd /tmp/qnxvm
mkqnximage --type=qemu --arch=x86_64 --ssh-ident=$HOME/.ssh/id_ed25519.pub \
           --noprompt --cpu=2 --ram=1G --build
```

`--ssh-ident` installs your public key for `root`, so you can log in without a password. `--noprompt` stops `mkqnximage` waiting for input that CI can never give.

---

## 4. Network the VM on a CI runner

`mkqnximage --run` uses QEMU bridge networking and refuses to start until QNX's `check-net` script is happy. On a fresh Ubuntu runner, set up what it checks for:

```bash
sudo apt-get install -y qemu-system-x86 bridge-utils dnsmasq-base
sudo chmod 666 /dev/kvm                                   # KVM acceleration
sudo chmod u+s /usr/lib/qemu/qemu-bridge-helper           # helper must be setuid root
echo "allow br0" | sudo tee /etc/qemu/bridge.conf
sudo brctl addbr br0 && sudo ip addr add 192.168.122.1/24 dev br0 && sudo ip link set br0 up
sudo dnsmasq --interface=br0 --bind-interfaces --dhcp-range=192.168.122.10,192.168.122.60,12h \
             --dhcp-leasefile=/tmp/br0.leases
```

Then boot. **One trap that cost me a 60-minute hung job:** `--run=-h` starts QEMU in the background, and the background QEMU inherits the step's stdout. If you pipe it (`mkqnximage --run=-h | tail`), the pipe never closes and the step never ends. Send the output to a file:

```bash
timeout 180 mkqnximage --noprompt --run=-h > /tmp/vm-run.log 2>&1 < /dev/null || true
```

Find the VM's address from the DHCP leases (more reliable than `--getip` on a busy runner), and poll until `ssh` works:

```bash
for i in $(seq 1 36); do
  ip=$(awk '{print $3}' /tmp/br0.leases | tail -1)
  [ -n "$ip" ] && timeout 15 ssh -o StrictHostKeyChecking=no -o BatchMode=yes root@$ip true && break
  sleep 5
done
ssh root@$ip uname -a     # QNX noname 8.0.0 ... x86pc x86_64
```

With `set -e` active, wrap the polling in `set +e … set -e`: a lookup that finds nothing yet is expected, not an error.

---

## 5. Record a kernel trace

The default image has `tracelogger` but not `traceprinter`. Copy it and its parser library from the SDP:

```bash
scp out/inversion $QNX_TARGET/x86_64/usr/bin/traceprinter root@$ip:/tmp/rt/
scp $QNX_TARGET/x86_64/usr/lib/libtraceparser.so* root@$ip:/tmp/rt/lib/
```

Run the program while tracing, then decode on the target:

```bash
ssh root@$ip 'cd /tmp/rt &&
  (tracelogger -w -n 0 -s 4 -f /tmp/sem.kev > /tmp/tl.log 2>&1 &);
  sleep 0.5; ./inversion sem 200 > /tmp/sem.out; sleep 4;
  LD_LIBRARY_PATH=/tmp/rt/lib ./traceprinter -f /tmp/sem.kev > /tmp/sem.trace'
scp root@$ip:/tmp/sem.trace .
```

- `-w` is **wide mode**: every thread event carries the thread's **priority**, which you need to reason about inversion.
- `-s 4` traces for 4 seconds; `-n 0` means no fixed number of buffers.

---

## 6. Read the trace

`traceprinter` output is one event per line:

```
t:0x988350bc8 CPU:01 THREAD :THRUNNING  pid:753686 tid:1 priority:10 policy:2
t:0x988379206 CPU:01 THREAD :THREADY    pid:753686 tid:3 priority:10 policy:2
t:0xde8e4cb74 CPU:00 THREAD :THSEM      pid:913430 tid:4 priority:10 policy:2
```

- `t:` is a cycle counter; the header line `TRACE_CYCLES_PER_SEC` converts it to time.
- Thread state events tell you what each thread was doing: `THREADY` (runnable, waiting for a CPU), `THRUNNING`, and blocking states such as `THSEM`, `THMUTEX`, `THCONDVAR`, `THNANOSLEEP`, `THRECEIVE`.
- `PROCCREATE_NAME` and `PROCTHREAD_NAME` (multi-line events) give process and thread names. `pthread_setname_np()` in your code makes them readable.

From this you can measure three things that matter for real-time code:

1. **Ready latency:** time from `THREADY` to `THRUNNING` for a thread. This is the scheduler's response.
2. **Lock waits:** time spent in `THSEM`/`THMUTEX`/`THCONDVAR` before the next `THREADY`.
3. **Priority inversion:** while a thread waits, *who held its CPU?* Take the `THRUNNING` events on that CPU: each CPU runs one thread until its next `THRUNNING`. Add up the time held by threads of **lower** priority.

`rtcheck` (`rtcheck/trace.py`, `rtcheck/check.py`) does exactly this. Try it on your trace:

```bash
python3 -m rtcheck sem.trace --summary
```

```
thread                                   wake-ups   p50 us   max us
inversion/rt_low                               12     33.4  26018.7
inversion/rt_med                               21    235.0    397.8
...
```

**Something the trace taught me:** a 1 ms periodic task in the VM measured 300–700 µs of lateness from inside the program, but the trace showed the scheduler made it run only about **26 µs** after it became ready. Most of that lateness is timer resolution in the VM, not scheduling. You can't tell those apart without the kernel trace.

---

## 7. The bug: a priority inversion

`workloads/inversion.c` builds the textbook case. All threads are pinned to CPU 0 with the QNX call `ThreadCtl(_NTO_TCTL_RUNMASK, (void *)1)`:

| Thread | Priority (`SCHED_FIFO`) | Behaviour |
|---|---|---|
| `rt_low` | 10 | holds the shared lock ~2 ms out of every ~4 ms |
| `rt_med` | 20 | wakes every ~20 ms and burns the CPU for ~15 ms |
| `rt_high` | 30 | needs the lock every 5 ms; deadline 3 ms |

With a **plain POSIX semaphore**, when `rt_med` preempts `rt_low` while `rt_low` holds the lock, `rt_high` waits for `rt_med` to finish, although `rt_med` has *lower* priority than `rt_high`. With a **mutex using `PTHREAD_PRIO_INHERIT`**, QNX boosts `rt_low` to `rt_high`'s priority while it holds the lock, so it finishes at once.

```c
pthread_mutexattr_setprotocol(&ma, PTHREAD_PRIO_INHERIT);
```

---

## 8. Turn the requirement into a rule

`rules/inversion.toml`:

```toml
[[thread]]
match = "inversion/rt_high$"   # regex on "process/thread"
max_ready_us = 200             # READY -> RUNNING
max_blocked_us = 3000          # one wait on a mutex, semaphore or condvar (the 3 ms deadline)
max_inversion_us = 500         # lower-priority work allowed on its CPU while it waits
```

```bash
python3 -m rtcheck sem.trace   --rules rules/inversion.toml --junit sem.xml   ; echo "exit $?"
python3 -m rtcheck mutex.trace --rules rules/inversion.toml --junit mutex.xml ; echo "exit $?"
```

Real results from this repository's CI:

| Build | Longest lock wait | Lower-priority work while waiting | Exit |
|---|---|---|---|
| semaphore | **12,031 µs, 40 violations** | **12,031 µs, mostly `inversion/rt_med`** | 1 (fail) |
| mutex + `PTHREAD_PRIO_INHERIT` | 23 µs | under 1 µs | 0 (pass) |

The program counted its own missed deadlines: **40 of 200** with the semaphore and **0** with the mutex. rtcheck, reading only the kernel trace, finds the same 40, and names the thread responsible.

---

## 9. Gate the build

In `.github/workflows/qnx-setup.yml` the check step writes both tables to the job summary page and requires the bad build to fail and the fixed one to pass:

```yaml
- name: Timing checks (rtcheck)
  run: |
    python3 -m rtcheck out/inversion-mutex.trace --name mutex --rules rules/inversion.toml \
      --markdown "$GITHUB_STEP_SUMMARY" --junit out/rtcheck-mutex.xml
    if python3 -m rtcheck out/inversion-sem.trace --name semaphore --rules rules/inversion.toml \
         --markdown "$GITHUB_STEP_SUMMARY" --junit out/rtcheck-sem.xml; then
      echo "::error::rtcheck did not catch the priority inversion"; exit 1
    fi
```

In your own project you only need the first command: point it at your trace and your rules, and a timing regression now fails the pull request like a failing test.

Two more workflow settings worth copying:

- `concurrency: { group: qnx-licence, cancel-in-progress: false }`, so only one job holds your licence at a time.
- `timeout-minutes: 45` plus `timeout` on every boot, `ssh` and `scp` step, so a stuck VM fails fast. A job killed by GitHub's limit never runs the licence-release trap.

---

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Installer MD5 mismatch | Login failed and you downloaded an HTML page. Check the secrets. |
| `License key … is not activated` | Expected on the first try; activate the key named in the message with `-addLicenseKey`, then retry. |
| `Connect to support7.qnx.com … timed out` | QNX download server hiccup; retry the install (the script retries up to 4 times). |
| `Cannot find brctl` | `apt-get install bridge-utils`. |
| `qemu-bridge-helper not setuid` / `Need to configure networking` | `chmod u+s` the helper, add `allow br0` to `/etc/qemu/bridge.conf`, create `br0`, run `dnsmasq` on it (step 4). |
| Step hangs at boot | Output of `--run=-h` piped somewhere; redirect it to a file. |
| `traceprinter: cannot execute` | Not in the default image; copy it and `libtraceparser.so*` from `$QNX_TARGET` (step 5). |
| No priorities in the trace | Use `tracelogger -w`. |

## Where to go next

- Put markers in your own code with `TraceEvent(_NTO_TRACE_INSERTUSRSTREVENT, …)` and check deadlines between them.
- Run the same pipeline on a Raspberry Pi 5 self-hosted runner for real hardware timing.
- Point `rtcheck --summary` at any trace you already have from QNX Momentics' System Profiler export via `traceprinter`.

*Written for the QNX Global Hackathon 2026 by Emmanuel Nwanguma. All numbers come from this repository's CI runs on QNX SDP 8.0.*
