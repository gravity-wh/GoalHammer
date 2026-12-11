"""Tool wrappers: one module per EDA tool family.

A wrapper owns two things and nothing else:

1. the *facts* about a tool installation (binary path, version, license), and
2. the translation from an activity's needs into a concrete command argv.

It does not decide when to run, how to score the result, or how to fix a
failure.  Those belong to the state machine, the evaluator and the agent.

The first wrapper is Synopsys VCS + Verdi, reached through the SSH platform.
"""

from goalhammer.tool.synopsys import SynopsysToolchain, VCSResult

__all__ = ["SynopsysToolchain", "VCSResult"]
