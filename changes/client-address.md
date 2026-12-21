---
type: security
---
- Accounts service, race server and relay: the per-address limits (wrong passwords, sign-ups, reset mails, new rooms...) count an IPv6 visitor by their /64 network, not by the single address, which one connection can change at will. Behind a proxy that adds its `X-Forwarded-For` as a separate header line (HAProxy), the address is the proxy's entry, no longer one the visitor can make up, which also got past address bans.
