




# Control System Safety — Control System

When writing Python code that interacts with the control system, you MUST use
the `osprey.runtime` API. Direct use of Control System libraries is **prohibited** because
it bypasses safety layers (limits checking, write verification, approval).

### Allowed

```python
from osprey.runtime import read_channel, write_channel
value = read_channel("SR:DIAG:BPM:01:POSITION:X")
write_channel("SR:MAG:QF:01:CURRENT:SP", 150.0)
```

### Prohibited


```python
# DO NOT use any direct hardware library calls — they bypass safety controls
# All reads and writes must go through osprey.runtime
```


### Why This Matters

The `osprey.runtime` API enforces:
1. **Channel limits** — prevents out-of-range writes (channel_limits.json)
2. **Write verification** — confirms the control system accepted the value
3. **Human approval** — routes writes through the approval workflow
4. **Audit logging** — records all operations for traceability

Direct Control System calls skip all of these protections.

## Write Operations

For scripts that write to the control system, use the `execute` MCP tool directly
with `execution_mode: "write"` —
the `execute` tool defaults to readonly mode, which blocks write operations.
