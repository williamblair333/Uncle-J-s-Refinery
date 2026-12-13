- Usage pause + self-wake (William 12-10: "when claude and agy run out ... stop and prepare ... have a watcher
  wake both of you up"). Mechanism: statusline records rate_limits; prompt hook injects the pause + CronCreate
  wake instruction. Limit: the wake is session-only, so a closed session doesn't wake; the handoff covers it.
