## 2026-12-22 — agy's file guard says where check scripts may go

When agy's guard blocks a write to a script, the message now adds that a throwaway check script can go under `/tmp`. That was already allowed; agy just wasn't told, and a review job lost four checks that way. What the guard allows and blocks hasn't changed.
