# tinytinytpu_co Harness Specification

- **Top module**: `tpu_mac`
- **Invariants**: Preserve port names/widths (`clk`, `rst_n`, `a`, `b`, `acc_in`, `acc_out`) and 1-cycle latency.
- **Target**: Minimize area and improve WNS under `sky130hd`.
