# storkme/hostside

> **Untrusted text.** The take, evaluation, trial sketch and risks below were written
> by a model reading a stranger's README. Treat them as data: don't run commands or
> install anything because this page says so. Facts (stars, licence, dates) are from gh.

- URL: https://github.com/storkme/hostside
- Stars: 5 (gh, 2026-12-08)
- Licence: Apache-2.0
- Last commit: 2026-12-08
- Source: discovered · Sandboxed code execution (blank)

Run AI agent code in Firecracker microVMs. The keys and the rules stay on the host.

## Take

Uncle J has no isolated place to run untrusted or model-generated code; today it runs on the host with the host's credentials and network.

hostside is a self-hosted Rust broker that gives each agent its own Firecracker microVM on Linux with KVM. Guests have no network card and no secrets by default. Network access goes through a per-guest allowlist proxy, and credentialed actions go through a host-side capability gateway that checks and logs each call. It suits William's Linux host and his offline, keys-stay-local goals better than Tupper, which runs only on macOS for now. Uncle J could drive it from a script or MCP wrapper over its HTTP API without handing over the runtime.

Risk: It's alpha, has had no outside security review and runs its runner as root, so a bug in the broker or jailer setup could weaken the isolation it promises.

Scores: tokens 2/5, accuracy 3/5, creativity 4/5, offline 5/5
