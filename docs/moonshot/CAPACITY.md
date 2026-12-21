# Capacity check

Read-only probes of each machine, taken during the baseline. Used to place
the lanes in [LANES.md](LANES.md). Numbers are a point-in-time snapshot;
re-check `uptime`, free memory and `df` before starting a lane.

## Summary

| Machine | CPU | RAM (available now) | Free disk | Load (1 min) | Virtualisation | Hosts here | Concurrent slots |
| --- | --- | --- | --- | --- | --- | --- | --- |
| mac-m5 | arm64, 15 cores (M5 Pro) | 48 GiB (about 11 GiB inactive, swap unused) | 200 GiB | 2.4-3.7 | Apple Hypervisor/Virtualization (available); no KVM | Linux arm64 desktop containers (OrbStack, 16 GiB Docker limit); bench runs; Haiku via subscription | 3 Linux desktop containers at 3 CPU / 4 GiB, lock-wrapped, beside 3 CI runner containers |
| mac-intel | x86_64, 4 cores / 8 threads (i7-4770HQ) | 16 GiB (about 6 GiB inactive) | 26 GiB | 1.4-1.5 | VT-x present, Virtualization.framework usable; no Docker or VM runtime installed | Nothing yet; Go and Python work | 1 (after installing a runtime) |
| vps-oracle | arm64, 2 vCPU | 11.6 GiB total, 8.0 GiB available | 11 GiB (77% used) | 0.2-0.4 | none (no /dev/kvm) | Docker (overlayfs); 4 GiB CI slice `rajeev-runners.slice` (about 0.9 GiB in use) | 1 container at 2 GiB / 1 CPU; not in the CI slice |
| vps-hetzner | x86_64, 2 vCPU | 3.8 GiB total, 0.9 GiB available, 1.5 of 4 GiB swap used | 12 GiB | 0.7-0.9 | none (no /dev/kvm) | Production Coolify with 14 running containers | 0. Do not place lane work here |
| Instabox tiny-island-0934 | x86_64, 4 vCPU, Debian 13 | 8 GiB (7.5 GiB free when idle) | 7.3 GiB of 16 GB root disk | 0.0 when started | none exposed (no /dev/kvm) | Docker 29.8.2 | 2 Linux x86 desktop containers at 2.5 GiB / 1.5 CPU |

Instabox was started with the `instabox` CLI for these probes and stopped
again afterwards (state: stopped).

## What each machine can host

| Environment | Where it can run | Notes |
| --- | --- | --- |
| Linux desktop in Docker (XFCE, X11, HCU Linux provider) | mac-m5 (arm64), vps-oracle (arm64), Instabox (x86_64) | The path the earlier CUA rounds used. Use one arch per image. |
| OSWorld QEMU guest (`happysixd/osworld-docker`, `/dev/kvm`) | **nowhere in the fleet** | Needs x86_64 with KVM. None of the machines exposes it. OSWorld task runs and VM boot or snapshot timings are blocked. |
| Linux desktop VM (Apple Virtualization, arm64) | mac-m5 | Possible; no image installed. Not set up in this phase. |
| Windows VM | nowhere | No Windows image or host; out of scope for this phase. |
| macOS VM | mac-m5 only in principle | Needs new Screen Recording or Accessibility grants on the host. Skipped: out of bounds for mac-m5. |
| Native macOS HCU provider (AX + Screen Recording) | mac-m5 | Needs new macOS permission grants. Skipped. |

## Limits applied

- mac-m5: the Docker containers already running (the three CI runners and
  the media services) stay as they are. Browser and VM runs take
  `lockf -k /tmp/m5-browser.lock`; builds take `lockf -k /tmp/m5-build.lock`.
  No new work while load is above 30.
- vps-oracle: the CI slice has a 4 GiB cap. Lane work runs outside that slice
  with `systemd-run --scope -p MemoryMax=2G`, one job at a time, and is never
  started while a CI job is running.
- vps-hetzner: production. No lane work.
- Instabox: free plan, one box. Started for the probe and then stopped; start
  it again only for a lane run, and stop it when the run ends.
- mac-intel: no Docker. Install a Linux VM runtime only if a lane needs it.
