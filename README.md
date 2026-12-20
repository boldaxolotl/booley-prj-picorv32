# PicoRV32 Booley demo

## Quick start

Needs Booley 0.6.0 or later, Docker and a web browser.
[Install Booley](https://github.com/boldaxolotl/Booley#installation)
(including `booley bootstrap`), then clone both repositories and copy this
repository's `overlay/` into PicoRV32 on a branch of its own:

```bash
git clone https://github.com/YosysHQ/picorv32
git clone https://github.com/boldaxolotl/booley-prj-picorv32
cd picorv32
git switch -c booley-demo
cp -R ../booley-prj-picorv32/overlay/. .
git rm -q picorv32.core
git add -A
git commit -m "Add the Booley demo"
```

The demo's `booley-demo-*.core` files hold its Targets. They replace
PicoRV32's own `picorv32.core`, which FuseSoC rejects and whose Targets use
Icarus Verilog.

On Booley 0.5.x, follow
[the `booley-0.5` README](https://github.com/boldaxolotl/booley-prj-picorv32/blob/booley-0.5/README.md)
instead.

Every Sandbox offers both Claude Code and Codex; in T3 Code you choose Claude
or Codex per thread. Sign in to at least one Agent CLI first (for example,
`codex login` or an OpenAI API key, or Claude Code / an Anthropic API key).
Unpinned Specialists run on whichever CLI is signed in; to pin a Specialist to
a specific CLI, add a `[models]` entry in `.booley/config/booley.toml`.

Initialize the project on the host:

```bash
booley init
```

`booley init` replaces the demo's `auth = "visitor"` in
`.booley/config/booley.toml` with your agent sign-in choice, detected from your own
logins. Review the change and commit it:

```bash
git diff
git commit -am "Record my Booley agent setup"
```

Start the Sandbox:

```bash
booley session up
```

It prints a pairing link. Open it in a browser on this machine within 5
minutes: T3 Code, Booley's user interface, opens with the `picorv32` Project.
Start a thread on the main checkout and choose Codex or Claude.

In that thread's terminal (a container terminal), build the generated
firmware and run the deep Doctor gate:

```bash
bash .booley/config/hooks/post-setup.sh
booley doctor --deep
```

There shouldn't be any Doctor warnings. The demo sets `[sandbox] memory =
"8g"`, which fits most laptops. If Doctor warns that `[sandbox].memory` plus
swap is more than your machine has, lower `memory` in `.booley/config/booley.toml`.
For any other warning, type `/booley-heal` in the thread.

## Try the demo

Run Flows one at a time, hand the agent the prepared Zbb change, then
experiment on your own.

### In a hosted session

The hosted demo opens this Project in T3 Code on a Fly.io machine, with no
setup on your side. It differs from a local run in three ways:

- **Model.** The agent runs on a sponsored model through the Booley demo
  gateway, so you need no account or key. Your prompts go to OpenAI through
  the gateway.
- **Time.** A session has a time limit and ends early after a stretch with no
  activity. Click **Session clock** in the thread details panel (the list
  button at the top of the thread) to see the time left; it warns you before
  the end. When it ends, the machine and everything in it are wiped.
- **Own key.** To use your own Anthropic or OpenAI API key instead, run
  `booley-demo-own-key` in a T3 Code terminal and read its notice first.
  Signing in with a Claude plan or ChatGPT is not available.

The steps below fit in one session: the main event took about 10 minutes on
the sponsored model in our test. The project's own `README.md` is
PicoRV32's; this page is the demo's guide, so keep it open in another tab.

To read the code, open the right panel (the rightmost button at the top of
T3 Code): **Files** browses and opens the project's files, and **Diff** shows
what a thread changed against `booley-demo`. The agent's answers link the
files and reports they mention.

### 1. Run things yourself, then ask the agent

First run Booley's own commands in a T3 Code terminal (a container
terminal), one at a time:

```bash
booley targets                          # the Project's Targets
booley flow sim --target sim_core       # simulate the core
booley flow synth --target synth_core   # synthesize it: area and timing
booley cheat                            # the quick reference
```

Then, in a T3 Code thread on the main checkout, try these, one at a time:

> Check the project status and explain the available Targets.

> Run the sim_core simulation.

> Show me the first few instruction fetches on the memory interface in the
> sim_core waveform.

> Synthesize synth_core and report its area and maximum clock frequency.

The agent runs Booley Flows for each request, so the answers come from real
tool runs rather than guesses. It reads the waveform itself with `bwave`; ask
it to show you the signals and it opens a waveform view in the preview panel.
To see the runs as they happen, open the thread details panel (the list button
at the top of the thread) and run
**Booley Dashboard** from its project scripts; in a hosted session it is in
the menu next to **Session clock**.

### 2. Main event: add a RISC-V extension and measure it

Now hand the agent a real CPU change: add the RISC-V Zbb bit-manipulation
extension (18 instructions such as `clz`, `cpop`, `rev8` and `rol`) to
PicoRV32. What to build, and which tests to add, is in the design file
`.booley/config/specs/zbb-design.md`.

You accept the change by its numbers, not by the agent's word. The demo's
`.booley/config/metrics.toml` fixes them in advance: `lint_core` lints with no
error, every simulation test passes, and `synth_core` reports its area and
timing. Booley's own code runs the measurement, not the agent: every Flow,
in a clean checkout of the commit, the same way each time.

In T3 Code, start a new thread on a new worktree, so `booley-demo` stays
untouched: T3 Code creates the worktree and its branch, and Booley prepares
it, post-setup hook included. Then ask:

> Implement the design in .booley/config/specs/zbb-design.md. Zbb may cost at most
> 11% more cells and 5% more critical-path delay on synth_core. Measure the
> base first, then give me a Measured Commit.

The agent works on its own: it writes the RTL, firmware test and testbench,
runs the Flows, and fixes what they find. When a bound is unmet, it fixes the
design and measures again. It took about 10 minutes in our test of the hosted
demo; a local run uses your own ChatGPT or Claude plan.

Follow along on the Booley Dashboard: pick the thread's worktree to see every
Flow run, and the `J-MEAS` Job while a measurement runs.

At the end the agent gives you the **Measurement Report**: a verdict line,
each metric with its value and bound, and a Δ column against the base. A
green header means every bound is met and the commit is Measured. The
Δ column is where you check the 11% and 5%.

To have the RTL checked against the ratified Zbb chapter as well, ask:

> Check picorv32.v against .booley/config/specs/zbb.md.

The Reviewer reports what the RTL does that the spec doesn't ask for, or
misses, and the agent fixes the findings you choose.

The work stays on the worktree's own branch; merging it is your call.

See [Metric-Driven Development](https://github.com/boldaxolotl/Booley/blob/main/docs/user/METRIC-DRIVEN-DEVELOPMENT.md)
in the Booley docs for writing `metrics.toml`, relative targets and reading
the report.

### 3. Build whatever you want

Some ideas to try next:

- Add a custom instruction, such as a one-cycle CRC-32 step, and firmware
  that uses it to checksum a buffer.
- Add a peripheral on the memory bus, such as a UART or a GPIO block, and
  firmware that drives it.
- Make the core smaller or faster.
- Strengthen the verification: more tests, coverage, or a stricter
  testbench.
- Delete PicoRV32 and build your own design from scratch. The agent updates
  the `booley-demo-*.core` Targets to match.

For a bigger change, write the design down in a Markdown file first and
point the agent at it, as the Zbb change does.

## About this demo

The demo IP is [PicoRV32](https://github.com/YosysHQ/picorv32), Claire Wolf's
open-source RISC-V CPU core. Its small, area-optimized, straightforward
multi-cycle architecture keeps the RTL approachable and lint, simulation, and
synthesis runs fast while still exercising Booley on a real design.

This repository is both a runnable Booley demo and a reference for configuring
Booley projects.

The demo's Booley files live in `overlay/`: the `.booley/` Booley Directory,
the `booley-demo-*.core` Targets at the Project Root, and
`picosoc/FUSESOC_IGNORE`, which keeps the upstream PicoSoC cores out of
Target discovery. The Quick start commits them on the `booley-demo` branch,
so no upstream file changes. Setup adds only ignored files and local guidance
links, and records your agent sign-in choice in `.booley/config/booley.toml`, which
the Quick start has you commit.

## Targets

| Target | Flow | Top | Configuration |
|---|---|---|---|
| `sim_core` | Verilator simulation | `picorv32_wrapper` | RV32IMC; `main` and randomized AXI tests |
| `sim_wb` | Verilator simulation | `picorv32_wrapper` | RV32IMC Wishbone regression |
| `sim_dhry` | Verilator simulation | `testbench` | RV32IM Dhrystone benchmark |
| `lint_core` | Verilator lint | `picorv32_axi` | RV32IMC wrapper |
| `synth_core` | Yosys + OpenROAD synthesis | `picorv32` | RV32IMC, 10 ns SDC |
| `fpga_core` | Vivado implementation | `picorv32_axi` | RV32IMC, Kintex-7 `xc7k70t-fbg676`, 10 ns XDC, out of context |

`testbench_ez.v` is intentionally excluded because it has no self-checking
verdict. The Dhrystone run is metric-based: completion is recognized by its
`DMIPS_Per_MHz:` score line rather than a self-checking pass message.

For a description of Booley's project configuration and files, see
[CONFIG.md](https://github.com/boldaxolotl/booley/blob/main/docs/user/CONFIG.md).

## Optional: make Vivado available

The host-provisioned Vivado flow itself is supported only on Linux x86-64.

The FPGA Target requires a Linux Vivado 2025.2 or later installation. The
`--source` path is the release root containing `Vivado/bin/vivado` and the
sibling `tps/` directory, not the `Vivado/` directory itself.

Register an installation once per host, then grant this exact project clone
access to it:

```bash
booley eda installation register vivado_2025_2 \
  --kind vivado \
  --source /path/to/Xilinx/2025.2

booley eda grant add "$PWD" \
  --kind vivado \
  --installation vivado_2025_2
```

The checked-in configuration leaves the FPGA Flow disabled and does not request
Vivado. To opt in, enable `[flows.fpga]` and add an `[eda.vivado]` block with
`provisioning = "host"`. Use the host registration and project grant above;
do not add host paths or license variables to the project configuration. A
floating-license profile, if required, is registered and granted separately by
the host administrator.
