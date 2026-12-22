<div align="center">

# Hybrid Computer Use, tuned for speed

### A fork that lets Claude Haiku finish everyday Linux desktop tasks in about half the time

[![Results](https://img.shields.io/badge/results-half%20the%20time-e2501f)](https://rajeev-sg.github.io/Hybrid-Computer-Use/?utm_source=github&utm_medium=referral&utm_campaign=hcu-fork-202612&utm_content=readme-badge)
[![Original project](https://img.shields.io/badge/original-microsoft%2FHybrid--Computer--Use-0078D4)](https://github.com/microsoft/Hybrid-Computer-Use)
[![arXiv](https://img.shields.io/badge/arXiv-2610.41432-b31b1b)](https://arxiv.org/abs/2610.41432)
[![CI](https://github.com/Rajeev-SG/Hybrid-Computer-Use/actions/workflows/ci.yml/badge.svg)](https://github.com/Rajeev-SG/Hybrid-Computer-Use/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

[See the results](https://rajeev-sg.github.io/Hybrid-Computer-Use/?utm_source=github&utm_medium=referral&utm_campaign=hcu-fork-202612&utm_content=readme-top) · [What this fork changes](#what-this-fork-changes) · [Get started](#get-started) · [Original README](https://github.com/microsoft/Hybrid-Computer-Use#readme)

</div>

## Thank you to the original authors

Hybrid Computer Use (HCU) was created by
[Haoqing Wang](https://github.com/hqhq1025), Xiaoyi Zhang, Sicheng Fan,
Zhexin Zhang, Xinjie Zhang, Jiahao Li, Bin Li and Yan Lu, at Microsoft
Research, Fudan University and Tsinghua University. The idea, the design, the
paper and most of the code here are theirs. Thank you for building it, and for
releasing it as open source so that others can build on it.

This is an independent fork. The original authors have not reviewed or endorsed
it. For the official version, go to
[microsoft/Hybrid-Computer-Use](https://github.com/microsoft/Hybrid-Computer-Use)
and its [project page](https://microsoft.github.io/Hybrid-Computer-Use/).

## What this fork changes

The fork is tuned for Claude Haiku on Linux desktops. The original server and the
tuned one took turns on the same tasks:

| Machine | Tasks | Passed, original → fork | Median time, original → fork |
| --- | --- | --- | --- |
| Apple silicon Mac | six used for tuning | 30 → 30 of 30 | 30.9 → **16.2 s** |
| Apple silicon Mac | six held out | 30 → 30 of 30 | 36.8 → **19.1 s** |
| Cloud machine (x86-64) | six used for tuning | 24 → 24 of 24 | 46.5 → **24.7 s** |
| Cloud machine (x86-64) | six held out | 23 → 23 of 24 | 52.5 → **31.5 s** |

- **Waits end when the desktop is ready**, not after a fixed time. This is the
  largest gain.
- **A new `open` action** starts an application, file, folder or URL in one call.
  It stops the batch if the window in front does not belong to what it opened.
- **Two reliability fixes:** the Thunar file manager no longer freezes on "Create
  Folder…", and a wait no longer ends before a slow page has arrived.

**Limits.** The speed changes are for Linux only; the macOS and Windows providers
are unchanged. Expect less gain on web sites that keep loading data, because only
a local test site was measured. The public tool contract gains one action, so
results from this fork cannot be mixed with results from the original.

The [results page](https://rajeev-sg.github.io/Hybrid-Computer-Use/?utm_source=github&utm_medium=referral&utm_campaign=hcu-fork-202612&utm_content=readme-body) charts the
runs. The [full report](https://github.com/Rajeev-SG/Hybrid-Computer-Use/blob/moonshot/docs/moonshot/REPORT.md)
covers the method, the failures and what did not work.

## Get started

Read the [original README](https://github.com/microsoft/Hybrid-Computer-Use#readme)
first. It explains what HCU is, how it works, how to build it and how to connect
an agent. The same steps work here; clone this repository instead:

```bash
git clone https://github.com/Rajeev-SG/Hybrid-Computer-Use.git
```

The `open` action and the new wait behaviour are described in
[docs/MCP.md](docs/MCP.md).

HCU sends real input to the signed-in desktop. Use a dedicated desktop or a
disposable VM for untrusted tasks.

## Citation and license

If you use HCU in your research, please cite the
[original paper](https://arxiv.org/abs/2610.41432), not this fork.

Released under the [MIT License](LICENSE), like the original. Files adapted from
OSWorld-V2 remain under Apache 2.0; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
