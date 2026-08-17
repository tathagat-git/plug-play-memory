package agent.permissions

# Default-deny: anything not explicitly allowed below is denied.
default allow = false

# Read-only actions are safe to allow unconditionally.
allow {
    input.action == "read_calendar"
}

allow {
    input.action == "recall_memory"
}

# Actions with real-world side effects require explicit user approval,
# passed in as context by the calling application - never inferred by
# the model itself.
allow {
    input.action == "send_email"
    input.approved_by_user == true
}

allow {
    input.action == "make_purchase"
    input.approved_by_user == true
    input.amount <= 50
}

# Anything touching credentials or destructive operations is never
# auto-allowed by the default policy - override per-agent if you need it.
