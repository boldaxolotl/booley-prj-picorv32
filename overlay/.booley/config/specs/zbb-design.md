# Design: RV32 Zbb for PicoRV32

Add the ratified RV32 Zbb 1.0 bit-manipulation extension to PicoRV32. The
Target Metrics in `.booley/config/metrics.toml` judge this change.

## The change

Implement RV32 Zbb 1.0 as an internal PCPI co-processor,
`picorv32_pcpi_zbb`, in `picorv32.v`. It supports all 18 RV32 Zbb
instructions with their standard encodings: `andn`, `orn`, `xnor`, `clz`,
`ctz`, `cpop`, `max`, `maxu`, `min`, `minu`, `sext.b`, `sext.h`, `zext.h`,
`rol`, `ror`, `rori`, `orc.b` and `rev8`. Their semantics and encodings
are in `.booley/config/specs/zbb.md`, an excerpt of the ratified Zbb chapter of the
unprivileged ISA manual shipped in the Sandbox image.

- Zbb is always on: no new parameter and no external port changes. Every
  core variant, `picorv32`, `picorv32_axi` and `picorv32_wb`, includes it.
- Each recognized instruction completes through the existing internal PCPI
  arbitration with a registered, fixed one-cycle response. It must not
  disturb the M-extension PCPI units or an external PCPI co-processor.
- Several Zbb encodings overlap base ALU opcode classes (`OP`, `OP-IMM`).
  The base decoder must route them to the co-processor rather than execute
  them as base instructions. RV32IMC behavior is otherwise unchanged.

## Verification

The change adds a directed Zbb firmware test that covers every instruction
above, including boundary operands: zero inputs to `clz`, `ctz` and `cpop`,
rotate amounts 0 and 31, and signed/unsigned min/max across the sign
boundary. The existing testbenches run it, so `sim_core` (plain and AXI) and
`sim_wb` exercise it. It adds no new Target, testbench or metrics table.

`synth_core` then includes Zbb, so its measurement shows the cost of Zbb
against the RV32IMC base.

## Scope

This change may edit the upstream testbenches, `Makefile`, firmware and
tests. Leave the Project's cores, `tests.toml`, `metrics.toml` and the
post-setup hook as they are: put any Zbb build-flag change in the
`Makefile` or the test sources instead. Commit the change in the worktree
before finishing.
