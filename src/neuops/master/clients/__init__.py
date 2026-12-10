"""Independent HTTP clients for external services used by NeuOps.

Neu Box Worker is accessed through ``master.services.nodes_pool`` because the
node pool owns the Worker connection state.  sub2api is a peer external
service and is kept isolated here: NeuOps only calls its HTTP API, never its
database, process manager, or user tables.
"""
