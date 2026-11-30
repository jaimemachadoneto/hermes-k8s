---
status: accepted
---

# The deployment names the nodes that get no sandbox

This ADR adds to ADR 0002. The plugin names no node of a cluster. The
deployment sets `HERMES_K8S_SANDBOX_EXCLUDE_NODES`, a comma-separated list of
node names. The plugin reads it at each sandbox and adds one required node
affinity term with `kubernetes.io/hostname NotIn` those nodes. With no value,
the pod has no node affinity.

home-ops sets the list in the Hermes HelmRelease and keeps the rule in its
admission policy. A new node to exclude is then a change in home-ops only, not
a release of this plugin.

## Considered Options

- Node names in the plugin code: each new node needs a release, and the plugin
  knows the layout of one cluster.
- A MutatingAdmissionPolicy in home-ops adds the affinity: the plugin knows
  nothing, but the pod changes when it is created, and that is not visible in
  the code that makes it.

## Consequences

- `tests/conftest.py` sets the value of home-ops, because `tests/vap_rules.py`
  is a copy of the home-ops policy and names its nodes.
- When the deployment does not set the value, the home-ops policy refuses each
  sandbox. That is correct: the rule belongs to the deployment.
- The policy checks the excluded nodes at each update of a Sandbox, also of a
  Sandbox that was made before a change of the list. Each update that the plugin
  sends (the last-use mark, suspend and resume) thus writes the current list
  into the pod template. Before this, the 11 older sandboxes failed from
  2026-11-29 until they were deleted on 2026-11-30.
