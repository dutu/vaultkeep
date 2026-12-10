# Installation and maintenance reference

The [README installation](../README.md#installation),
[update](../README.md#update-the-application), and
[uninstall](../README.md#6-uninstall) procedures cover standard use.
This reference covers custom layouts, maintenance coordination, and failure recovery.
Use Debian 13 for current installer operations; Debian 12 installations must remain
on 0.1.0 and use their installed uninstall script until the OS is upgraded.

## Installation layout and custom paths

`/path/to/vaultkeep` is only the administrator's source checkout. It is not an installed application directory and can be removed after installation. Vaultkeep copies the selected source into the active versioned release below `/opt/vaultkeep`. A later same-version reinstall can use the same refreshed checkout. A later version update can use the same checkout or another trusted checkout of the newer release.

The installer:

- stages the checkout and virtual environment as one versioned release;
- checks existing system and user job YAML against the candidate release's schema, semantic rules, and account requirements before pausing schedules or activating the release;
- atomically activates that release through `/opt/vaultkeep/current`;
- creates `/usr/local/bin/vaultkeep`;
- creates configuration, secrets, state, and temporary directories;
- installs inactive `.example` job templates;
- installs and validates the shared systemd service and timer templates;
- pauses and resumes previously active timers and monitors while preserving job definitions and management records;
- runs `vaultkeep --version`.

Application code, virtual environments, and installer ownership metadata are consolidated below:

```text
/opt/vaultkeep/
├── releases/
│   └── <version>/
│       ├── src/
│       ├── venv/
│       └── deployment.json
├── current -> releases/<version>
└── install-manifest.json
```

By default, Debian keeps the remaining files in standard purpose-specific locations:

| Purpose | Location |
|---|---|
| Command | `/usr/local/bin/vaultkeep` |
| Jobs and secrets | `/etc/vaultkeep` |
| Local state and temporary files | `/var/lib/vaultkeep` |
| Core system templates | `/etc/systemd/system/vaultkeep@.service` and `vaultkeep@.timer` |
| Trigger worker template | `/etc/systemd/user/vaultkeep-trigger-exec@.service` |

The ownership manifest allows the installer to identify its files without scanning the system or guessing from filenames.

To use a custom command or root configuration directory, pass absolute, normalized paths to the installer:

```sh
sudo env VAULTKEEP_BIN_LINK=/usr/local/bin/vaultkeep-custom \
  VAULTKEEP_CONFIG_ROOT=/etc/vaultkeep-custom ./install.sh install
```

`VAULTKEEP_INSTALL_PREFIX` and `VAULTKEEP_VAR_ROOT` similarly override the application directory and root state/temporary directory. Repeat the same overrides for `update`, reinstallation, and `uninstall`; changing them does not migrate an existing installation. Generated services and installed commands retain the chosen layout without requiring these variables in user sessions or systemd environments. Use the chosen command and configuration paths in the procedures below.

Systemd does not allow quotes or backslashes in executable paths; the installer rejects those command paths. Keep shared unit directories at their defaults unless systemd is separately configured to search the chosen locations.

Installation does not start a backup. Example files are copied to the root-mode jobs directory with the `.example` extension, so they are not active jobs:

```text
/etc/vaultkeep/jobs/*.example
```

The installer copies every `examples/*.yaml` file from the release into the root-mode jobs directory, appending `.example` to its filename. Every successful installation or update, including a same-version refresh, overwrites these `.yaml.example` files with the current release templates and restores missing copies. User-created `.yaml` job files are not overwritten; copy an example to a job YAML before customizing it.

## Pause and resume for maintenance

`install.sh install` and `install.sh update` handle maintenance automatically:

1. Prepare and verify the candidate release. An exact version and source match can
   reuse the verified installed release.
2. Discover timers and Trigger monitors through systemd in the system manager and
   running or lingering user managers. Record the state and enablement of the active
   launchers. Missing units and units that are already inactive or failed are left alone.
3. Check backup services, workers, queued work, runtime locks, and foreground
   commands. An identified monitor in `activating/auto-restart` can be paused.
   An unknown monitor process, unfinished transition, or unavailable activity
   evidence causes a safety refusal.
4. Stop active and restarting launchers, acquire the deployment maintenance lock,
   and repeat the activity checks. If work starts during preflight, the installer
   refuses the operation and resumes the recorded launchers.
5. Install or repair the release and reload systemd. Resume the recorded launchers
   that still exist. Enablement and persistent timer timestamps are preserved.
   A persistent calendar timer may catch up a missed event.

Install and update can complete with invalid YAML, stale timer registry entries,
missing unit files, or unavailable backup sources or destinations. Both preserve
job configurations, generated units, timer registries, secrets, and recovery
evidence. Stopped user managers stay stopped. A refusal under **Runtime safety
checks** identifies the affected unit, account, or activity in the report. The
private `Diagnostics:` log contains the full command output.

Normal Vaultkeep backup, verification, pruning, and service-management commands
refuse to start while the maintenance lock is held. Source checkouts, older
versions, custom launchers, and direct Python API calls may not participate in that
lock. During the first upgrade from an older release, keep manual/custom launchers
and new user sessions paused; process and job-lock checks remain necessary.

Ordinary failures and handled signals restore deployment artifacts, then resume
the original active launchers if restoration succeeds.
Incomplete restoration leaves schedules paused and retains recovery snapshots.
A resume failure after successful deployment keeps the installed release and
reports the private resume journal path. Resolve the reported service problem,
then retry resumption from the same checkout:

```bash
sudo python3 scripts/install_maintenance.py resume '/opt/vaultkeep/.maintenance.<id>/journal.json'
```

After successful resumption, remove only that reported maintenance directory. A
retained journal blocks another install/update until recovery is reviewed. Never
resume from an incomplete rollback before resolving its restoration errors.

For a deliberate manual maintenance pause, inventory actual unit names and stop
only the relevant timers and monitors in their owning managers:

```bash
sudo systemctl list-units --all 'vaultkeep@*.timer' 'vaultkeep@*.service' 'user@*.service'
systemctl --user list-units --all 'vaultkeep@*.timer' 'vaultkeep@*.service' 'vaultkeep-trigger*'
sudo systemctl stop vaultkeep@app.timer
systemctl --user stop 'vaultkeep-trigger@<yaml-filename>-<path-hash>.service'
```

Record active states first and resume those units explicitly with `systemctl start`
after maintenance. Do not use `schedule disable` for a temporary pause: it changes
enablement and clears persistent timer timestamps. Let backups and workers finish.
For removal, follow the additional [uninstall steps](../README.md#6-uninstall).

## Refresh existing monitor commands

Commands use `schedule` and `schedules` in place of `timer` and `timers`. Update any
saved shell commands or scripts. Put `--user`, `--config`, and `--param` before
`trigger` or `schedule`; version inspection uses `vaultkeep --version`.

To refresh a monitor with the previous option order or apply edited job settings,
run the job command explicitly as the application owner. Use the original YAML
path and parameters:

```bash
job_config=/absolute/path/job.yaml
vaultkeep --user --config "$job_config" trigger update
vaultkeep --user --config "$job_config" validate
```

`trigger update` enables and starts that monitor. Run it only when monitoring is
wanted. Existing scheduled backup units continue to invoke `run`; their systemd
unit names remain `vaultkeep@…timer` and `vaultkeep@…service`.

## Reinstall the same application version

Select the intended reviewed source at the same project version, then run `install`
again. The script [pauses and resumes existing schedules automatically](#pause-and-resume-for-maintenance):

```bash
cd /path/to/vaultkeep
git fetch --tags --prune
git checkout <reviewed-tag-or-commit-with-the-same-version>
sudo ./install.sh install --dry-run
sudo ./install.sh install
```

If the installed version matches the checkout version but the source content changed, `install` stages the checkout as a complete replacement for the existing release directory, validates it, and replaces `/opt/vaultkeep/releases/<version>` in a rollback-protected transaction. Existing jobs, secrets, state, timer registry, and backup destinations are preserved.

If the installed version is different from the checkout version, `install` stops. Use `update` for a newer release version.

## Update behavior and failure recovery

Before moving from ancestor-directory or share-root locks to history-directory
`.vaultkeep.lock` files, stop automation on every machine writing to the affected
destinations and wait for active operations to finish. Update all writers before
resuming them: the two protocols do not exclude each other. The installer pauses
and resumes local managed launchers only; keep those launchers stopped throughout
a coordinated update. Existing backups and YAML need no migration. Old share-root
lock files can remain in place; they are not used for descendant histories.

The update mode:

- requires an existing installation and accepts a newer candidate release or an exact version-and-source match for idempotent verification;
- stages the source and virtual environment as a complete versioned release;
- validates the executable, example configurations, and systemd units;
- atomically switches `/opt/vaultkeep/current` to the new release;
- reloads systemd and resumes previously active timers and monitors;
- preserves user jobs, secrets, enablement, and persistent timer timestamps;
- retains the complete preceding release for rollback.

`install.sh update` does not download source code; it installs the checkout from which it is executed. The same version and source digest produces an idempotent verification with no release switch. The same version with different source content is not an update; use `install` to refresh the installed code or bump the project version before running `update`.

All installations include Trigger support; `--with-trigger` is no longer an installer
option. Monitoring remains opt-in for each YAML job. Upgrades replace the standalone
Trigger command with `vaultkeep --user trigger` and preserve user files and recovery evidence.

An exact version/source match checks packages, locked versions, commands,
and managed artifacts. A damaged application environment is rebuilt; missing owned
links/templates are reconciled. Modified units, unrelated links, masks, and conflicting
overrides require operator resolution. These checks do not prove arbitrary Python
file integrity.

Failed staging leaves the active release intact. Ordinary failures and handled INT,
TERM, or HUP signals restore managed deployment artifacts,
then resume original active schedules if restoration succeeds. Failed restoration
leaves schedules paused for recovery. Apt changes are outside rollback. After power loss or SIGKILL,
inspect `current`, `install-manifest.json`, retained releases, and `.staging` or
`.transaction.*` or `.maintenance.*` directories before retrying. Preserve recovery snapshots if rollback
reports a failure; never erase Trigger evidence to force an update.

### Legacy Trigger recovery evidence

Deployment upgrades preserve old Trigger TOML and recovery records; they do not
convert them into current job YAML or replay old requests. Per-job monitor preflight
refuses legacy JSON under `instances/`, `attempts/`, or `blocked/` in
`<account-home>/.local/state/vaultkeep-trigger/`. The current per-job namespaces live
separately under `jobs/<identity>/`.

For a deployment with legacy shared state:

1. Drain and reconcile the old workers and queued starts using their original
   deployment and evidence. Resolve uncertain outcomes through manual review; do not
   treat missing unit state as proof that execution never happened.
2. Preserve an archive of the configuration, unit definitions, and recovery evidence.
3. Transfer reviewed instance settings into complete schema-2 job YAML, using the
   current top-level application identity and notification settings. Backup/configuration
   schema 1 has no automatic migration; preserve unsupported repositories separately.
4. Retire old user monitor units only after their work is safely resolved. Archive the
   reviewed legacy shared state outside the active recovery root; do not relabel it
   as current per-job state or discard unresolved evidence to bypass preflight.
5. Validate each new job and explicitly install/activate its monitor. Follow the
   [Trigger activation procedure](../README.md#trigger) and
   [recovery rules](trigger/recovery.md).

The installer retires only its managed standalone command and shared monitor
template during the deployment transition. It does not recursively edit user homes
or retire user units on the operator's behalf.

## Installer-specific diagnosis

The final report distinguishes an abort before activation, successful rollback,
and incomplete rollback. `Previous installation preserved` is reported after
cleanup or restoration and schedule resumption succeed. Incomplete rollback retains
recovery snapshots and reports their paths. Some schedules may remain paused.
A fresh-install abort reports that no deployment was activated.

### Installer candidate fails `--version`

The installer checks the candidate in staging before activating it. If a command
fails, the installer marks its stage `FAILED` and shows the actionable cause.
The complete subprocess output is retained in the private transcript named
by `Diagnostics:`; inspect that file if the displayed context is insufficient. A successful `vaultkeep --version` after a staging failure
checks the existing installation and does not mean the candidate passed.

For `ModuleNotFoundError: No module named 'vaultkeep.cli.output'`, the source
checkout is incomplete. From the checkout directory, check:

```sh
test -f src/vaultkeep/cli/output.py
git ls-files --error-unmatch src/vaultkeep/cli/output.py
```

Both commands should succeed. If the file exists locally but is absent from Git,
include it in the source commit before updating the target host. With a complete
checkout, repeat `sudo ./install.sh install`. The installer pauses existing
launchers, refuses active backup work, and resumes previously active launchers
after success or completed rollback.

<a id="installer-reports-inconclusive-unit-properties"></a>
### Installer reports unexpected systemd state or a failed property query

The installer identifies the affected account and unit, then gives the failed
condition and actual systemd state values. For example:

```text
  Runtime safety checks   FAILED (1s)
Issue: User 'bisquser', unit 'vaultkeep-trigger@Bisq_sd0-srv_backups-633490673caaf382.service'
       Cannot establish safe monitor activity in activating/auto-restart (ControlPID=42); inspect the unit and wait for its transition to finish.
Installation aborted. Previous installation preserved.
```

Inspect the named unit as its owning account, resolve the reported state, then
retry. Query failures identify missing properties or the manager's error. Technical details
remain in the diagnostic transcript. Colors highlight status values.
Redirected output stays plain text. Set `NO_COLOR=1` or add `--no-color` after the
install/update/uninstall mode to disable color; `TERM=dumb` also uses plain text.
See [terminal output](cli.md#terminal-output).

Before the worker template has been installed, the user manager can report the
worker instance as `not-found`, `inactive`, and `dead` without an `ExecStart`
property. This is normal before Trigger's shared units are installed. The corrected
installer accepts that confirmed absence; it still requires command properties for
loaded services and refuses failed or incomplete manager queries.

Inspect the response as the affected account:

```sh
systemctl --user show vaultkeep-trigger-exec@installer-check.service --all --no-pager \
    --property=LoadState,ActiveState,SubState,FragmentPath,DropInPaths,ExecStart,UnitFileState
```

If an older installer refuses that absent-unit response, use the corrected checkout
and repeat `sudo ./install.sh install`. This preflight refusal leaves
the existing core deployment active; no unit or state cleanup is needed. Other
responses, especially active work or an unreachable user manager, require resolving
the reported condition before retrying.

## Uninstall unit checklist

Before [uninstalling](../README.md#6-uninstall), inventory every affected
account, including accounts without a current login. Prefer `schedule disable` with
the original YAML identity and parameters, or `trigger disable` with the original
canonical YAML path. Trigger uses installed metadata even if YAML is missing or
invalid. If a unit remains, inspect its exact systemd name and recovery evidence.

1. In each owning user manager, list timer and monitor units, then disable each
   relevant installed unit (replace the example names):

```bash
systemctl --user list-unit-files 'vaultkeep@*.timer' 'vaultkeep-trigger@*.service'
systemctl --user disable --now vaultkeep@app.timer
systemctl --user disable --now 'vaultkeep-trigger@<yaml-filename>-<path-hash>.service'
systemctl --user list-units --all 'vaultkeep@*.service' 'vaultkeep-trigger-exec@*.service'
systemctl --user list-jobs --no-pager
```

2. Inventory root timers and disable each relevant installed instance:

```bash
sudo systemctl list-unit-files 'vaultkeep@*.timer'
sudo systemctl disable --now vaultkeep@app.timer
sudo systemctl list-units --all 'vaultkeep@*.service'
sudo systemctl list-jobs --no-pager
```

3. Let backups, workers, and queued work finish. A stopped monitor does not establish
   that its workers have stopped. Resolve unreachable managers and retain uncertain
   outcomes for [evidence review](trigger/recovery.md); do not bypass installer refusals.
   For custom unit names, paths, or parameterized jobs, inspect the exact names in
   `status --verbose` or the unit inventory instead of guessing.

After uninstall, each account should inspect remaining local units and drop-ins:

```bash
systemctl --user list-unit-files 'vaultkeep*'
```

Back them up and remove only confirmed obsolete local units/drop-ins, preserving
unrelated files, then run `systemctl --user daemon-reload` in that manager. User-owned
enablement links, masks, and overrides are not removed by the installer. Keep user
core data and Trigger recovery evidence unless deliberately retiring them after
all work is gone and outcomes have been reviewed. See the cleanup boundaries below.

## Uninstall boundaries and recovery evidence

[Disable automation and drain work before uninstalling](../README.md#6-uninstall),
including affected accounts without a current login. The installer refuses active
work and enabled schedules in running managers; it does not remove user-owned
links, masks, overrides, or local units. Inspect each user's unit files and remove
only obsolete managed monitor units/drop-ins after backing them up, then reload
that manager. Preserve unresolved work and [Trigger evidence](trigger/recovery.md).

Normal uninstall removes deployment files, the managed command link, shared templates,
and managed temporary data, while preserving job configuration, secrets, local job
state, timer registries, and every backup destination. `--purge` additionally removes managed core
configuration and state (`/etc/vaultkeep` and `/var/lib/vaultkeep` by default).
It preserves every user's core data and Trigger state, requests, launch records,
receipts, logs, and recovery blocks. Neither mode removes archives, wallets,
hook executables, or installer-added Debian packages.

Retire user data only deliberately, after workers and queued work are gone and all
uncertain outcomes have been reviewed. Never erase recovery evidence to bypass an
installer refusal. A custom layout requires the same installer overrides used for
installation, including during uninstall.
