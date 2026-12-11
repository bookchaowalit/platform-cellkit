# SPEC-006 API graceful shutdown

Cell operators can configure the stock `<cell>-api` entry point to let active HTTP requests drain after `SIGTERM`. The deployment platform owns the outer process termination deadline.

| ID | Acceptance | Evidence |
| --- | --- | --- |
| AC-01 | If `CELL_GRACEFUL_SHUTDOWN_SECONDS` is absent, the stock entry point keeps Uvicorn's existing shutdown behavior. | Server entry point tests |
| AC-02 | If the setting is an integer from 1 to 300, the stock API passes it to Uvicorn as its graceful shutdown timeout. An empty, non-integer or out-of-range value fails startup without logging the supplied value. | Server entry point tests |
| AC-03 | After `SIGTERM`, a request already in flight can finish within the grace period. Uvicorn cancels outstanding asynchronous request tasks after the period. | Local subprocess tests with real HTTP and `SIGTERM` |

Set the provider's outer termination deadline longer than the Uvicorn timeout. A rollout starting point is 20 seconds for Uvicorn and 30 seconds for the host. Verify these values with a real rollout on a non-production service before adoption. Cancellation of an asynchronous request task does not guarantee interruption of synchronous worker code, a database transaction or an external side effect. The host retains the outer deadline for the process.
