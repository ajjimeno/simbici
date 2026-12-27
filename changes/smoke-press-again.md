---
type: fixed
---
- Ending a ride while the connection had silently dropped (a busy computer or a sleepy tablet) no longer gets lost: the page sends the end again when it reconnects.
- The browser smoke test presses the controller button again when the page missed it while its connection was reconnecting under load.
- The smoke test composites in software too (on WSL a busy GPU stalled the page for seconds) and waits for a removed pacer instead of a fixed 0.6 s.
- The smoke test's road race starts 60 s after it is made (was 25 s: a slow computer reached the waiting room after the gun).
