# Sourced by install-qnx.sh after SDP install (QNX env already set).
mkqnximage --help 2>&1 | sed -n '80,600p'
echo "== default options"
mkdir -p /tmp/vm && cd /tmp/vm && mkqnximage --options 2>&1 | head -80; cd - >/dev/null
echo "== runimage scripts"
find "$QNX_HOST" -path '*mkqnximage*' -name '*qemu*' 2>/dev/null | head
