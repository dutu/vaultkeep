# Service operation

## Units

Each canonical YAML path has one explicitly installed monitor service:
`vaultkeep-trigger@<yaml-filename>-<path-hash>.service`, stored in
`${XDG_CONFIG_HOME:-<account-home>/.config}/systemd/user/`. It runs
`/usr/local/bin/vaultkeep --user --config <job.yaml> [--param ...] trigger monitor --expected-identity <execution-hash>`, with
restart-on-failure, journald output, and `UMask=0077`.

The installer supplies the shared `/etc/systemd/user/vaultkeep-trigger-exec@.service`
worker template. It uses `Type=oneshot`, `Restart=no`, `TimeoutStartSec=infinity`,
`UMask=0077`, and `ExecStart=/usr/local/bin/vaultkeep --user trigger exec-worker %i`.
Workers remain independent of monitor stop/restart. Do not add monitor lifecycle
dependencies or enable individual attempt instances.

These command paths are the installation defaults. With a [custom installation layout](../maintenance.md#installation-layout-and-custom-paths), both monitor services and the shared worker template use the configured stable command path.

Only a monitor submits workers, via
`systemctl --user start --no-block vaultkeep-trigger-exec@<identity>_<attempt-uuid>.service`.
The shared template reads frozen requests, so it takes no current configuration. The internal
worker validates its namespace and attempt UUID before reading state; it never infers
request paths from arbitrary strings. Its backup child still reads the selected job
file at execution time, as described below.
Installing Vaultkeep starts/enables no monitor. The explicit per-job `trigger install`
command creates and enables that job's monitor; `update` refreshes and restarts it.
`disable` and `remove` preserve recovery evidence and never stop workers.
Monitor stop requires the installed execution identity’s free backup lock, verified
worker inactivity, and no unreconciled attempt or blocked recovery state.
For `disable` and `remove`, a pending request or unknown latest attempt requires
`--force`. The command cancels pending requests only after stopping the monitor
and rechecking worker activity while holding the monitor and backup locks.
Recorded attempt outcomes remain available for review.
The unit persists the original job ID, effective parameters, and pinned execution hash.
`disable` and `remove` recover that identity without reading YAML; see the
[CLI recovery behavior](../cli.md#service-management).

## State and runtime locations

Each job has a fixed recovery root:
`<account-home>/.local/state/vaultkeep-trigger/jobs/<identity>`. Account home comes
from the operating-system record, independently of `HOME` and `XDG_STATE_HOME`.
The identity is the existing Vaultkeep 16-hex hash of canonical configuration path,
job ID and selected runtime parameters. Directories use `0700`, files `0600`.

```text
<job-state-root>/
  instances/<job-id>.json
  blocked/<job-id>.json
  attempts/<attempt-uuid>/
    request.json
    launch.json
    receipt.json
    log.txt
```

The monitor lock is
`<XDG_RUNTIME_DIR>/vaultkeep-trigger/jobs/<path-hash>/monitor.lock`. Lifecycle commands
serialize using `service.lock` alongside it. Each monitor reconciles only its selected
execution namespace. Duplicate monitors for the same canonical YAML path are refused,
including foreground invocations with different parameters. Different paths can run concurrently.

The backup child receives the user's original `XDG_RUNTIME_DIR`, so its normal job
lock is shared with manual and timer-driven backups. Changing the job ID/parameters creates a new execution identity: use `trigger update`
to perform the safety-checked transition at the same service name. Moving the YAML
also changes the service identity; remove the old installation first. Existing recovery
evidence is never moved or deleted.

The worker's VaultKeep child environment is frozen in its request: `HOME` is the
account home; absolute `XDG_STATE_HOME`/`XDG_CACHE_HOME` values are kept, otherwise
account-home defaults are used; `XDG_RUNTIME_DIR` remains the user's runtime directory;
`PATH` is fixed to `/usr/local/bin:/usr/bin:/bin`; `LANG` is copied if present. Arbitrary
service/shell variables, including credential variables, are not passed through.
Review hooks, helper executables, and credentials under this environment. Shell checks
use the invoking shell's selected environment; the real monitor uses its service
environment, so both must agree on relevant XDG paths.

Only paths/settings are frozen: replacing the VaultKeep binary, changing a job file,
or retargeting a symlink can change a later invocation. Do not replace installation
files under active workers; follow the [update procedure](../../README.md#update-the-application).

## Internal constants

These are not user configuration. They are documented here so operators can reason about
timing:

| Constant | Value | Effect |
| --- | ---: | --- |
| Blocked-wait default | 3600 s | One wait notification when a pending request waits behind an attempt that has no frozen deadline. |
| Consecutive-rejection escalation | 5 | One best-effort escalation at the fifth consecutive proven submission rejection. |
| Contention retry delay | 30 s | Minimum delay before retrying a deferred (exit 10) or proven-rejected request. |
| Diagnostics cap | 256 KiB | Combined stored child output per attempt; stdout is always drained. |
| Completed-attempt retention | 50 | Most recent cleanup-eligible completed attempts per instance. |
| Uncertain-history cap | 20 | Completed, reconciled, summarized `result_unknown`/`outcome_unknown`/`blocked` records per instance, within completed-file retention. |

The history cap never authorizes deleting active or unresolved recovery records. If a
bound cannot be enforced because protected records must be retained, the affected
instance's dispatch is blocked instead of deleting recovery evidence.

Proven pre-queue rejections are summarized and eligible for completed-record cleanup;
their per-request rejection count and notification decisions survive detailed history
expiry. Receipt presence alone does not make a still-running worker eligible for cleanup.

Notification markers for expired detailed history are pruned after cleanup. Decisions
needed by retained attempts, active/blocking attempts, pending requests, and the current
request's rejection bookkeeping remain protected. Necessary safety summaries survive
detail and marker expiry.

These bounds apply to detailed attempt directories. Persisted instance summaries are
not pruned by the same caps. Dispatch is currently held when more than 70 protected
records are associated with an instance; this check preserves records rather than
deleting them. A history-bound hold is logged; it does not create the persistent
state-error diagnostic used for `dispatch blocked` in status.

The blocked-wait default applies only when the blocking attempt's frozen request has
no deadline. Otherwise its overdue alert covers the wait. A persistent marker prevents
another wait alert behind the same attempt even if pending work is cleared, replaced,
or recovered after restart.

Child diagnostics share the combined 256 KiB cap across stdout and stderr. The final
nonblank stdout line is independently limited to 4096 bytes; an oversized line yields
no result marker rather than parsing a misleading truncated suffix. Both streams are
drained even after the storage cap is reached.

## Deployment checks

Before enabling automatic backup for an instance:

1. Verify the installed wallet's identity, explicit data-directory evidence, metadata
   accessibility, and every source writer using the [process checklist](process-detection.md#validation-before-enabling).
   Passing `vaultkeep validate` does not perform this review.
2. Review the VaultKeep YAML job and runtime parameters, source scope, distinct effective
   destination roots, hooks/credentials, and external timers/direct runs. Compare the
   service and interactive runtime/cache namespace so VaultKeep's locks are shared.
3. Check the actual installed VaultKeep version and validation/CLI contract. A version
   match alone does not prove reviewed behavior. Check the
   [CLI contract](../cli.md) and Trigger's
   [execution boundary](../design/trigger.md#backup-execution-boundary).
4. In a separately scoped disposable deployment, exercise the static worker template
   with a fake job: queued/activating states, receipts, failed or absent units,
   rejection diagnostics/codes, and monitor-independent lifetime. Confirm the deployed
   systemctl start codes rather than using its service-status exit table. The current
   adapter classifies codes 4/5/6 as rejections without validating diagnostics, so these
   semantics are an explicit deployment assumption.
5. Verify optional notifications, logout/user-manager lifetime, and shutdown behavior.
   Keep production instances disabled until the relevant gates are met.

There is no built-in deployment-test or dry-run-backup command. Automated tests mock
service operations; live unit validation remains open. `vaultkeep validate`
does not substitute for a real worker exercise.

### Systemctl start rejection mapping

Use the exact `systemctl --user start --no-block <unit>` command when validating
rejections; the manual's service-status code table is not a start-command mapping.
In the reviewed systemd v257 source, `translate_bus_error_to_exit_status()` maps
`BUS_ERROR_NO_SUCH_UNIT` to `EXIT_NOTINSTALLED` (5), access-denied and related
transaction refusals to `EXIT_NOPERMISSION` (4), and `BUS_ERROR_LOAD_FAILED` to
`EXIT_NOTCONFIGURED` (6). See the
[systemctl error mapping](https://raw.githubusercontent.com/systemd/systemd/v257/src/systemctl/systemctl-util.c)
and [exit-code definitions](https://raw.githubusercontent.com/systemd/systemd/v257/src/shared/exit-status.h).
Verify both diagnostics and codes on the deployed version. The current adapter
classifies these codes without validating diagnostics; numeric codes alone do not
prove rejection before queueing. Generic failure, timeout, and a lost bus response
do not authorize replay. See the [recovery rules](recovery.md#retries).

Also verify queued-start and oneshot states, absent-unit reporting, receipt durability,
failed-unit cleanup, and monitor-independent lifetime against the deployed systemd
version. The reviewed v257 references are
[service semantics](https://raw.githubusercontent.com/systemd/systemd/v257/man/systemd.service.xml)
and [unit collection](https://raw.githubusercontent.com/systemd/systemd/v257/man/systemd.unit.xml).

## Inspect workers without discarding evidence

```sh
systemctl --user list-units --all 'vaultkeep-trigger-exec@*.service'
systemctl --user list-jobs --no-pager
journalctl --user -u 'vaultkeep-trigger-exec@*.service' -n 100 --no-pager
```

For a particular attempt, combine the execution identity (shown in verbose status and
the state path) with its attempt UUID from `status` to select
`vaultkeep-trigger-exec@<identity>_<attempt-uuid>.service`. `Type=oneshot` can remain `activating`
for the whole backup. Submission success is not completion. Even a receipt does not
release its slot until both the worker and queued job are confirmed gone. Reconcile
evidence before a manual `systemctl --user reset-failed <unit>`; the monitor does not
currently reset failed units automatically.

Raw child diagnostics and captured job-validation output are not guaranteed to be
redacted. Review them before sharing or publishing them.

## Lifecycle limits

An executing worker survives a **monitor restart** through independent systemd
supervision. That is different from surviving logout, user-manager termination, or host
shutdown. These units do not keep the user manager alive after logout and do not
provide host-shutdown completion guarantees. A user-manager stop or host shutdown can
interrupt work; preserve state and let recovery reconcile it on the next start.

Inspect lingering, a separate system deployment choice, with:

```sh
loginctl show-user "$(id -un)" --property=Linger
```

If continuous operation after logout is required, an administrator/user may explicitly
configure `loginctl enable-linger "$(id -un)"` under the host's policy. This keeps the
user manager available beyond login sessions, but does not guarantee a graphical
notification session or survival of host shutdown. Trigger does not configure it.
Validate the selected session/lifetime behavior before production use.

[User guide](../../README.md#trigger-operation-and-health)
