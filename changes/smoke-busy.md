---
type: fixed
---
- The page no longer stops starting up when one of its first requests fails (seen on a very busy computer): routes, workouts, settings and the group list each try again a few times.
- Browser smoke test: waits scale with how busy the computer is (`--slow`, by default from the load per CPU), so it can pass on a busy machine.
