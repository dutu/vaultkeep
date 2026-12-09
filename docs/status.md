# Job status

Use the same mode, YAML path, and runtime parameters as the backup invocation:

```sh
vaultkeep --user --config JOB.yaml status
vaultkeep --user --config JOB.yaml status --verbose
vaultkeep --user --config JOB.yaml --param repo=nas-a status --json
sudo vaultkeep --config /etc/vaultkeep/jobs/app.yaml status
```

For an enabled Trigger, `trigger.params` supplies the default parameter selection;
explicit `--param` values override it, as with job validation. Direct manual runs
still require their parameters explicitly.

Status reads local execution evidence and systemd information. Sources, destination
mounts, archive tools, and hook executables do not need to be available. It creates
no files, takes no execution or monitor locks, changes no timestamps, and never
reconciles requests or repairs records. Reports are snapshots; execution can change
during or after inspection. An idle report is not permission to start a writer.

## Invalid configurations

The `Configuration` section, shown when invalid or with verbose output, reports installed-schema and runtime-parameter validation
as `VALID` or `INVALID`, with individual error paths and messages. It does not check
runtime backup prerequisites; use `validate` for that.

With invalid job settings, status inspects verified Trigger installation metadata using
the canonical YAML path. The original job ID and parameters remain available even
when YAML is malformed, unreadable, or missing. When current backup identity fields
cannot be read, backup evidence is reported for that installed selection; Schedule
identity is not inferred from Trigger metadata. Without a verifiable installation or
recognizable current backup identity, status fails safely.

Monitor diagnostics include the stable path-derived service name. When the desired
execution identity differs, `UPDATE REQUIRED` includes installed and desired execution
identities and parameters; run `trigger update` after validating the desired settings.
Legacy service diagnostics request migration, and conflicting services require explicit
safe resolution. Status never migrates services or changes recovery state.

Recovery reports show actual systemd enablement, with `UNKNOWN` for unverified ownership
or unavailable systemd. Application observations remain `UNKNOWN`. A monitor waiting for
automatic restart is `RESTARTING`; `Last exit` shows its exit code when available.
Use [Trigger disable/remove](cli.md#service-management) to stop verified automation,
then fix and validate the job before enabling it again. Schedule recovery retains its
existing requirement for recognizable YAML identity and parameters.

## Backup

Backup is always present. Manual `run`, systemd timers, and Trigger workers all use
the same execution lifecycle, lock, progress stream, and completion evidence.

| Activity | Meaning |
| --- | --- |
| `RUNNING: <phase>` | The job lock, execution identity, live process identity, and fresh progress agree. |
| `FINISHING` | The owning process finished its phase stream and is recording its outcome. |
| `IDLE` | The job lock is reliably free, independently of execution history. A job that has never executed is idle. |
| `UNKNOWN` | Lock ownership cannot be established, the execution changes during inspection, or a held lock lacks verified process identity and fresh, consistent progress. |

The first elapsed time is time in the current phase; the second is total execution
time. Phases include preparation, source discovery and hashing, archive creation,
verification, finalization, state persistence, retention, hooks, and failure handling.
Updates occur on phase changes and every ten seconds. Progress older than thirty
seconds does not establish activity. Telemetry is best-effort and cannot fail a backup.

`Previous backup` describes the preceding execution attempt independently of the
current phase. It is not a claim that a new backup archive was created on every run.

| Result | Meaning |
| --- | --- |
| `SUCCESS` | The execution created an archive and completed its remaining lifecycle. |
| `UNCHANGED` | The execution completed without needing a new archive. |
| `FAILED` | Execution failed, including source/offline validation, finalization, required state persistence, or hooks. An archive may already have been committed. |
| `INTERRUPTED` | A caught termination or interruption ended execution. |
| `UNKNOWN` | Completion cannot be established; for example, the process was killed or completion persistence failed. |
| `NONE` | No previous execution evidence is available. |

Completion time and duration are shown when known. Human output shows completion
time in the local time zone, including its abbreviation; JSON retains the recorded
timestamp. Failed, interrupted, and unknown
previous executions show `Log` in normal output whenever the log is available;
`--verbose` adds log excerpts and detailed diagnostics. Failures also include an exit
code or signal and a concise reason. Atomic-rename
errors are finalization failures. A post-commit failure preserves the committed
archive; check it rather than assuming it is absent or corrupt. Archive manifests
and archive state remain the source of facts about the last successfully created
backup. An active execution does not hide the preceding result.

If archive cleanup also fails during an interruption, the result remains
`INTERRUPTED` and retains its interruption exit code and signal. The execution log
reports cleanup failures, including any private plaintext TAR that could not be removed.

Stale progress cannot override a completion record. A released lock or a finished
progress stream alone does not establish success or failure. Missing completion
evidence remains unknown, with no invented completion timestamp. Status never
reconstructs results from destination contents or Trigger receipts.
An idle job can therefore have a previous result of `UNKNOWN`. If history is missing
but the lock stamp identifies a prior execution, its outcome is `UNKNOWN`, not `NONE`.

The engine keeps private `execution.json`, `progress.json`, and `execution.log` in
the selected job's local state directory. The log rotates at 64 KiB with one retained
segment. Use `status --verbose` to show the selected execution-record path and up to
ten diagnostic log lines, each bounded to 500 characters. `logging.level: debug` also
enables these diagnostics. Inspect the displayed log for full retained context. Logs can
contain sensitive operational details; review before sharing.
Older Trigger receipts can exist without common execution records, for example if
those attempts preceded common execution reporting. `NONE` reports the absence of
execution evidence, not proof that no backup ever ran. For unexpected missing results,
use `--verbose` to check the execution-record path and retained logs. Check that the
mode, YAML path, runtime parameters, and XDG state environment match the execution.

## Trigger

Shown when the job configures application monitoring, including a disabled trigger,
or retains monitoring/recovery evidence. An unused `trigger: {enabled: false}`
placeholder is omitted.
Inspect this section as the non-root application owner with `--user`.

- `Status` reports configured enablement.
- `Monitor` reports service/lock health and the age of the last update. A held lock
  with stale updates is `UNKNOWN`; it does not prove a responsive monitor.
- `Application` uses `RUNNING`, `HAS STOPPED`, `CONFIRMING STOP`,
  `NOT RUNNING`, or `UNKNOWN`. Fresh observations must belong to the current
  monitor session and configuration. `RUNNING` includes observation recency.
  `NOT RUNNING` means the application is reliably observed stopped with no shutdown
  confirmation in progress. Retained requests, attempts, and recovery records do not
  override that observation. `HAS STOPPED` requires a confirmed shutdown transition
  in the current session; after a monitor restart, fresh stopped observations report
  `NOT RUNNING` until a new shutdown transition is confirmed. `CONFIRMING STOP`
  covers shutdown confirmation; `UNKNOWN` covers unreliable, stale, ambiguous, or
  unavailable observations.
- `Dispatch` describes requests and worker orchestration: idle, pending, active,
  awaiting reconciliation, blocked, or unknown. Pending requests and worker health
  remain separate from actual backup activity.
- `Health` reports `OK`, `WARNING`, or `UNKNOWN` independently of enablement.
  The latest recorded Trigger attempt determines any outcome warning. A newer
  successful Trigger attempt clears an earlier failure or unknown outcome from
  current health. **Latest Trigger attempt** shows the recorded outcome for that
  mechanism. Monitor and dispatch problems are evaluated separately. For a
  warning about an attempt, status shows the issue and reason. Verbose status
  includes the attempt ID and when the outcome was recorded, when available.
- Diagnostics retain rejected submissions, final-recheck blocks, uncertain dispatches,
  and unknown worker outcomes. A blocked final recheck did not start a backup.
  Application restarts or monitoring gaps do not independently classify archives.

Verbose and debug details include monitor service and state paths, observations, and arming
state. Request, launch, receipt, and capped child logs remain Trigger recovery
evidence. Status reads them without adopting attempts or releasing active slots.
See [Trigger recovery](trigger/recovery.md) and [troubleshooting](trigger/troubleshooting.md).

## Schedule

Shown when scheduling is configured with an interval or enabled. It reports configured
enablement, installed timer information, timer health, actual systemd enablement,
and the next execution when the manager provides one. For installed timers it
also shows whether the backup service is idle, pending, running, or unknown.
**Latest job backup** comes from the existing execution history for the selected
job and parameters. It can reflect a manual, scheduled, or triggered execution.
A failed timer is a scheduler problem, separate from the last backup result.

`schedule next` remains available for a standalone next-run query; schedule lifecycle
actions remain `install`, `update`, `disable`, and `remove`.

## JSON

The human report and JSON use the same collected interpretation. The JSON object has:

| Field | Value |
| --- | --- |
| `schema_version` | `2` for this job-status schema. |
| `job_id` | Selected YAML job ID. The YAML path, mode, and runtime parameters select the storage namespace. |
| `configuration` | `status` (`VALID` or `INVALID`) and `errors`, each with `path` and `message`. |
| `backup` | Always present: `activity`, `current`, `previous`, and `diagnostics`. |
| `trigger` | Present when configured/retained or during user-mode recovery inspection; enablement, monitor and application state, dispatch and diagnostics. |
| `schedule` | Present when configured or during recovery inspection. Includes timer state, service `execution` when inspected, `latest_job_backup`, and diagnostics. |

`backup.current` is null without verified live progress. Otherwise it contains
`execution_id`, `phase`, `started_at`, `phase_started_at`, `phase_elapsed_seconds`,
and `elapsed_seconds`. Durations are numbers in seconds.

`backup.previous` is null without execution evidence. Otherwise it contains
`execution_id`, `started_at`, `result`, `completed_at`, `duration_seconds`,
`exit_code`, `signal`, and `reason`, plus `log_path` when available. Unknown facts
are null; an uncertain execution has result `UNKNOWN`, never an assumed success.
Verbose and debug reports can add `backup.details`, `backup.diagnostic_tail`, and
`trigger.details`.

Trigger fields include `enabled`, `monitor`, `monitor_updated_seconds_ago`,
`application`, `application_detail`, `dispatch`, `pending_request_id`,
`active_attempt_id`, `latest_attempt`, `health`, `issues`, and `diagnostics`. Each issue has a
`message` and `reason`. With `--verbose`, it also includes `attempt_id` and
`recorded_at` when available. A root-mode inspection reports
Trigger as unknown with an instruction to inspect the owner's user-mode job.
Worker and dispatch-age fields are included when observed.
Recovery inspection adds `last_exit` when systemd provides it. Its automation `enabled`
fields reflect actual systemd enablement and are null when unverified. Normal reports
retain configured enablement. Recovery reports can omit unavailable observation and
observation fields; backup history remains independent of configuration validity.

`destination` is a best-effort metadata inspection with `unresolved_suspects`,
`cleanup_pending`, and `diagnostics`. Each suspect entry contains `directory` and its
original `reason`. Unavailable destinations do not prevent local execution reporting.
A metadata-valid reference indicates pending cleanup; deletion requires locked current
checksum validation. `backup.previous.cleanup_errors` contains recorded cleanup
failures for that attempt (an empty list when none were recorded). Human output
separates **Cleanup pending** from **Previous cleanup error**. A cleanup error after
reliable creation leaves the result `SUCCESS` and the command exit code zero.
`cleanup_pending` also includes entries with `classification: PRUNE_PENDING` or
`EMPTY_ORPHAN`, including after process termination. Their `reason` identifies
deferred cleanup or preservation of an inactive history. Invalid intent remains
in `diagnostics`; pending and invalid entries are never recovery-point evidence.
There is no `safety` array or historical archive-review annotation in Trigger status.

Missing/unavailable next-execution information is null. A subsystem inspection error
sets its `read_error` field to true and retains diagnostics. Exit 0 means collection
was readable, even with a failed previous backup, blocked dispatch, or unknown
activity from missing evidence. Inspection errors return 15 while preserving the
available JSON report. Invalid job configuration or parameters return 3, retaining
the available report when identity can be resolved. Check the
section fields to decide operational health rather than treating exit 0 as a
successful backup.

[User guide](../README.md#check-job-status)
