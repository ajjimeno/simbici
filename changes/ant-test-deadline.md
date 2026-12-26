---
type: fixed
---
- Tests: the ANT+ pairing test over the websocket waits at most 15 s for each step (it hung a Windows CI run for 40 minutes), and the fake trainer keeps broadcasting while it waits, as a real one does.
