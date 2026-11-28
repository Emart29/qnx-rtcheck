# Sourced by install-qnx.sh after SDP install (QNX env already set).
echo "QNX_TARGET=$QNX_TARGET"
for t in tracelogger traceprinter pidin slay; do
  f=$(find "$QNX_TARGET/x86_64" -name "$t" -type f 2>/dev/null | head -1); echo "$t: ${f:-missing}"
done
ls "$QNX_HOST/usr/bin" | grep -iE 'trace|kev' || true
mkqnximage --help 2>&1 | head -80
command -v qemu-system-x86_64 && qemu-system-x86_64 --version | head -1
