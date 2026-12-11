"""Music implementation namespace.

``clone_worker`` is Videl's isolated, per-clone runtime. The sibling legacy
modules are retained as upstream source only; they are never imported or
started by the clone-worker entrypoint. Importing this namespace is safe.
"""
