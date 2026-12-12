"""Report builders: turn releases plus a plan into the assignment's tables.

`simflow` produces the functional/accuracy/cycle side, `repoflow` the area,
clock and power side.  Neither alone can fill 表2 — this package is where the
two halves are joined, so no number is retyped by hand.
"""

from goalhammer.report.table2 import (  # noqa: F401
    TableError,
    build,
    load_plan,
    to_markdown,
    write_csv,
)

__all__ = ["TableError", "build", "load_plan", "to_markdown", "write_csv"]
