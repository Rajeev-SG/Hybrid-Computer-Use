#!/bin/bash
# Lane 9: the mac-intel desktop VM (Linux x86-64, Docker inside) that hosts the lane's mac-intel slots.
# Run on mac-intel. The VM disk, SSH key and cloud-init seed live in ~/desktop-vm (not in the repo).
#
#   mac-intel-vm.sh start    boot the VM (reuses ~/desktop-vm/desk.qcow2; Docker is already installed)
#   mac-intel-vm.sh stop     ACPI power-down through QMP, so the guest shuts down cleanly
#   mac-intel-vm.sh status   print whether the VM runs, and whether its SSH port answers
#   mac-intel-vm.sh build    (re)build hcu-real-desktop:amd64 in the VM from ~/hcu-real (see RESULT.md)
#
# The VM reuses the QEMU binary of the existing CI VM. It does not touch the CI VM.
# SSH to the VM is on 127.0.0.1:2223 as user lane9 with ~/desktop-vm/id_ed25519.
set -euo pipefail
dir="$HOME/desktop-vm"
qemu="/Users/rajeev_gill/ci-vm/qemu/bin/qemu-system-x86_64"
ssh_vm() { ssh -F "$dir/ssh_config" desk-vm "$@"; }
case "${1:-status}" in
  start)
    [ -f "$dir/qemu.pid" ] && kill -0 "$(cat "$dir/qemu.pid")" 2>/dev/null && { echo "already running"; exit 0; }
    cd "$dir"
    "$qemu" -name desk-vm -machine q35,accel=hvf -cpu host -smp 4 -m 3072 \
      -drive if=virtio,file=desk.qcow2,format=qcow2,discard=unmap,cache=writeback \
      -drive if=virtio,file=seed.iso,format=raw,media=cdrom,readonly=on \
      -netdev user,id=n0,hostfwd=tcp:127.0.0.1:2223-:22 -device virtio-net-pci,netdev=n0 \
      -device virtio-balloon-pci -qmp unix:"$dir/qmp.sock",server,nowait \
      -display none -serial file:"$dir/console.log" -monitor none \
      -daemonize -pidfile "$dir/qemu.pid"
    echo "started; SSH answers once cloud-init has finished (ssh_vm cloud-init status --wait)" ;;
  stop)
    printf '{"execute":"qmp_capabilities"}{"execute":"system_powerdown"}' | nc -U "$dir/qmp.sock" >/dev/null
    echo "power-down requested" ;;
  status)
    if [ -f "$dir/qemu.pid" ] && kill -0 "$(cat "$dir/qemu.pid")" 2>/dev/null; then echo "vm: running (pid $(cat "$dir/qemu.pid"))"; else echo "vm: stopped"; fi
    ssh_vm 'docker --version' 2>/dev/null && echo "ssh: ok" || echo "ssh: no answer" ;;
  build)
    ssh_vm 'cd ~/hcu-real && docker build -f Dockerfile.desktop -t hcu-real-desktop:amd64 . 2>&1 | tail -2' ;;
  *) echo "usage: $0 start|stop|status|build" >&2; exit 2 ;;
esac
