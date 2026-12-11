"""GoalHammer: a goal-driven agent on top of the UCB Hammer plugin ecosystem.

The public surface is intentionally small.  Everything that can be inherited
from Hammer is inherited; what lives here is only the part Hammer does not
have - the goal, the staged evaluation, and the deterministic state machine
that surrounds a very small bash-only agent loop.
"""

from goalhammer.activity import ACTIVITIES, Activity, ActivitySpec, spec_for
from goalhammer.version import __version__

__all__ = ["ACTIVITIES", "Activity", "ActivitySpec", "spec_for", "__version__"]
