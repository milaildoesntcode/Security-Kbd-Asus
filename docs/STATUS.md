# Current Repository Status

**Updated:** 2026-12-24
**Active / deployed version:** `v1.0.0` (commit `241f0d7`, tag `v1.0.0`)
**Current `master`:** v1.0.0 code (PR #3 reverted in commit `d1d3cb2`)

## Plain-English summary

The hardening update from PR #3 (`41bfd32`, *"Fix review findings in daemon, GUI, installer and docs"*) was installed and tested on the maintainer's workstation on 2026-12-24. It passed every component-level check, but **failed the end-to-end test that matters most**: running `sudo` no longer changed the keyboard color, and the indicator stayed green while it could not see sudo events.

The cause was environmental — an unrelated container (`ac-world`) was flooding systemd's journal with roughly 5 million lines every 30 seconds, causing journal rotation/vacuuming every few seconds and discarding sudo events faster than the daemon's `journalctl -f --after-cursor` follower could read them. That same event-stream dependency exists in v1.0.0, so this is **not a regression introduced by PR #3**, but it did expose a real product gap: the indicator fails open (green = "all clear") when its sudo event stream is lost.

Because the new version was not acceptable in day-to-day use, the installed system was rolled back to v1.0.0 and PR #3 was reverted on `master` using a normal commit (`git revert -m 1 41bfd32`). No history was erased; PR #3's commits remain in the git history and can be re-applied with `git revert d1d3cb2` once the event-stream resilience gap is addressed.

## Test outcome at a glance

| Test area | Result |
|---|---|
| Static checks (Python compile, shell syntax) | Pass |
| Install over v1.0.0, config preservation, systemd sandboxing | Pass |
| Daemon unit / integration suite | Pass (78/78) |
| Live HTTP control API + security checks | Pass (20/20) |
| GUI launch + config / HTTP helper checks | Pass |
| Real `sudo -i` → red, `exit` → fade, service stop → white `stopped` | Pass |
| **Real `sudo` → orange flash → fade → green (core function)** | **FAIL** |
| **Sustained sudo detection / journal follower resilience** | **FAIL** |

See [docs/TEST_REPORT.md](TEST_REPORT.md) for the full professional test report, evidence, product findings, and recommendations.

## Known behaviors of the active v1.0.0

v1.0.0 is the released version tagged `v1.0.0`; it retains its original characteristics and limitations (including `cmd=1` BIOS-saving writes on each color change, green `normal` on daemon exit, `sudo su`-only interactive root shell detection, and no systemd sandboxing on the service unit). The original [README.md](../README.md), [CHANGELOG.md](../CHANGELOG.md), and [docs/PROTOCOL.md](PROTOCOL.md) describe this version accurately.

## Re-applying PR #3 later

If the journal-follower resilience and fail-open status issues are fixed (see finding F3 in the test report), the hardening work can be restored with:

```bash
git revert d1d3cb2
```

That creates a normal commit re-applying `41bfd32` on top of current `master`, without rewriting history.
