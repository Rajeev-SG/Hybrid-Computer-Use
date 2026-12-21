# Instabox x86-64 desktop: recipe for the real-runtime bench

The x86-64 second machine for `bench/realrun/` (the mac-m5 runs are arm64). The sandbox is an
Instabox free-plan machine. Names and addresses stay in the operator's notes, not in this repo;
`<sandbox>` below is that machine's name.

## The machine

| Item | Value (as measured) |
| --- | --- |
| Sandbox | 4 vCPU, 8 GB RAM, x86_64, Debian 13 |
| Root disk | 16 GB; about 7 GB free after the desktop image |
| Docker | 29.x, preinstalled; the login user is in the `docker` group |
| KVM | none (no `/dev/kvm`) |

A 3 vCPU / 4 GiB container (the mac-m5 shape) fits; two containers at 1.5 vCPU / 2.5 GiB fit as well
(slot sizing for lane 9 is measured there).

## Start and stop

```bash
instabox start <sandbox>      # blocks until running; the CLI is already signed in
instabox stop <sandbox>       # stops the machine and its containers; the disk stays
```

The first sign-in (device code, approved in the logged-in Chrome) is in
`~/Work/Rig/cua-benchmark/round3-spec.md`. Once signed in, the CLI needs no browser.

## Docker from the Mac

The `docker` CLI on the Mac talks to the sandbox over SSH. `instabox ssh-config <sandbox>` prints
the host block; write it to a temp file (outside the repo), and put a wrapper named `ssh` that
calls `ssh -F <that file>` first on `PATH`:

```bash
instabox ssh-config <sandbox> > /tmp/hcu-instabox-ssh.conf
mkdir -p /tmp/hcu-bin && printf '#!/bin/sh\nexec /usr/bin/ssh -F /tmp/hcu-instabox-ssh.conf "$@"\n' > /tmp/hcu-bin/ssh && chmod +x /tmp/hcu-bin/ssh
PATH=/tmp/hcu-bin:$PATH DOCKER_HOST=ssh://instabox-<sandbox> docker info
```

The SSH certificate lasts about an hour. Refresh it with `instabox ssh-cert <sandbox>`.
A unix-socket `ssh -L` to the Docker socket is refused by the sandbox, so use the wrapper.

## Build the desktop image (once per binary)

The binary is built on the Mac for linux/amd64, then copied with `instabox cp`:

```bash
cd computer-use && CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build -trimpath \
  -ldflags "-s -w -X main.version=$(cat ../VERSION)" -o ../artifacts/computer-use-linux-amd64 ./cmd/computer-use
instabox cp bench/realrun/Dockerfile.desktop bench/realrun/start_desktop.sh bench/realrun/build_image.sh \
  <sandbox>:hcu-real/          # one file per cp call
instabox cp artifacts/computer-use-linux-amd64 <sandbox>:hcu-real/computer-use-amd64
instabox exec <sandbox> --background -- sh -lc 'cd hcu-real && bash build_image.sh computer-use-amd64 hcu-real-desktop:amd64'
```

`build_image.sh` takes the binary and a tag. The image is about 1.5 GB. The build runs in the
background (`instabox jobs logs <sandbox> <id> -f`), since the apt layer takes several minutes.

## Run the container and the bench

```bash
docker run -d --name hcu-real-<tag> --shm-size=1g --memory=4g --cpus=3 hcu-real-desktop:amd64
lockf -k /tmp/m5-browser.lock uv run python bench/realrun/run_real.py --model replay --reps 3 \
  --container hcu-real-<tag> --machine instabox-x86_64 --out bench/results/instabox-x86_64/real-linux-container
```

The `docker` command comes from the Mac with `DOCKER_HOST` set as above. `--out` is a directory.
`--model claude` needs the Claude CLI on the Mac, and the `hcu-model.lock` wrapper, as
`bench/realrun/README.md` describes.

## Gotchas

- The replay's `success` also requires no tool error. The checks (`check.pass`) are the outcome to read.
- The image has the mac-m5 window layout. The replay still drifts on this machine: a baseline replay
  passed 3 of 18 checks on the same task set that passed 6 of 18 on mac-m5 (see `RESULT.md`).
- Stop the sandbox when the runs are done (`instabox stop`). Delete old containers and images you
  do not need: the root disk is 16 GB.
