# Vaultkeep — Current Architecture, Design, and Implementation Specification

## 1. Document purpose

This document is the source of truth for the current architecture, approved behavior, implementation status, configuration model, command-line interface, retention semantics, and implementation boundaries for **Vaultkeep**.

It is intended to serve as:

- the current repository design document;
- the implementation contract for the active release scope;
- a project continuation document for Codex;
- the basis for implementation tasks and acceptance tests;
- the record of explicitly deferred future enhancements.

Requirement language is intentionally definitive:

- statements using `must` or present-tense behavior are active requirements;
- statements under a **Future enhancement** heading are not part of the active release;
- ambiguous modal language is prohibited;
- implementation status is recorded explicitly and updated when code is completed.

## 1.1 Current implementation status

Document status: **Configuration and backup manifest/layout contracts use version 2. Manual, Schedule, and optional shutdown Trigger share the backup engine and destination safety rules. External Debian release and installed-deployment validation remain required.**

Specification revision: **2026-10-31**.

The repository contains the installable Python package, project metadata, hashed runtime and development dependency locks, the `vaultkeep --version` command, safe YAML 1.2 loading, strict schema-v2 models, aggregate schema and semantic validation, GitWildMatch exclusions, deterministic source traversal, immutable source entries, versioned full-content source hashing, backup-relevant configuration fingerprints, credential-generation fingerprints, atomic local state, automatic state reconstruction policy, unchanged detection, verified `.tar.zst` and password-protected `.tar.7z` archive creation, strict password-file loading, credential-continuity verification, SHA-256 sidecars, private plaintext-TAR cleanup, no-overwrite atomic directory finalization, template-derived backup paths, immutable manifests, strict destination discovery, state-record production, retention planning, guarded destination deletion, lifecycle hooks, systemd scheduling and timer management, operational commands, runtime validation, the Debian installer, release-gate checks, unit tests, real-tool Linux integration tests, inactive `.example` configuration templates, and Python 3.13 continuous-integration quality gates. External Debian release-gate execution remains required before publishing v1.

The workspace and repository directory are named `vaultkeep`, matching the approved project name.

Frozen v1 scope:

- manual `validate`, `run`, `list`, `verify`, and `prune` commands;
- unencrypted `.tar.zst` and password-protected `.tar.7z` archives;
- one directory per backup;
- YAML configuration schema version 2;
- source traversal for regular files, directories, symbolic links, and defined hard-link behavior;
- deterministic source hashing and backup-relevant configuration fingerprints;
- manifests, checksums, atomic finalization, local state recovery, and count-based retention;
- supported local, CIFS/SMB and NFS destination filesystems with shared locking;
- lifecycle hooks with controlled execution and fixed failure semantics;
- systemd timer management with deterministic schedule spreading;
- a root-run Debian installer with versioned releases, atomic updates, rollback, and manifest-driven uninstallation.

Future enhancements, excluded from v1:

- ACL, extended-attribute, and SELinux-attribute preservation;
- automatic source-change retries;
- encrypted-backup password rotation within an existing job and destination namespace;
- support for package managers or operating systems beyond Debian.

Trigger initiates the same Backup lifecycle as manual and scheduled execution. Its
monitoring, dispatch, and recovery contract is specified in [Trigger design](trigger.md).

## 1.2 Capability status

| Capability | Release classification | Implementation status |
|---|---|---|
| Package, PEP 440 version, and development quality gates | v1 | Implemented |
| Strict YAML 1.2 configuration | Current | Schema 2 implemented; no schema-1 backup/configuration migration |
| Shared application identity and consistency policy | Current | Detached resolved identity, shared preparation, and application-offline boundaries implemented |
| Suspect replacement and guarded cleanup | Current | Manifest/layout 2, destination-authoritative markers, compatible replacement, and per-history deletion safeguards implemented |
| Source discovery, exclusions, and hashing | v1 | Implemented |
| `.tar.zst` archive creation and verification | v1 | Implemented |
| Per-backup-directory destination and manifests | v1 | Implemented |
| Local state reconciliation and unchanged detection | v1 | Implemented |
| Count-based retention and dry-run pruning | v1 | Implemented |
| Manual CLI and operational reporting | v1 | Implemented |
| Shared destination locking | Current | Local and CIFS/NFS protocols implemented; live server and cross-machine release checks remain required |
| Password-protected `.tar.7z` | v1 | Implemented |
| Lifecycle hooks | v1 | Implemented |
| Extended filesystem metadata | Future enhancement | Not implemented |
| Systemd scheduling | v1 | Implemented |
| Installer, atomic updates, rollback, and uninstallation | Current | Unified deployment with legacy manifest support; live Debian release validation remains required |
| Optional shutdown triggering | Current | Built into the main package with per-job YAML, services and recovery state; app/writer and live-service validation remain required |

Every change that implements, removes, or reclassifies a capability must update this table in the same commit.

Project naming:

- Display name: `Vaultkeep`
- Repository name: `vaultkeep`
- Python distribution name: `vaultkeep`
- Python package name: `vaultkeep`
- CLI command: `vaultkeep`
- Configuration root: `/etc/vaultkeep`
- State root: `/var/lib/vaultkeep`
- Systemd template units:
  - `vaultkeep@.service`
  - `vaultkeep@.timer`

---

## 2. Product summary

Vaultkeep is a modular Python backup application for Debian Linux systems.

It creates **independent, directly readable archive files** rather than a proprietary backup repository.

A backup contains one or more files and directories. The v1 design includes:

- multiple source files and directories;
- source exclusions;
- content-based change detection;
- skipping unchanged backups;
- independent archive files;
- password-protected archives;
- exact count-based hourly, daily, weekly, monthly, and yearly retention;
- configurable archive and directory naming templates;
- one-directory-per-backup layout;
- strict configuration validation;
- manual execution;
- scheduled execution through one systemd timer per job;
- deterministic schedule spreading across machines and jobs;
- controlled lifecycle hooks for preparation, source quiescing, cleanup, and result notification;
- Debian installation, atomic updates, rollback, and uninstallation;
- semantic and PEP 440-compatible versioning;
- modular, testable implementation.

Each configuration file represents exactly one backup job.

---

## 3. Primary design goals

### 3.1 Directly readable backups

Backups must not require Vaultkeep for inspection or restoration.

The v1 archive formats are:

- unencrypted: `.tar.zst`
- password-protected: `.tar.7z`

On Debian, standard tools such as `tar`, `zstd`, and `7z` can inspect and restore v1 archives.

On Windows, 7-Zip can open `.tar.7z` archives by:

1. opening the outer `.7z`;
2. entering the password;
3. extracting or opening the inner `.tar`.

### 3.2 Independent archives

Every retained backup must be self-contained.

Vaultkeep must not depend on:

- incremental archive chains;
- hard-linked snapshot trees;
- deduplicated repositories;
- proprietary indexes required for restoration.

### 3.3 Safe operation on mounted network shares

Mutation supports local Linux filesystems (ext2/3/4, XFS, Btrfs, ZFS, tmpfs,
overlay), and mounted CIFS/SMB and NFS shares with server-backed file locks. Every
history uses a persistent `.vaultkeep.lock` in its own directory, including each
child of a per-file job. Clients must expose the same file in the same locking
domain and permit read/write access by every backup owner. Subdirectory mounts are
supported. Client-local network locking options, unsafe anchors, and mounts nested
inside a destination are rejected. See the operational
[network locking requirements](../configuration.md#cifs-and-nfs-locking).

Vaultkeep supports two independent, optional destination safety checks before writes:
`marker_file` requires a designated regular file below the destination root, and
`expected_fstype` verifies the filesystem backing that root in the running process's
mount namespace, including bind mounts. Either, both, or neither may be configured.
Markers are never created automatically. Unavailable or ambiguous filesystem
information, type mismatches, and missing or inaccessible markers block writes.

### 3.4 Strict configuration

A malformed or unknown option must prevent execution.

Vaultkeep must fail before:

- hashing source content;
- creating archives;
- applying retention;
- modifying destination content.

### 3.5 Modular implementation

The CLI and workflow must coordinate small, focused modules rather than embedding all behavior into one large script.

---

## 4. Non-goals

V1 does not provide:

- a proprietary repository format;
- block-level deduplication;
- incremental archive chains;
- hard-link snapshot trees;
- a GUI;
- cloud-provider APIs;
- direct SMB or NFS protocol clients;
- a separate distributed lock service;
- a general restore engine;
- a dynamic plugin or extension system;
- an internal scheduler independent of systemd.

Mounted filesystems and server-backed locking remain the responsibility of the
operating system and storage server. Vaultkeep coordinates cooperating writers
through the shared per-history file locks described in [Locking](#20-locking).

---

## 5. Technology decisions

## 5.1 Implementation language

Use Python for the main application.

Reasons:

- strict YAML parsing and validation;
- deterministic retention logic;
- structured manifests;
- reliable subprocess orchestration;
- precise error handling;
- modular testing;
- safer handling of paths and filenames;
- maintainability compared with a large Bash script.

Bash is appropriate only for installation and small operational wrappers.

Vaultkeep uses Debian 13's default Python 3.13. The unified distribution declares
`requires-python = ">=3.13"`; CI uses Python 3.13. This ends Debian 12/Python 3.11
support for new installs and updates. Existing 0.1.0 deployments must upgrade the OS
before updating. The CLI uses standard-library `argparse`.

V1 runtime dependency ranges are:

```text
pydantic >=2.10,<3
ruamel.yaml >=0.18.16,<0.19
pathspec >=0.12.1,<1
psutil >=6.1,<8
```

The `pathspec` upper bound preserves the v1 GitWildMatch contract. The `ruamel.yaml` upper bound preserves the reviewed 0.18 safe-loader API and pure-Python behavior. Hatchling `>=1.26,<2` is the build backend.

Every release contains a fully resolved `requirements.lock` with hashes for every supported Python and machine-architecture combination. The installer uses this single lock, including `psutil>=6.1,<8`, installs binary dependencies with hash verification, then installs the root project with `--no-deps --no-build-isolation`. A dependency update requires a new Vaultkeep version and the complete release test matrix.

Development uses Ruff for linting and formatting, mypy in strict mode for static type checking, and pytest with pytest-cov for tests and coverage reporting. Development dependencies are locked separately in `requirements-dev.lock` and are never installed by the production installer.

## 5.2 External utilities

Vaultkeep orchestrates established system tools instead of reimplementing archive formats.

V1 utilities:

- `tar`
- `zstd`
- `7z`
- `findmnt`
- `systemctl`
- `systemd-analyze`
- `rsync` for installation
- standard filesystem commands

Python calculates hashes through `hashlib`; it does not invoke `sha256sum`.

The installer obtains `/usr/bin/7z` from Debian's maintained `7zip` package. V1 invokes that absolute path and does not fall back to legacy `p7zip-full` because its stdin-password behavior is not consistent with Vaultkeep's credential-delivery contract.

## 5.3 Configuration format

Use YAML 1.2.

YAML is selected instead of INI because the configuration contains nested and repeated structures:

- multiple sources;
- per-source exclusions;
- global exclusions;
- nested archive options;
- retention tiers;
- destination templates.

The parser must:

- use safe loading;
- reject duplicate keys;
- reject unknown keys;
- reject incorrect value types;
- avoid permissive type coercion;
- never construct arbitrary Python objects.

The loader uses `ruamel.yaml` in safe, pure-Python YAML 1.2 mode with duplicate keys disabled. Parsed values are validated with Pydantic v2 models configured with `ConfigDict(extra="forbid", strict=True)`.

---

## 6. Versioning

Use PEP 440-compatible versions while retaining Semantic Versioning meaning for stable releases.

Examples:

```text
0.5.0
0.6.0.dev0
0.6.0.dev1
0.6.0a1
0.6.0b1
0.6.0rc1
0.6.0
0.6.1
1.0.0
```

Meaning for stable releases:

- `MAJOR`: incompatible CLI, configuration, archive behavior, or public API changes;
- `MINOR`: backward-compatible functionality;
- `PATCH`: backward-compatible fixes.

Before `1.0.0`, minor releases can contain incompatible changes. Every incompatible change must be clearly documented.

The authoritative version must be stored in `pyproject.toml`:

```toml
[project]
name = "vaultkeep"
version = "0.1.0.dev0"
```

At runtime, the installed version must be read with `importlib.metadata`.

The command:

```bash
vaultkeep --version
```

must output only the version:

```text
0.1.0.dev0
```

It must not include:

- the application name;
- a `v` prefix;
- explanatory text;
- logging output.

Git tags and GitHub releases use the `v` prefix:

```text
v0.1.0.dev0
v0.1.0
v1.0.0
```

---

## 7. Job model

One configuration file represents one job.

Example layout:

```text
/etc/vaultkeep/
├── jobs/
│   ├── app.yaml
│   ├── system-config.yaml
│   └── documents.yaml
└── secrets/
    ├── app.passphrase
    └── documents.passphrase
```

All jobs use the same executable and installed distribution version. Optional
`trigger` settings govern monitoring and dispatch; application identity is defined
once in top-level `application`, and notification controls live in
`desktop_notifications`. Trigger and Schedule cannot both be enabled; both may be
disabled for manual-only operation. Trigger uses non-root user mode, while manual
and scheduled execution support root and user scopes.

Manual execution:

```bash
vaultkeep --config /etc/vaultkeep/jobs/app.yaml run
```

### 7.1 Scheduled execution

Scheduled execution uses one systemd timer instance per job.

Example mapping:

```text
vaultkeep@app.service
→ /etc/vaultkeep/jobs/app.yaml

vaultkeep@documents.service
→ /etc/vaultkeep/jobs/documents.yaml
```

The job ID must match the configuration filename stem, except for Trigger-enabled jobs with Schedule disabled; their managed service identity follows the canonical YAML path. V1 job IDs contain only ASCII letters, digits, underscores, and hyphens.

---

## 8. Source selection

Vaultkeep must support:

- one source directory;
- multiple source directories;
- individual files;
- any combination of files and directories;
- global exclusions;
- per-source exclusions.

Example:

```yaml
sources:
  - path: /etc/myapp
    archive_path_mode: prefix
    archive_prefix: myapp-config

  - path: /var/lib/myapp
    archive_path_mode: prefix
    archive_prefix: myapp-data
    exclude:
      - cache/
      - "*.tmp"

  - path: /home/user/config.json
    archive_path_mode: prefix
    archive_prefix: config.json

exclude:
  - "**/.cache/**"
```

Each source explicitly selects its archive path layout:

- `archive_path_mode: prefix` stores the source below `archive_prefix`;
- `archive_path_mode: preserve` stores the source using its absolute path without the leading `/`.

With `prefix` mode, `archive_prefix` is required and may be an empty string. An empty prefix stores a directory source's contents directly at the archive root. Every final archive member path must be unique across all sources.

Example archive paths:

```text
myapp-config/...
myapp-data/...
config.json
```

The archive must not store a leading `/`.

### Independent file backups

`backup_mode` defaults to `combined`, retaining one archive and history for the
selected source set. `backup_mode: per_file` requires exactly one real source
directory and disables symlink following. It scans immediate regular files only,
applies existing exclusions, and derives one source configuration per selected
file. Prefix mode appends the filename to the configured directory prefix;
preserve mode retains the ordinary absolute-path layout.

Each file reuses the single-archive workflow, including content and metadata
hashing, source-consistency checks, archive verification, state reconstruction,
hooks, encryption, and retention. The selected file is checked again after its
`before_check` hook and must still be a single regular file. Directory enumeration
precedes per-file hooks; no hooks run for an empty selection.

The destination namespace uses the filename lowercased, with runs outside ASCII
letters and digits replaced by hyphens, trimmed and truncated to 40 characters,
or `file` if empty. No fixed prefix or hash suffix is added. Collisions use numeric
suffixes starting at `-2`; Windows device names are skipped. Allocation also skips
all existing destination entries case-insensitively, including files and symlinks.

The parent `.vaultkeep-files.json` maps assigned directory names to exact original
source filenames. Backup execution reserves missing assignments under the parent's
shared destination lock, using atomic JSON replacement with file and directory
fsync. Assignment precedes child directory creation and survives backup failures.
Existing assignments are reused without rewriting the index. Entries remain after
source deletion or exclusion and after retention removes backup artifacts. Index
loading rejects duplicate keys, duplicate source assignments, unsafe names, links,
and malformed data. Read-only operations never create or modify the index.
History discovery uses only indexed directories, including deleted/excluded sources;
legacy hash-named directories are not imported. The job ID, name template, and
manifest schema stay unchanged. `per_file` is included in the child configuration
fingerprint; combined mode omits this field.

The original job lock covers selection and the complete batch. Each file's local
identity additionally includes its destination key; this keeps its state, lock,
and private archive workspace independent. The configured parent filesystem type
and marker are checked before creating each child destination. The marker remains
relative to the parent; child destinations retain the filesystem type check and
reject symlinks.

Per-file expected backup and filesystem errors are collected while remaining files
are attempted. The CLI reports details on stderr and emits the usual single
`run: created` or `run: unchanged` marker on complete success. An empty selection
is `unchanged`; any file failure produces `run: failed` and exit 7. Interruptions
propagate normally. The Trigger worker therefore uses its existing result contract.

New filenames create new histories. Deleted or excluded files retain their
histories; a rename creates a new namespace. Management commands discover the
reserved per-file directories independently of the current sources. Manual pruning
validates and cleans each independent history separately. A failure in one history
does not prevent safe cleanup in another. Automatic retention applies to each newly backed-up
file only. Combined backups and legacy ZIPs are not imported.

## 8.1 Exclusion semantics

Vaultkeep uses GitWildMatch-style exclusions through the `pathspec` library. V1 does not support negated exclusion patterns.

Rules:

- a pattern without `/` matches a file or directory name at any depth;
- a pattern containing `/` matches a path relative to the source root;
- `**` crosses directory boundaries;
- a trailing `/` indicates a directory and all descendants;
- per-source exclusions apply only to that source;
- global exclusions apply to every source.

The exact matching grammar is part of the public configuration contract and must be covered by table-driven tests.

## 8.2 Source defaults

V1 defaults:

```yaml
follow_symlinks: false
cross_filesystems: false
ignore_missing: false
```

Behavior:

- `follow_symlinks: false`
  - archive the symlink itself;
  - do not follow its target.

- `cross_filesystems: false`
  - do not descend into mounted filesystems below a source unless explicitly enabled.

- `ignore_missing: false`
  - a configured missing source is a fatal error.

## 8.3 Source validation

Vaultkeep must reject:

- duplicate source paths;
- overlapping sources such as `/etc/myapp` and `/etc/myapp/config`;
- destination paths located inside sources;
- sources located inside the destination;
- exclusions that remove every configured source;
- malformed glob patterns;
- non-absolute paths;
- missing or invalid source archive path layout fields;
- duplicate final archive member paths;
- unreadable sources;
- source type changes during a run.

Overlapping sources and duplicate final archive member paths are fatal because one archive member path must map to exactly one discovered source entry.

## 8.4 Source entry types

V1 archives:

- regular files;
- directories, including empty directories;
- symbolic links without following their targets;
- hard links while preserving their link relationship when every linked path is included.

V1 rejects sockets, FIFOs, block devices, and character devices with a source error. Sparse-file handling follows GNU TAR behavior and must be tested without silently expanding files beyond available destination capacity.

Paths are represented internally as raw filesystem bytes or with Python's lossless `surrogateescape` handling. Newlines, leading dashes, and non-UTF-8 filenames must not alter command parsing or archive membership.

---

## 9. Change detection

The expected maximum source size is approximately 1 GB.

Full-content hashing is the v1 change-detection method.

Vaultkeep calculates one deterministic source-state digest from:

- normalized relative path;
- entry type;
- regular-file contents;
- symbolic-link target;
- selected metadata.

V1 metadata included in the digest:

- mode/permissions;
- numeric user ID;
- numeric group ID.

V1 metadata excluded from the digest:

- access time;
- change time;
- modification time.

Identical file contents and relevant metadata produce the same digest regardless of traversal order.

Entries must be sorted deterministically before digest calculation.

The digest encoding is versioned and collision-safe. Every field is type-tagged and length-prefixed before hashing. The digest includes the digest-format version and the source-entry type; it does not rely on ambiguous concatenation.

Digest format version 1 uses SHA-256. Every field is framed as a two-byte big-endian tag length, the ASCII tag, an eight-byte big-endian payload length, and the payload. Integer fields use unsigned eight-byte big-endian values. Regular-file content is streamed directly as one framed payload. Paths and symbolic-link targets use Python's lossless filesystem encoding. The external representation is `sha256:<64 lowercase hexadecimal characters>`.

The same immutable `SourceSnapshot` entry list drives hashing and archive creation. Archive tools must not independently recurse through source directories.

Vaultkeep also calculates a backup-relevant configuration fingerprint. It includes source paths, source archive path layout fields, exclusions, source options, destination identity, explicit runtime parameters, archive format, encryption mode, password-file path, and metadata policy. It excludes password contents, logging, retention counts, hooks, and scheduling. A changed fingerprint forces a new backup even when the source digest is unchanged.

Configuration fingerprint format version 2 includes the effective consistency mode,
canonical resolved application snapshot, and a separate numeric owner UID, as well
as the backup mode for independent-file jobs. Policy or application changes force a
new archive even when source contents are unchanged. It uses canonical, key-sorted
JSON and SHA-256. Destination identity includes the root, naming template, marker path, and expected filesystem type. Archive identity includes the format and compression level. The fixed metadata-policy identifier records that mode, numeric user ID, and numeric group ID participate in source hashing.

For password-protected jobs, Vaultkeep also records a local credential-generation fingerprint containing the password file's device, inode, size, nanosecond modification time, and nanosecond change time. This local fingerprint is never copied into a destination manifest and never contains a digest of the password.

When that local fingerprint changes and the destination contains a valid encrypted backup for the job, Vaultkeep tests the newest such backup with the current password before unchanged detection or archive creation. A successful test establishes credential continuity and updates the local fingerprint. A failed test is a verification error and blocks the run: v1 does not mix passwords in one job and destination namespace. When no valid encrypted backup exists, the current fingerprint becomes the initial established value. Intentional password rotation requires a new job ID and destination namespace.

## 9.1 Future enhancement — additional metadata

The following metadata is excluded from v1:

- modification time;
- ACLs;
- extended attributes;
- SELinux attributes.

When implemented, each setting must affect both:

- source-state hashing;
- archive creation behavior.

## 9.2 Unchanged behavior

If source digest, configuration fingerprint, credential continuity, and the
referenced destination backup pass the unchanged checks, and there is no unresolved
suspect in the active compatible history:

- do not create an archive;
- do not apply retention;
- do not modify the last successful backup ID, path, timestamp, source digest, or configuration fingerprint;
- atomically record the `unchanged` run result, `last_unchanged_at_utc`, and an established credential-generation fingerprint;
- return success;

Exit status is `0`.

## 9.3 Consistency verification

To detect common cases of archiving a changing source:

1. calculate the source digest;
2. create the `.tar.zst` stream or the inner TAR for `.tar.7z`;
3. calculate the source digest again;
4. compare both digests.

For `.tar.7z`, encryption starts only after the second source digest matches. Source changes during 7z compression cannot alter the already completed inner TAR.

If the source changed while archiving:

- the backup must fail;
- the partial archive must be removed;
- the previous successful-backup state must remain unchanged.

This process is best-effort consistency detection for a live filesystem, not a filesystem snapshot. Applications requiring a point-in-time image must supply a stable source, such as an LVM, ZFS, or application-native snapshot.

Automatic retries are a future enhancement. V1 fails immediately when the source changes.

`consistency.mode` defaults to `files`, which performs no backup-engine process
checks. `application_offline` requires a shared application identity and reliable
stopped observations before source discovery, after `before_archive` before the
refreshed source snapshot, and after the final source reads. Running, ambiguous,
or unavailable observations fail execution. Trigger requires application identity
under either policy; its pre-dispatch stopped check does not imply continued
process absence during a `files` backup.

The final offline check precedes `after_archive`, which may restart the application.
Only backup artifacts are read after that release hook. The checks apply separately
to each archive in `per_file` mode and do not replace file hashing. Process absence
neither proves clean shutdown nor excludes a short restart between observations;
file consistency is not application-level transactional consistency.

---

## 10. Archive formats

## 10.1 Common TAR input contract

Both archive formats use GNU TAR and the same immutable `SourceSnapshot`.

Vaultkeep converts every selected absolute source entry to its member path relative to `/`, sorts those paths as raw filesystem bytes, and supplies the complete NUL-delimited list to GNU TAR through standard input. TAR runs with `/` as its working directory and with `--null`, `--verbatim-files-from`, `--no-recursion`, and `--files-from=-`. It never performs independent directory recursion. This preserves unusual filenames, prevents leading-dash interpretation, includes empty directories explicitly, and keeps hashing and archive membership aligned.

The v1 TAR format is GNU. This matches the Debian-only runtime, supports GNU sparse handling and lossless non-UTF-8 path bytes, and remains readable by GNU TAR and 7-Zip. Archive members never have a leading slash. Duplicate member names are fatal before TAR starts.

`archive.compression_level` is an optional strict integer. It defaults to `6`; valid values are `1` through `19` for `tar.zst` and `1` through `9` for `tar.7z`. Vaultkeep maps it to the selected tool's numeric compression-level switch.

## 10.2 Unencrypted backup

Default unencrypted format:

```text
backup-name.tar.zst
```

Pipeline:

```text
source entries
→ tar
→ zstd
→ temporary destination file
→ verification
→ atomic finalization
```

## 10.3 Password-protected backup

Default password-protected format:

```text
backup-name.tar.7z
```

Pipeline:

```text
source entries
→ private local temporary TAR
→ source consistency verification
→ 7z compression and AES-256 encryption with encrypted headers
→ temporary destination file
→ verification
→ deletion of the local plaintext TAR
→ atomic finalization
```

The inner TAR preserves Linux filesystem semantics better than a direct 7z archive.

Header encryption is mandatory so filenames are not visible without the password.

The inner TAR is named `{job}.tar` inside the 7z archive. Vaultkeep creates it below:

```text
/var/lib/vaultkeep/tmp/<job-id>-<job-identity-hash>/<backup-id>/<job>.tar
```

Every component below `/var/lib/vaultkeep/tmp` is root-owned and mode `0700`; the TAR file is mode `0600`. Runtime preflight verifies free local space of at least the estimated TAR size plus the larger of 64 MiB or 10 percent of that estimate before reading source content. The estimate accounts for TAR block and header overhead and treats the full logical size of sparse files as required space.

The plaintext TAR is always unlinked in a `finally` cleanup path. Secure physical erasure is not guaranteed on journaling filesystems, copy-on-write filesystems, or SSDs. V1 password protection therefore protects the retained destination archive but does not claim that plaintext never reaches local storage.

Cleanup of the plaintext TAR is a pre-commit requirement. If deletion fails, Vaultkeep does not finalize the encrypted backup and reports the exact remaining path.

Vaultkeep creates encrypted archives with Debian's `7z` binary using argument-list subprocess execution, a private working directory, `-t7z`, `-mhe=on`, `-sccUTF-8`, and a bare `-p` switch. Read and test commands omit `-p` so 7-Zip prompts for the archive password rather than treating it as an explicitly empty password. Vaultkeep waits for the password prompt before sending the password through a no-echo child-process pseudo-terminal. Streamed extraction directs 7-Zip's messages to stderr with `-bso2`, keeping the inner TAR stream separate and allowing prompt detection. The password is never included in argv, the environment, logs, manifest data, or hook context.

## 10.4 Credential handling

The password must not be placed:

- directly in the main job configuration;
- on the command line;
- in logs;
- in the destination;
- in the manifest.

Use a separate root-readable file:

```text
/etc/vaultkeep/secrets/app.passphrase
```

Required permissions:

```text
owner: root
group: root
mode: 0600
```

Vaultkeep must validate:

- the path is absolute;
- the file exists and is a regular file rather than a symbolic link;
- the file is owned by root with group root and mode exactly `0600`;
- every parent directory is not writable by group or other users;
- the file can be opened with no-follow semantics;
- the decoded UTF-8 passphrase is not empty;
- the passphrase contains no null, carriage-return, or embedded newline characters.

The password file contains one UTF-8 passphrase line. Vaultkeep removes exactly one trailing line-feed byte and preserves every other character, including leading and trailing spaces.

V1 uses one unchanged password for every encrypted backup in a job and destination namespace. Password rotation within that namespace is a future enhancement. To change the password in v1, create a new job ID and destination namespace; retain the old password file for restoring and verifying the old namespace.

## 10.5 Archive integrity

Each archive has a SHA-256 checksum sidecar:

```text
backup-app-20260723T090000Z.tar.zst
backup-app-20260723T090000Z.tar.zst.sha256
backup-app-20260723T090000Z.tar.7z
backup-app-20260723T090000Z.tar.7z.sha256
```

The checksum must cover the final archive file.

The sidecar format is one lowercase hexadecimal SHA-256 digest, two spaces, the archive basename, and a trailing newline.

Vaultkeep verifies every archive before finalization.

V1 verification:

- archive command completed successfully;
- final temporary file exists;
- file is non-empty;
- SHA-256 calculation succeeds;
- for `.tar.zst`, `zstd --test` validates the complete compressed stream;
- for `.tar.zst`, TAR listing succeeds and every member path is relative, contains no `..` component, and is unique;
- for `.tar.7z`, `7z test` reads the password through a no-echo pseudo-terminal and validates the complete encrypted archive;
- for `.tar.7z`, listing without a password cannot reveal the encrypted inner member name;
- for `.tar.7z`, `7z list` confirms exactly one inner member named `{job}.tar`;
- for `.tar.7z`, `7z x -so` streams the inner TAR to `tar` without writing a second plaintext copy;
- the streamed inner TAR member list passes the same relative-path, traversal, and uniqueness checks as `.tar.zst`;
- second source digest matches the first.

---

## 11. Destination layout

Vaultkeep stores every backup in its own directory.

## 11.1 One directory per backup

Example configuration:

```yaml
destination:
  root: /mnt/backups/myapp
  name_template: "backup-{job}-{timestamp_utc:%Y%m%dT%H%M%SZ}"
```

Example result:

```text
/mnt/backups/myapp/
├── backup-myapp-20260723T090000Z/
│   ├── backup-myapp-20260723T090000Z.tar.zst
│   ├── backup-myapp-20260723T090000Z.tar.zst.sha256
│   └── backup-myapp-20260723T090000Z.json
├── backup-myapp-20260723T130000Z/
│   ├── backup-myapp-20260723T130000Z.tar.zst
│   ├── backup-myapp-20260723T130000Z.tar.zst.sha256
│   └── backup-myapp-20260723T130000Z.json
└── unrelated-directory/
```

Unrelated entries must be ignored.

Vaultkeep renders `destination.name_template` once for each new backup and calls the result the **backup base name**. The backup base name is the common artifact stem and the preferred directory name. It derives every final name:

```text
directory: <backup-base-name>
archive:   <backup-base-name>.<archive-format>
checksum:  <backup-base-name>.<archive-format>.sha256
manifest:  <backup-base-name>.json
```

`archive-format` is `tar.zst` or `tar.7z`. The directory provides a separate namespace for its files. Only directory names receive a numeric suffix when the preferred name is occupied; artifact filenames keep the original base name.

## 11.2 Template fields

V1 template fields are:

```text
{job}
{hostname}
{timestamp}
{timestamp_utc}
{source_hash}
{format}
```

Datetime fields use Python `strftime` notation:

```text
{timestamp_utc:%Y%m%dT%H%M%SZ}
```

Source-hash fields support precision-based truncation:

```text
{source_hash:.12}
```

`destination.root` and `destination.name_template` may also reference explicit runtime parameters supplied with repeatable `--param KEY=VALUE` command-line options. Runtime parameters are intended for non-secret selectors such as repository names:

```yaml
destination:
  root: /mnt/backups/{repo}
  name_template: "backup-{job}-{repo}-{timestamp_utc:%Y%m%dT%H%M%SZ}"
```

```bash
vaultkeep --config /etc/vaultkeep/jobs/app.yaml --param repo=nas-a run
```

Every runtime placeholder used by the destination configuration must be supplied. Extra unused runtime parameters are rejected. Runtime parameters must not use built-in placeholder names or `backup_id`, and they must not use format specifiers.

## 11.3 Template constraints

Templates must:

- use only built-in placeholders and supplied runtime-parameter placeholders;
- produce a non-empty name;
- not contain `/`;
- not contain `..`;
- not contain null bytes;
- not contain control characters;
- not escape the configured destination root;
- include a timestamp;
- not contain `{backup_id}`.

Vaultkeep uses the rendered backup base name as the preferred directory name. When a path already occupies that name, allocation selects the first available suffix starting at `-2`, then `-3`, and so on. Files, directories, and dangling symbolic links all occupy names. Local/CIFS commits reject collisions atomically. NFS checks for collisions under the shared lock before ordinary atomic rename; the empty-target race with non-cooperating writers is described in [Atomic backup creation](#12-atomic-backup-creation). A later run selects an available name.

The backup manifest is authoritative for backup identity and timestamps. Discovery accepts the configured base-name template with no suffix, a numeric collision suffix, or a backup-ID suffix. The manifest filename identifies the base name without ambiguously stripping numeric template fields. Discovery validates the base name against the template and the directory against that base name. Backup-ID suffixes must match the manifest ID. Discovery does not reconstruct authoritative metadata from directory names.

## 11.4 Destination discovery

Discovery rules:

1. list only immediate children of the destination root;
2. ignore dot-prefixed entries and temporary staging directories;
3. strictly match directory names against the configured base-name template with an optional numeric collision suffix or backup-ID suffix;
4. ignore all nonmatching entries;
5. require exactly one regular JSON manifest, derive its base name, and validate the base name and directory layout;
6. validate the manifest and derive the archive and checksum names from its archive format;
7. return normalized backup records;
8. warn about malformed matching entries;
9. never apply retention to unrelated content.

Matching-but-malformed entries are never automatically deleted. Their presence blocks retention plan calculation, including `prune --dry-run`. `verify` reports their paths and reasons; `list` displays the metadata inventory with warnings. Backups with valid suspect markers are publicly `SUSPECT` and excluded from successful state reconstruction and ordinary retention slots. Unresolved suspects are protected; validated compatible replacements permit guarded suspect cleanup.

---

## 12. Atomic backup creation

Temporary entries must never match final templates.

Example temporary directory:

```text
~$.partial-vaultkeep-myapp-550e8400e29b41d4a716446655440000/
```

Backup creation:

1. create temporary directory under destination root;
2. create archive inside it;
3. create checksum;
4. create manifest;
5. verify archive and source consistency;
6. flush and `fsync` the archive, checksum, manifest, and temporary directory;
7. atomically rename the directory to its final name.

The final directory rename is the backup commit point. Before this point, failures remove partial artifacts and leave the previous successful state unchanged. Required post-commit integrity, state, or hook failures fail execution while preserving committed artifacts. Ordinary cleanup failures retain the successful creation outcome with diagnostics.

Temporary and final directories are on the same destination filesystem. Local/CIFS finalization uses native atomic no-overwrite rename. NFS falls back only for unsupported rename flags and only under the exact history lock: check that the final path is absent, then atomically rename. Existing nonempty backup directories remain protected; a non-cooperating writer racing to create an empty target directory can have it replaced. Other rename failures propagate. Each manifest contains a collision-resistant backup ID; new final directory names use the template base name with a numeric suffix only when needed.

After writing files, Vaultkeep flushes file data and directory metadata. Durability remains subject to the filesystem and storage device, and to the server honoring flush requests for network shares. Flush errors remain failures.

The archive builder accepts already allocated staging archive and checksum paths,
verifies archive structure, calculates SHA-256 once, and validates the written
sidecar against that digest without rereading the archive. Manifest creation
belongs to the destination commit layer. After a configured `after_archive` hook,
the workflow verifies staging against the original digest before committing.
Finalization flushes artifacts and atomically renames the directory without changing
archive bytes, so it requires no repeated checksum read. After a configured
`on_success` hook, the committed archive is checked before retention against the
original builder digest held in memory as well as its sidecar and manifest.
Hook-writable metadata cannot replace that trusted digest. Absent hooks require
no additional checksum reads. These SHA-256 checks establish byte integrity and
do not repeat archive-structure verification. Checksum failures fail the run and
block retention; committed archives with demonstrated mismatches are marked SUSPECT.
Checksum reads pin the artifact directory, use nonblocking no-follow file opens,
and require a regular file on the opened descriptor before reading. Checksum
sidecar reads are bounded to the expected payload length plus one byte. A failed
SUSPECT marker write is reported alongside the original checksum mismatch without
replacing that mismatch as the primary integrity error.
The directory finalizer is implemented independently and commits a complete staging
directory only after the caller has added the manifest.

---

## 13. Manifest and state

New backup manifests, local job state files, and timer ownership registries use
two-space JSON indentation, sorted keys, and a trailing newline. Schema/layout version 2 uses fresh state and destinations; unsupported versions are
rejected rather than interpreted or migrated. Canonical JSON used for hashes and
fingerprints retains its compact serialization.

## 13.1 Backup manifest

Each backup directory contains one manifest named `<backup-base-name>.json`.

Example:

```json
{
  "manifest_version": 2,
  "application": "vaultkeep",
  "application_version": "0.1.0.dev0",
  "backup_id": "550e8400e29b41d4a716446655440000",
  "job": "myapp",
  "created_at": "2026-07-23T12:00:00+03:00",
  "created_at_utc": "2026-07-23T09:00:00Z",
  "source_digest": "sha256:...",
  "config_fingerprint": "sha256:...",
  "archive": "backup-myapp-20260723T090000Z.tar.zst",
  "archive_digest": "sha256:...",
  "archive_format": "tar.zst",
  "encrypted": false,
  "hostname": "homeserv",
  "replacement_identity": {
    "identity_version": 1,
    "source_scope": "{\"backup_mode\":\"combined\",\"exclude\":[],\"job\":\"myapp\",\"source_options\":{\"cross_filesystems\":false,\"follow_symlinks\":false,\"ignore_missing\":false},\"sources\":[{\"archive_path_mode\":\"prefix\",\"archive_prefix\":\"myapp\",\"exclude\":[],\"path\":\"/srv/myapp\"}]}",
    "consistency_mode": "files"
  }
}
```

Creation timestamps retain microsecond precision so rapid consecutive archives do
not collapse into second-resolution ties. Automatic cleanup also refuses a plan
that would delete the newly created recovery point, preserving the history with a
cleanup warning when ordering is ambiguous. Calendar retention still uses the
recorded local time and its existing deterministic tie rules.

The manifest must not contain secrets.

The manifest is immutable after the backup directory commit point. It records facts about archive creation and does not contain `unchanged_at` or other later run-history fields. An unchanged run must not rewrite a committed manifest.

`backup_id` is a lowercase 32-character UUIDv4 hexadecimal value generated once after change detection and reused in the temporary directory, manifest, local state, and operational output.

## 13.2 Local state

Job state is stored locally as a cache and operational record, not as the sole authority for backup existence.

State path:

```text
/var/lib/vaultkeep/jobs/<job-id>-<job-identity-hash>/state.json
```

`job-identity-hash` is the first 16 hexadecimal characters of SHA-256 over the canonical configuration path, a null separator, and the normalized job ID.

The implementation encodes the canonical configuration path with Python's lossless filesystem encoding, appends one null byte, and appends the exact validated ASCII job ID before hashing.

When runtime parameters are present, it appends a null separator and their sorted,
compact, ASCII JSON representation. For an independent file it then appends
`\0per-file\0` and the ASCII per-file destination key before hashing. The batch lock
uses the original identity without a file key.

State format version 1 contains:

- job ID and job-identity hash;
- `last_successful_backup`, containing the source digest, configuration fingerprint, backup ID, creation timestamp, backup path, and creating application version, or null;
- the current established local credential-generation fingerprint for password-protected jobs, or null;
- `last_unchanged_at_utc`, or null when no unchanged run has confirmed the current last successful backup;
- `last_run`, containing its UTC timestamp, `created`, `unchanged`, or `failed` result, and hook phase, duration, exit, timeout, and truncation outcomes without captured output, or null;
- the application version that last wrote the operational state.

State updates must be atomic.

Destination manifests are the source of truth for backup discovery and retention.

After a successful new backup, Vaultkeep sets `last_unchanged_at_utc` to null. After an unchanged run, it sets the field to the run timestamp in UTC. A failed run preserves the preceding value. State reconstructed from destination manifests starts with the field set to null because immutable manifests contain no unchanged-run history.

`last_unchanged_at_utc` means that source digest, configuration fingerprint, credential continuity where applicable, and the referenced destination backup passed the unchanged checks at that time. It does not mean that Vaultkeep performed a full archive-content verification.

Before returning `unchanged`, Vaultkeep verifies that the state matches the current configuration fingerprint, matches the current credential-generation fingerprint for a password-protected job, and references a valid backup in the current destination. Missing, corrupt, incompatible, or stale local state is reconstructed from destination manifests. Because manifests contain no credential-generation fingerprint, reconstruction for a password-protected job tests the newest valid encrypted backup with the current password before recording the current local fingerprint.

## 13.3 Missing or unusable state recovery

Vaultkeep executes without an existing `state.json`. A missing, empty, malformed, incompatible, or stale state file is a cache miss rather than a fatal application error.

Recovery is automatic and requires no CLI flag:

1. discover and classify entries in the configured destination;
2. select the newest complete, valid backup for the job using `created_at_utc` and `backup_id`;
3. reconstruct source digest, configuration fingerprint, backup ID, backup timestamp, archive path, and application version from its manifest;
4. for a password-protected job, test the selected encrypted backup with the current password and establish the current credential-generation fingerprint;
5. initialize non-reconstructable operational fields, hook outcomes, and `last_unchanged_at_utc` to null;
6. atomically write the reconstructed local state;
7. continue the normal digest and configuration comparison.

When no valid destination backup exists, Vaultkeep initializes empty local state and continues toward creation of a new backup. When valid destination state exists but does not match the current source digest or configuration fingerprint, Vaultkeep creates a new backup. When reconstruction cannot prove that returning `unchanged` is safe, Vaultkeep creates a new backup instead of skipping.

State absence never causes failure by itself. Independent safety failures still block execution, including an unavailable or unreadable destination, an unwritable state directory, or failure to establish encrypted credential continuity.

Reconstruction never modifies a destination archive or manifest. The run reports that local state was reconstructed.

The reconstruction API consumes typed `BackupStateRecord` values containing facts from already validated destination manifests. Manifest parsing and destination discovery produce those records. This boundary keeps local-state recovery independent from destination scanning and does not treat unvalidated JSON as a recovery source.

---

## 13.4 Replacement identity and suspect classification

Run change detection discovers strict version-2 metadata for both archive formats.
The active replacement class describes configured source coverage and consistency,
independently of content, compression, retention, encryption settings, or matcher
implementation details. Offline classes also identify the logical app, owner, and
data directory. Incompatible classes are preserved. Suspects never establish local
successful state or credential continuity. Before `UNCHANGED`, the newest eligible
archive and any referenced replacements must satisfy current checksums; unresolved
compatible suspects force a new archive. Operational inspection failures fail closed.

`.vaultkeep-suspect` is a bounded strict regular JSON marker with `reason`,
`detected_at`, and optional `replacement_backup_id`. Atomic durable writes preserve
the original reason/time. A reference resolves only to a unique compatible committed
unmarked archive in the same independent history. Invalid, absent, self/circular,
cross-history, or suspect targets authorize no deletion. Destination records remain
authoritative after relocation, restart, or local state loss.

After reliable creation, required successful state persistence, and `on_success`,
the engine records compatible replacement references, rediscovers metadata, validates
the complete per-history cleanup plan, and executes guarded deletion. Suspects do
not fill ordinary retention slots. Unresolved suspects remain protected; superseded
suspects can be removed independently of ordinary retention counts. References retain
their replacement dependencies even if suspect deletion fails. The pruner validates
exact regular artifacts and current replacement SHA-256 against both immutable
manifest and sidecar before deletion, without adding full decompression to prune.
Malformed matching entries block destructive work in the affected namespace.

Required state/hook failures preserve all archives and fail execution. Ordinary cleanup
planning, marker-update, or pruning failures preserve `created` with a cleanup warning
and recorded operational diagnostic; partial deletion counts are retained. Corruption
found in the newly committed archive fails execution even when discovered during
cleanup, including when its suspect marker cannot be persisted. No cleanup
runs for `UNCHANGED`, failed creation, or a suspect new archive. Explicit `verify`
performs full inspection under the same shared lock and marks demonstrated corruption;
credentials, missing tools, or temporary I/O failures alone do not establish corruption.
Inventory and status remain metadata-only and never mutate records.

Replacement source scope is canonical, versioned metadata describing job ID, backup
mode, source roots and archive layout, exclusions, and traversal/missing-source
policies. It describes configured coverage rather than current contents and can be
compared without the original YAML. Both `manifest_version: 2` and replacement
`identity_version: 1` are explicit requirements; missing versions are malformed.

Replacement requires equal source scope and consistency mode. Offline histories
also require equal logical application name, canonical username, and normalized
data directory. UID and matcher details are not part of replacement identity,
although both affect runtime enforcement and fingerprints. Retention, compression,
archive format, encryption settings, password-file paths, notifications, and logging
do not define the replacement class. Format/encryption changes still require an
independently verified and recoverable replacement. Incompatible histories neither
authorize deletion nor force endless creation in the current class.

A suspect whose replacement disappears, becomes suspect, or no longer satisfies the
relationship is unresolved again. A later valid replacement may supersede it while
preserving its original reason and detection time. Conflicting or duplicate backup
IDs block authorization. A valid reference survives a failed deletion; the surviving
superseded suspect does not alone force another archive. Neither a local state cache
nor Trigger history can override these destination facts.

If recording established corruption fails, the affected history permits no
destructive cleanup. Before commitment, known-invalid staging artifacts are removed
rather than committed as suspects. Committed archives and manifests remain immutable;
classification changes only the separate marker.

Pending deletion retains the complete original suspect marker (reason, timestamp,
and replacement ID) alongside an immutable manifest snapshot. Active pending suspects
participate in unresolved-replacement detection before UNCHANGED: a missing, invalid,
suspect, pending, incompatible, or checksum-corrupt designated replacement forces
fresh creation. Pending intent itself never supplies recovery evidence. A new verified
compatible backup can satisfy the dependency without rewriting original deletion
intent; each cleanup invocation resolves and checks dependencies anew.

Discovery retains pending and orphan collections through active-history filtering,
inventory aggregation, and status reconstruction. Pending history compatibility uses
the stored ReplacementIdentity. Inactive, incompatible, deleted, and excluded per-file
histories remain visible and protected from automatic and manual cleanup; pending
state does not override those boundaries. Restoring compatible configuration and a
healthy surviving point makes pending cleanup actionable again. Empty per-file
orphan cleanup also requires the current selected source namespace; missing,
excluded, and symbolic-link sources leave those directories protected.

## 14. Retention model

Vaultkeep uses count-based, calendar-bucket retention.

Each retention value defines how many distinct recovery points to keep for that tier:

```yaml
retention:
  hourly: 24
  daily: 7
  weekly: 8
  monthly: 12
  yearly: 3
```

Vaultkeep evaluates enabled tiers from coarsest to finest:

```text
yearly → monthly → weekly → daily → hourly
```

For each enabled tier, Vaultkeep:

1. limits candidates to the retention horizon established by the next enabled coarser tier;
2. groups eligible valid backups into that tier's calendar buckets;
3. selects the newest backup from each bucket;
4. retains the configured number of newest buckets;
5. establishes the horizon for the next enabled finer tier.

After every enabled tier is evaluated, Vaultkeep combines all tier selections and marks for deletion only backups selected by no tier.

A single backup can satisfy several tiers. For example, the newest backup of a day can also be the weekly and monthly recovery point.

Retention values are counts, not maximum ages. `hourly: 24` retains recovery points from the newest 24 eligible distinct hours that contain backups. Those hours can span more than 24 elapsed hours when backups are infrequent, but cannot extend beyond the horizon established by the next enabled coarser tier.

Backups are not deleted merely because time passes. If the source remains unchanged and no new backup is created, existing backups remain. The automatic `run` workflow evaluates retention only after a new backup has been successfully finalized. The explicit `prune` command evaluates the current policy without creating a backup.

A tier value of `0` disables that tier. At least one tier must be greater than zero. A separate `keep-last` setting does not exist because every enabled tier retains the newest valid backup.

Changing retention configuration does not force a backup because retention is excluded from the configuration fingerprint. Operators apply a changed retention policy with `prune` or inspect it first with `prune --dry-run`.

## 14.1 Bucket definitions

V1 bucket definitions:

- hourly: local calendar year, month, day, hour, and UTC offset;
- daily: local calendar date;
- weekly: ISO week-year and ISO week number;
- monthly: calendar year and month;
- yearly: calendar year.

V1 derives the bucketing timezone from the offset-aware local timestamp stored in the manifest. Including the UTC offset in the hourly key distinguishes a repeated daylight-saving hour.

The manifest preserves both local and UTC timestamps. “Newest” is ordered by `created_at_utc`; equal timestamps use the lowercase `backup_id` as a deterministic tie-breaker.

## 14.2 Cascading tier horizons

A finer tier cannot retain a backup older than the range represented by the next enabled coarser tier.

The tier order is:

```text
hourly < daily < weekly < monthly < yearly
```

After selecting a coarser tier, Vaultkeep identifies its oldest retained bucket. A candidate for the next enabled finer tier is eligible only when the candidate's timestamp, projected into the coarser tier's bucket type, is equal to or newer than that oldest retained bucket.

Examples:

- when `daily` is enabled, `hourly` cannot select a backup from a local date older than the oldest retained daily bucket;
- when `weekly` is the next enabled coarser tier, `daily` cannot select a backup from an ISO week older than the oldest retained weekly bucket;
- when `monthly` is the next enabled coarser tier, `weekly` cannot select a backup whose timestamp falls in a month older than the oldest retained monthly bucket;
- when `yearly` is the next enabled coarser tier, `monthly` cannot select a backup from a year older than the oldest retained yearly bucket.

A disabled tier establishes no horizon and is skipped when locating the next enabled coarser tier. An enabled tier with no enabled coarser tier is limited only by its configured bucket count. This preserves configurations with only one enabled tier.

The cascading rule limits only selection by finer tiers. A recovery point already selected by a coarser tier remains retained through the final union.

A finer tier's configured count is a maximum. The tier retains fewer recovery points when its coarser horizon contains fewer eligible buckets than the configured count.

## 14.3 Participation and deletion safety

Only complete, valid, unmarked backups recognized through the configured naming rule and manifest participate in retention counts. Suspects remain outside those counts. An unresolved suspect is protected; a superseded suspect becomes eligible for guarded deletion after its compatible replacement is validated.

Vaultkeep ignores unrelated content, dot-prefixed entries, and temporary staging directories. A directory that matches the configured template but contains a malformed or incomplete backup is never automatically deleted and blocks destructive pruning until an operator resolves it. `verify` reports matching malformed entries, and `list` displays inventory warnings with incomplete retention decisions. `prune --dry-run` refuses a malformed destination instead of displaying a partial plan. Valid suspect and prune-pending markers are recognized metadata; unexpected entries
and invalid markers still block pruning. Pending backups never satisfy retention,
state reconstruction, replacement evidence, or survivor requirements, even when all
original artifacts remain. Matching empty real directories are EMPTY_ORPHAN entries,
not malformed backups; under the destination lock only their empty directory entry
may be removed. Nonempty unknown entries remain protected.

A backup is eligible for deletion only when:

- it is an unmarked backup selected by no enabled retention tier, or a suspect with a valid compatible replacement;
- its layout and metadata are valid;
- every relevant destination entry in that independent history has been classified successfully;
- the complete retention plan for that history has been calculated successfully;
- current checksums establish an eligible recovery point and validate every required replacement before deletion.

Each `per_file` child is an independent history: successful child A can complete
cleanup even if child B and the aggregate execution fail. No history's success
authorizes another's deletion. Deleted or excluded source histories and incompatible
classes are preserved. If malformed metadata prevents establishing a narrower safe
boundary, the affected containing namespace is blocked rather than guessed.

Before deleting, refresh discovery under the history lock, calculate the complete
plan, and revalidate exact known artifacts and required replacement checksums.
Before candidate modification, including marker publication, hash at least one
surviving eligible recovery point of the same history against its actual archive,
sidecar, and immutable manifest. Apply the same gate when resuming pending cleanup;
original intent does not replace a current compatible healthy survivor.
Metadata-only inventory and dry-run observations never authorize later deletion.
Persist versioned `.vaultkeep-prune-pending` intent before the first artifact unlink.
Store exact derived artifact names through the manifest snapshot, backup/job/directory
identity, ReplacementIdentity, and full original suspect metadata. Validate remaining
manifest/suspect metadata against that snapshot, allow already-missing expected
artifacts, and reject unexpected entries, directories, links, and duplicate IDs.
Pending validation checks every known artifact with a no-follow file open and
`fstat` through the directory descriptor, even if a network directory listing
omits it. Archive contents are not read. A cached positive path `stat` is not proof
that a deleted artifact remains accessible. Stale listings and attributes of
already-deleted expected artifacts do not invalidate deletion intent. ENOENT from
an expected artifact's open or unlink is treated as already deleted; confirmed
missing entries are skipped rather than unlinked again. Unlinks are not retried.
A missing marker, unexpected listed names (even stale ones),
unsafe file types, invalid metadata, and other filesystem errors remain barriers.
Final entry validation uses these direct observations rather than raw listing
equality before removing the marker. A file that actually reappears after unlink
still blocks marker removal and defers cleanup. Complete unmarked backups still
require all artifacts; this tolerance applies only to validated pending intent.
Prepare the flushed marker in private `.vaultkeep-prune-tmp` storage outside committed
backups on the same filesystem. Publish with descriptor-relative Linux
`renameat2(RENAME_NOREPLACE)`, never an overwriting rename or directory rename. Flush
the affected directories before unlinking artifacts. Unsupported operations defer
cleanup; publication collisions stop the invocation without retry.

Marker preparation requires the exact destination's validated held lock and a
parent descriptor identifying that destination. Request owner-only modes on all
filesystems. On local/NFS filesystems, require the preparation directory to be owned
by the execution user and have no group/other permission bits. On validated `cifs`
or `smb3` destinations, rely on the destination's server/share ACLs and mount access
controls instead of mount-defined Unix ownership/mode values. This exception changes
only that permission gate; no-follow descriptors, same-filesystem validation,
exclusive temporary-file creation, no-replace publication, and all flush requirements
remain mandatory. Displayed CIFS permissions are not proof of private access.

Open validated parent and backup directory descriptors with directory-only/no-follow
flags; inspect, unlink, and flush relative to pinned descriptors. Recheck the parent
entry against the opened directory before removing it through the parent descriptor.
Do not fall back to path-based destructive operations. Flush artifact removals before
removing the intent marker, flush marker removal, then rmdir and flush the parent.
A failed final rmdir leaves an empty orphan recoverable on a later cleanup pass.
Any filesystem failure stops the affected destination's pass, preserving intent and
remaining artifacts where possible. No same-execution retry or recursive fallback is
permitted. Pending cleanup precedes new deletions after complete plan validation.

Full decompression remains explicit `verify` work rather than a requirement on every
prune. Deletion removes only validated regular artifacts and the known marker, then
the directory; it never uses unrestricted recursive removal.

A referenced replacement remains protected until its dependent suspect is removed
or another validated replacement is established. If suspect deletion fails, preserve
the replacement rather than assuming the planned deletion succeeded. Partial marker
updates must not authorize partial cleanup from an unvalidated plan. Explicit prune
uses the same rules; automatic cleanup runs only after reliable new creation and
successful required state persistence and hooks, never after `UNCHANGED`.

The retention module returns a `RetentionPlan` and never deletes files directly. The destination module performs only deletions authorized by that complete plan. `list` separates metadata classification (ELIGIBLE, SUSPECT, PRUNE_PENDING,
EMPTY_ORPHAN, INVALID) from per-backup `KEEP`, `PRUNE`, `PROTECTED`, or `UNKNOWN`
decisions and tier columns; `prune --dry-run` displays the cleanup plan without mutation. A replacement reference does not require wall-clock ordering: a clock correction must not invalidate an independently verified replacement.

Verification reserves VERIFIED for successful checksum and archive-content checks.
Pending/orphan entries receive skipped labels and separate totals. A pending-only
history, including pending/orphan combinations without a verified recovery point,
returns DestinationError (exit 5), never zero-backup VERIFIED. Successfully verified
backups with pending entries and no failures return verified (exit 0) with cleanup
warnings. Malformed metadata produces exit 5; archive verification failures produce
exit 7 and take precedence. Each independent per-file history follows the same rules,
and output aggregates successful counts and diagnostics. Truly empty destinations
retain existing behavior. Verification does not run cleanup.

---

## 15. Lifecycle hooks

V1 supports one command for each lifecycle phase:

```yaml
hooks:
  before_check: null
  before_archive: null
  after_archive: null
  on_success: null
  on_failure: null
  on_unchanged: null
```

The `hooks` section is optional. Omitting it is equivalent to setting every phase to `null`.

A configured hook is a strict object:

```yaml
hooks:
  before_check:
    command: '/usr/local/sbin/prepare-app-backup --job "{job}"'
    timeout_seconds: 300
```

`command` is a non-blank shell command string with no null characters. Argument lists are not accepted. `timeout_seconds` is an integer from 1 through 3600 and defaults to `300`.

Commands use POSIX shell syntax and support shell built-ins, pipelines, redirection, variable expansion, command substitution, and command sequences. Configurable hook environments and configurable failure policies are not supported. Each phase starts a separate shell, so changes made by `cd` or `export` do not persist across phases.

Hook templates use the same built-in value mapping as destination names: `{job}`, `{hostname}`, `{timestamp}`, `{timestamp_utc}`, `{source_hash}`, and `{format}`. Timestamp fields accept datetime format specifiers; `source_hash` accepts positive precision truncation such as `{source_hash:.12}` and omits the `sha256:` prefix. Other fields do not accept formatting. Conversions and nested fields are rejected during semantic validation, before any hook runs.

Recognized placeholders expand in unquoted text and double-quoted shell arguments. Single-quoted shell text, escaped placeholders, comments, and quoted here-document bodies remain literal. Unquoted here-document bodies allow expansion. Existing `${VAR}` expressions and other shell braces retain their meaning; unknown template fields remain literal text. Template values are passed through private environment variables and referenced from the compiled command; their contents never become shell source. Authors still quote expansions to avoid shell word splitting and globbing.

The workflow captures the hostname once per run and uses it for hook templates, destination naming, and the manifest. Before the archive timestamp is assigned, hook timestamps use the lifecycle start time. Later hooks use the archive creation timestamp, or the unchanged-check timestamp for `on_unchanged`; `{timestamp_utc}` is the same instant converted to UTC. `{source_hash}` is empty before hashing succeeds and is retained in the failure context immediately after hashing, including failures before archive allocation. `{format}` is available in every phase.

## 15.1 Phase semantics

- `before_check`
  - runs after runtime preflight and before source discovery or hashing;
  - prepares dumps, snapshots, or other source material.

- `before_archive`
  - runs only after change detection determines that a backup is required;
  - runs after the backup ID and intended final paths are assigned and before archive source reads begin;
  - quiesces an application or performs final preparation;
  - is followed by the repeated offline check and a fresh source snapshot/digest, which becomes the archive baseline. Source changes after that refresh fail consistency checks. Source-hash naming and subsequent hook context use the refreshed digest.

- `after_archive`
  - is armed before `before_archive` is invoked or, when no `before_archive` exists, before archive source reads begin;
  - receives exactly one execution attempt when armed: immediately after `before_archive` failure or after the source-read and second-digest phase ends;
  - also runs after archive-creation or source-consistency failure;
  - releases a quiesced application or removes temporary preparation state before destination commit.

- `on_success`
  - runs after commitment, committed metadata validation, and required successful state persistence; its output is checksum-checked against the original archive digest before any replacement references or retention deletion.

- `on_failure`
  - runs once after a caught workflow failure when hook lifecycle execution has started;
  - runs after `after_archive` when that hook was armed.

- `on_unchanged`
  - runs after unchanged detection and before the final unchanged result is recorded.

When `before_check` creates state that requires cleanup, the job configures the cleanup executable in `on_success`, `on_failure`, and `on_unchanged`. Vaultkeep does not infer or synthesize that cleanup.

Hook lifecycle execution starts only after CLI, schema, semantic, runtime, hook-shell, and lock validation succeed. Invalid configuration, failed runtime preflight, or lock contention does not execute any hook. Shell syntax errors and missing commands are reported when the corresponding hook runs. Operating-system termination, process kill, kernel failure, and power loss cannot guarantee terminal-hook execution.

## 15.2 Execution contract

Vaultkeep executes each command as `/bin/sh -c <command>`. The subprocess call passes these three arguments explicitly with `shell=False`; `/bin/sh` interprets the command string.

Before execution, Vaultkeep resolves and validates `/bin/sh`:

- the configured and resolved shell paths and their parent components are owned by root in root mode, or by root or the calling user in user mode;
- every traversed directory is not writable by group or other users;
- symbolic links have trusted ownership and resolve to a path that passes the same checks; their permission bits are not treated as file writability;
- the resolved shell target exists and is a regular executable file;
- the target is not writable by group or other users.

The shell resolves commands using the fixed hook `PATH` or explicit paths. Vaultkeep does not parse arbitrary shell code to validate individual commands, scripts, or shebang interpreters. Hook authors must securely manage all invoked code. Hooks are trusted code running under the job's execution identity.

The shell's exit status determines hook success. A command sequence normally returns the last command's status, and a pipeline normally returns the last pipeline command's status. Authors use `&&` or explicit error handling when earlier failures must stop execution.

Execution uses:

- working directory `/`;
- standard input connected to `/dev/null`;
- a new process group;
- a fixed minimal environment;
- captured standard output and standard error;
- a limit of 1 MiB for each captured stream.

Output beyond the limit is discarded and reported as truncated. Normal logs contain hook phase, executable path, duration, exit status, timeout status, and truncation status. Summaries and captured output use `INFO` severity and respect `logging.level`. Captured output is logged only when `logging.include_command_output: true`, with each nonempty stream labeled separately and decoded as UTF-8 with invalid bytes replaced. Output is logged before a failed hook result is raised. Hook authors are responsible for keeping enabled output free of secrets.

On timeout or Vaultkeep cancellation, Vaultkeep sends `SIGTERM` to the complete hook process group, waits 10 seconds, sends `SIGKILL` when processes remain, and reaps the group before continuing.

## 15.3 Hook environment

The fixed base environment contains:

```text
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
LANG=C.UTF-8
```

Vaultkeep adds:

```text
VAULTKEEP_JOB
VAULTKEEP_CONFIG
VAULTKEEP_BACKUP_ID
VAULTKEEP_SOURCE_DIGEST
VAULTKEEP_DESTINATION
VAULTKEEP_ARCHIVE
VAULTKEEP_BACKUP_DIRECTORY
VAULTKEEP_RESULT
VAULTKEEP_STAGE
VAULTKEEP_FAILED_STAGE
VAULTKEEP_ERROR
VAULTKEEP_VERSION
```

`VAULTKEEP_STAGE` is the current hook name. `VAULTKEEP_RESULT` is `running`, `created`, `unchanged`, or `failed`. `VAULTKEEP_FAILED_STAGE` identifies the primary failed workflow stage and is empty when no primary failure exists. Values that do not exist at a phase are empty strings. Archive and backup-directory values are intended final absolute paths rather than temporary paths. `VAULTKEEP_ERROR` contains a concise sanitized error summary.

Passwords, password-file paths, password-derived values, inherited environment variables, and arbitrary configuration values are absent from the hook environment.

Hook command strings and arguments are visible through the operating-system process list. They must not contain passwords, tokens, or other secrets; a hook reads required secrets from a separately managed file readable by the job's execution identity. Context values are passed as environment data and expanded by the shell; Vaultkeep does not substitute their contents into shell source. Authors quote expansions such as `"$VAULTKEEP_ERROR"` to preserve them as single arguments.

## 15.4 Failure semantics

- A non-zero exit, timeout, signal, or launch failure from `before_check` or `before_archive` fails the pre-commit workflow with hook exit code `11`.
- `after_archive` failure fails the pre-commit workflow with exit code `11` when no earlier error exists. When an earlier error exists, that error and its exit code remain primary and the cleanup-hook failure is reported as secondary.
- `on_failure` failure never replaces the primary workflow error or triggers another hook.
- `on_success` failure preserves the committed backup and every older backup, records a post-commit hook failure, and returns exit code `11`. Post-hook integrity verification is still attempted using pre-hook artifact paths and trusted metadata. A verification failure is reported independently alongside the hook error without changing the hook exit code. A valid archive is not marked SUSPECT merely because the hook failed; demonstrated checksum mismatches are marked SUSPECT, while inaccessible artifacts are reported as verification errors. Neither failure permits retention.
- `on_unchanged` failure leaves the last successful backup state unchanged, records an unchanged-result hook failure, and returns exit code `11`.
- Failure of `on_success` or `on_unchanged` does not invoke `on_failure`.

Hook configuration is excluded from the backup-relevant configuration fingerprint. Changing a hook does not by itself create a new backup.

---

## 16. Configuration validation

Validation must be strict and multi-stage.

## 16.1 Parse validation

Check:

- valid YAML;
- root is a mapping;
- duplicate keys are rejected;
- unsupported YAML constructs are rejected.

## 16.2 Schema validation

Check:

- required sections exist;
- required properties exist;
- values have exact expected types;
- unknown properties are fatal;
- unsupported config versions are fatal;
- enum values are valid;
- integer ranges are valid;
- booleans are actual booleans.

Example invalid values:

```yaml
hourly: "24"
hourly: -1
hourly: 2.5
enabled: "yes"
```

## 16.3 Semantic validation

Check cross-field relationships:

- one or more sources are configured;
- source paths are absolute;
- rendered destination root is absolute;
- when configured, the destination marker path is relative and has no null characters or `..` components;
- when configured, the expected filesystem type is one kernel filesystem name;
- destination is not inside a source;
- sources do not overlap;
- `name_template` is present;
- effective naming includes a timestamp;
- template placeholders are built-in placeholders or supplied runtime parameters;
- `name_template` does not contain `{backup_id}`;
- `tar.zst` requires `encryption.mode: none` and forbids `password_file`;
- `tar.7z` requires `encryption.mode: password` and an absolute `password_file`;
- `archive.compression_level` is an integer in the range for the selected format;
- at least one retention tier is greater than zero;
- the `schedule` section is present for every job;
- `schedule.enabled` is a boolean;
- when `schedule.enabled` is true, the schedule interval is hourly, daily, weekly, or monthly;
- when `schedule.enabled` is true, exactly one of `schedule.at` and `schedule.window` is set;
- when `schedule.enabled` is true, schedule weekday and month-day fields match the selected interval;
- each configured hook is null or contains only `command` and `timeout_seconds`;
- each hook command is a non-blank shell command string;
- hook command strings contain no null characters;
- hook timeouts are integers from 1 through 3600;
- future-enhancement fields from metadata extensions are absent.

Future configuration versions add the cross-field rules for their associated features when those features are implemented.

## 16.4 Runtime validation

Before a real backup, check:

- the effective user is root;
- the configuration is a regular root-owned file that is not writable by group or other users;
- sources exist;
- sources are readable;
- destination exists;
- the actual destination filesystem type matches `expected_fstype`, when configured;
- destination marker exists as a regular file, when configured;
- destination is writable, checked after the configured safety checks;
- required commands exist;
- every configured hook executable and resolved parent path passes section 15 ownership, type, mode, and executability checks;
- `/usr/bin/7z` belongs to Debian's `7zip` package and passes Vaultkeep's stdin-password and encrypted-header compatibility check for `tar.7z`;
- password-file security requirements pass for `tar.7z`;
- `/var/lib/vaultkeep/tmp` is secure, writable, and has sufficient free space for `tar.7z`;
- state directory is writable;
- temporary paths can be created;
- system clock and timezone are usable.

## 16.5 Unknown properties

Unknown properties must always be fatal.

Example:

```yaml
logging:
  levle: info
```

Expected error:

```text
Configuration error: logging.levle
Unknown property. Did you mean: logging.level?
```

There is no permissive production mode.

## 16.6 Error reporting

Validation collects all independently detectable errors in one pass. Runtime checks that depend on a prior successful check stop when their prerequisite fails.

Example:

```text
Configuration contains 3 errors:

1. retention.hourly
   Expected a non-negative integer, received "24".

2. destination.name_template
   Unknown placeholder: {date}.

3. logging.levle
   Unknown property. Did you mean: logging.level?
```

## 16.7 Validation commands

```bash
vaultkeep --config job.yaml validate
vaultkeep --config job.yaml validate --schema-only
```

`validate` performs schema, semantic, and runtime validation.

Full `validate`, `run` preflight, and non-dry-run `prune` check destination access by
creating a private temporary directory, writing a small file, atomically renaming the
nonempty directory with the same filesystem-specific operation used for backup finalization,
and removing the probe. Configured filesystem type and marker checks precede probe
creation. Failures name the operation and destination; cleanup failures report the
remaining probe path and preserve any preceding probe error. The probe holds or
reuses a exact history lock, with the same NFS empty-target race limitation
as finalization. The probe checks current access under the calling identity, not future access
or the durability of a completed backup.

`validate --schema-only` does not require sources or destinations to be mounted.

Command-specific runtime validation is:

- `run`: sources, destination, configured filesystem type and marker, state path, `tar`, and the command required by the selected archive format;
- `list`: destination, configured filesystem type and marker, and manifest access; source existence is not checked;
- `verify`: all `list` checks plus archive readability, `tar`, `zstd` for `.tar.zst`, and `7z` plus password validation for `.tar.7z`;
- `prune`: all `list` checks plus destination write access unless `--dry-run` is set.

Timer-management commands additionally require root, systemd as the active system manager, systemd version 247 or newer, a managed configuration path, `systemctl`, and `systemd-analyze`.

---

## 17. CLI design

Global version command:

```bash
vaultkeep --version
```

Output:

```text
0.1.0.dev0
```

Main commands:

```bash
vaultkeep [--user] --config job.yaml [--param KEY=VALUE ...] run
vaultkeep [--user] --config job.yaml [--param KEY=VALUE ...] validate
vaultkeep [--user] --config job.yaml [--param KEY=VALUE ...] validate --schema-only
vaultkeep [--user] --config job.yaml [--param KEY=VALUE ...] list
vaultkeep [--user] --config job.yaml [--param KEY=VALUE ...] verify
vaultkeep [--user] --config job.yaml [--param KEY=VALUE ...] prune
vaultkeep [--user] --config job.yaml [--param KEY=VALUE ...] prune --dry-run
```

Any command that accepts `--config` also accepts repeatable `--param KEY=VALUE`. `--param` is rejected for commands that do not operate on one explicit configuration, such as `schedules`.

`--version` and `validate --schema-only` run without root privileges. In root mode, runtime validation, `run`, `list`, `verify`, `prune`, and every timer command require effective user ID `0` in the installed v1 product. In user mode, those operational commands run as the calling user with `--user`, use per-user state, temporary, lock, configuration, and systemd user-timer locations, and are limited to files and destinations available to that user. Tests use explicit temporary path overrides and do not weaken the root-mode production check.

Timer commands:

```bash
vaultkeep [--user] --config <job.yaml> [--param KEY=VALUE ...] schedule install
vaultkeep [--user] --config <job.yaml> [--param KEY=VALUE ...] schedule update
vaultkeep [--user] --config <job.yaml> [--param KEY=VALUE ...] status [--json] [--verbose]
vaultkeep [--user] --config <job.yaml> [--param KEY=VALUE ...] schedule next
vaultkeep [--user] --config <job.yaml> [--param KEY=VALUE ...] schedule disable
vaultkeep [--user] --config <job.yaml> [--param KEY=VALUE ...] schedule remove
```

Bulk timer commands:

```bash
vaultkeep [--user] schedules list
vaultkeep [--user] schedules sync
vaultkeep [--user] schedules sync --dry-run
vaultkeep [--user] schedules validate
```

The root-mode jobs directory defaults to:

```text
/etc/vaultkeep/jobs
```

The user-mode jobs directory defaults to `${XDG_CONFIG_HOME:-~/.config}/vaultkeep/jobs`.

The CLI provides a jobs-directory override for testing and nonstandard installations.

## 17.1 Common execution and job status

Manual `run`, Schedule's generated systemd service, and Trigger's worker child all
invoke `vaultkeep.backup.workflow.run_backup`. Initiators decide when to execute;
`vaultkeep.backup` owns locking, the entire execution lifecycle, progress, outcomes,
and execution diagnostics. Trigger and Schedule are sibling initiation packages;
Backup imports neither of them.

`vaultkeep status` independently collects Backup, Trigger, and Schedule evidence.
One collected interpretation feeds human and JSON renderers. It reads no sources or
destination archives, performs no runtime preflight, takes no locks, reconciles no
attempts, and never writes or repairs records. See the [operational status reference](../status.md).

The engine acquires the parent job lock before semantic/runtime checks and progress.
It stamps that held lock with a fresh execution ID. Rejected invocations publish
nothing. Per-file children retain independent archive state but share the parent
execution's lock, phase stream, and aggregate result.

Alongside archive `state.json`, `execution.json` contains a current execution start
and the preceding attempt's result. It uses private atomic JSON replacement, file
and directory fsync, and bounded validated reads. A start includes execution ID,
UTC time, PID and process creation time when available. Final evidence adds result,
completion time, duration, exit code/signal and concise reason after cleanup and all
remaining workflow work. Archive state still retains the last successfully created
backup and credential/change-detection facts; it cannot establish execution completion.

A killed process leaves an unfinished start. Readers report its outcome as UNKNOWN;
current activity is independently IDLE when the lock is reliably free. The next owning
execution retains that uncertain attempt as its previous result. Caught SIGTERM and
interruptions record INTERRUPTED after normal cleanup. Failures before archive-state
persistence and after commit use the same result path. A post-commit failure preserves
its archive. The private execution log rotates at 64 KiB with one retained segment.

The engine atomically publishes `progress.json` on phases and a ten-second heartbeat.
Live activity requires matching execution/lock ownership, PID and creation time, and
valid ordered timestamps no more than thirty seconds old. Linux `/proc/locks` supplies
lock ownership without acquiring any lock. A reliably free lock establishes IDLE even
without execution history. Unavailable ownership, or a held lock without verified live
telemetry, means UNKNOWN activity. A released lock alone never proves completion;
a reliable completion record wins over stale progress. The lock's execution stamp detects
a new attempt whose telemetry writes failed, including on filesystems with coarse timestamps. Progress,
logging, and completion-record I/O remain best-effort and never fail archive work.

Trigger retains requests, launch records, receipts and recovery summaries because
child completion and submission uncertainty govern safe orchestration. Its notifications
cover application monitoring, dispatch, and recovery; it does not poll backup progress
or duplicate execution result alerts. Backup generates execution notifications directly
from the common lock-owning lifecycle, including heartbeat phase updates and authoritative
results. Shared desktop discovery and asynchronous delivery live in `vaultkeep.notifications`.
Job YAML `desktop_notifications.backup.enabled` and `desktop_notifications.trigger.enabled` independently
control the categories, with shared command and timeout settings. Notification delivery
never changes operational state. Schedule owns timer rendering and health, without
execution state or result classification; scheduled jobs use the same Backup notifications.

## 17.2 Logging

Default behavior:

- human-readable output on interactive terminals;
- useful structured fields in systemd journal;
- no secret values;
- clear result summary;
- verbosity controlled through CLI flags.

V1 flags:

```text
--quiet
--verbose
--debug
```

`--version` must bypass normal logging.

---

## 18. Scheduling

Scheduling is handled by systemd, with one timer instance per backup job.

Users do not need to write or manage timer units manually.

The installer installs shared templates:

```text
vaultkeep@.service
vaultkeep@.timer
```

Vaultkeep manages per-job timer instances and drop-ins.

## 18.1 Job schedule

Configuration:

```yaml
schedule:
  enabled: true
  interval: daily
  window: "01:00-05:00"
  persistent: true
```

V1 intervals:

```text
hourly
daily
weekly
monthly
```

Examples:

Hourly:

```yaml
schedule:
  enabled: true
  interval: hourly
  window: "00:05-00:55"
  persistent: true
```

Daily:

```yaml
schedule:
  enabled: true
  interval: daily
  window: "01:00-05:00"
  persistent: true
```

Weekly:

```yaml
schedule:
  enabled: true
  interval: weekly
  day: sunday
  window: "01:00-06:00"
  persistent: true
```

Monthly:

```yaml
schedule:
  enabled: true
  interval: monthly
  day: 1
  at: "03:30"
  persistent: true
```

`at` selects an exact local wall-clock time:

```yaml
schedule:
  enabled: true
  interval: daily
  at: "03:30"
```

`at` and `window` are mutually exclusive.

When `schedule.enabled` is `true`, `interval` is required and exactly one of `at` or `window` is required. `persistent` defaults to `true`.

The `schedule` section is required even for manual-only jobs. When `enabled: false`, the minimal valid block is:

```yaml
schedule:
  enabled: false
```

When `enabled: false`, other schedule fields are optional and are not required for manual `run`, `list`, `verify`, or `prune`. `enabled: false` prevents timer installation and causes `schedules sync` to disable an existing unparameterized instance.

For daily, weekly, and monthly intervals, `at` and window endpoints use local `HH:MM` wall-clock time. V1 windows must end later than they start on the same day; windows crossing midnight are invalid.

For hourly intervals, `HH:MM` values are offsets within every hour. The hour component must be `00`, so `"00:05-00:55"` means from minute 5 through minute 55 of every hour.

Weekly schedules require a weekday name. Monthly schedules require a day from 1 through 28 so every calendar month contains the configured day. Other interval/day combinations are invalid.

## 18.2 Calendar rendering

Vaultkeep normalizes schedule values and renders local-time systemd calendar expressions:

| Interval | Required fields | `OnCalendar` base |
|---|---|---|
| `hourly` | `at` or `window`; hour component `00` | `*-*-* *:MM:00` |
| `daily` | `at` or `window` | `*-*-* HH:MM:00` |
| `weekly` | weekday plus `at` or `window` | `<Weekday> *-*-* HH:MM:00` |
| `monthly` | day 1–28 plus `at` or `window` | `*-*-DD HH:MM:00` |

For `at`, the rendered time comes from `at`. For `window`, the rendered time comes from the window start and `RandomizedDelaySec` equals the difference between the end and start. Calendar expressions contain no timezone suffix and therefore use the host's configured local timezone.

## 18.3 Deterministic window staggering

For `window`, systemd chooses a stable execution offset based on:

```text
machine ID + system-manager user ID + timer unit name
```

For unparameterized jobs, the timer unit name contains the normalized job ID. For parameterized jobs, the timer unit name contains the job ID, a sanitized parameter summary, and a stable hash derived from the canonical configuration path, job ID, and sorted runtime parameters. Vaultkeep maps the window start to `OnCalendar=`, its duration to `RandomizedDelaySec=`, and enables `FixedRandomDelay=yes`.

Properties:

- the same job on the same machine runs at the same stable offset;
- different jobs on one machine are distributed;
- jobs on different machines are distributed;
- execution times do not change randomly on every run;
- shared storage peak loads are reduced.

Example:

```text
homeserv / system-config → 01:47
homeserv / app           → 03:12
nas / system-config      → 04:26
```

## 18.4 Default schedules

Defaults used when a new example is generated:

```text
hourly:
  00:05-00:55 within every hour

daily:
  01:00-05:00

weekly:
  Sunday, 01:00-06:00

monthly:
  day 1, 01:00-06:00
```

## 18.5 Timer behavior

Generated timer drop-ins use:

- `OnCalendar=` for calendar scheduling;
- `Persistent=` from the job configuration;
- `AccuracySec=1us`;
- `RandomizedDelaySec=` equal to the configured window duration, or zero for `at`;
- `FixedRandomDelay=yes` for `window`, or `no` for `at`.

With `Persistent=true`, systemd triggers one catch-up run after downtime when at least one scheduled activation was missed.

The generated timer is inspectable through standard systemd tools. `systemd-analyze calendar` validates every generated `OnCalendar=` expression. `systemd-analyze verify` validates the service template and a synthetic timer instance consisting of the shared timer template plus a generated validation drop-in; the timer template intentionally contains no standalone schedule.

## 18.6 Timer lifecycle helper

`schedule install` performs these operations:

1. validate the configuration;
2. calculate the timer schedule;
3. stage the per-instance timer and service files and validate the calendar and units with `systemd-analyze`;
4. atomically replace the managed files; for parameterized jobs, the service override contains the exact `vaultkeep --config ... --param ... run` command and matching `ConditionPathExists`;
5. reload systemd;
6. enable and start the timer;
7. record the instance in the ownership registry.

`schedule install` and `schedule update` require `schedule.enabled: true` and run the shared backup readiness validation before staging units. This checks source availability, the application data directory when configured, and destination directory, marker, filesystem type, and writability. They refuse to enable an invalid or incomplete job.

`schedule update` validates the staged units, rewrites the generated files, reloads systemd, preserves the timer's enabled or disabled state, and restarts an enabled timer. Use `schedule next` to display the next run.

`schedule install` and `schedule update` stage generated files, validate them, and apply the change through the same transaction as bulk synchronization. A failure, including Ctrl-C, restores preceding generated files, file modes, the ownership registry, and timer enabled and active states. Restoration continues after individual errors and reports an incomplete rollback. Root-mode validation uses the installed shared templates with the staged instance drop-ins; user-mode validation uses staged complete units. Validation does not start services or install the staged files.

`vaultkeep status` reports concise timer installation, health, enablement, next execution, and diagnostics in its Schedule section.

`schedule next` reports systemd's effective next trigger and fails with a timer-management error when the instance is not installed.

`schedule disable` stops and disables the instance, clears its persistent timestamp so intentional downtime does not produce a catch-up activation, and retains its Vaultkeep-owned drop-in.

Schedule and Trigger share the stop decision for active or unverifiable execution,
pending work, and an unknown latest outcome. Schedule takes the selected job's
existing backup lock and checks the corresponding systemd service. It rechecks
after stopping the timer and cancels only a verified waiting start when forced.
The outcome comes from shared job execution history, with no Schedule-specific
recovery records. Bulk sync preflights its disable and removal targets before
applying the plan and holds their backup locks through apply and rollback.

`schedule remove` performs these operations:

1. stop and disable the timer;
2. clear the timer's persistent timestamp with `systemctl clean --what=state`;
3. remove only Vaultkeep-owned generated files;
4. reload systemd;
5. leave the job configuration unchanged.

`schedules sync` performs these operations:

- scan configured jobs;
- validate all jobs;
- create or update enabled timers;
- stop, disable, and clear persistent timestamps for disabled jobs while retaining their generated drop-ins;
- stop, disable, clear persistent timestamps, and remove generated timers for deleted jobs;
- never modify unrelated units;
- support `--dry-run`.

Synchronization uses a plan-then-apply transaction. An invalid job, ownership-registry error, or stop preflight refusal aborts before file or systemd state changes. During apply, drop-ins and the ownership registry use atomic replacement. A failed apply, including interruption with Ctrl-C, restores the previous generated files and registry, reloads systemd, restores timer enabled and active states, and exits with timer-management failure. Restoration continues after individual rollback errors and reports any incomplete rollback. Cleared persistent timestamps and cancelled start jobs cannot be restored. Deleted registered instances undergo disable and timestamp cleanup even when their generated timer file is absent. Cleanup failures abort apply and trigger rollback.

`schedules list` displays each selected job instance's enabled setting, managed-file installed state, systemd active state, next trigger, and configuration drift. Drift compares generated files and timer enablement with the job configuration and detects active timers for disabled jobs. Disabled jobs retain their preceding timer files, so their calendar is not compared. Operator-owned overrides are outside this comparison. Missing next triggers display as `n/a`; unavailable or incomplete systemd inspection fails the command. Listing never changes files or systemd state. Bulk commands report uninstalled parameterized templates as skipped, as described in the [CLI reference](../cli.md#manage-all-job-timers).

`schedules validate` validates job configurations and generated calendars, checks registry ownership, and never mutates files or systemd state. `schedules sync --dry-run` displays the create, update, disable, and remove plan without applying it.

Vaultkeep maintains an ownership registry:

```text
/var/lib/vaultkeep/systemd-instances.json
```

The registry is root-owned, mode `0600`, schema-versioned, and updated atomically. It records the exact generated path and unit name for every managed instance.

Timer commands require a configuration file directly below the managed jobs directory. Its filename stem must equal `job.id`. Unparameterized jobs map directly from `vaultkeep@<job>.timer` to `/etc/vaultkeep/jobs/<job>.yaml`. Parameterized jobs use a derived instance name and a generated service override that points back to the same configuration file plus the exact runtime parameters.

In root mode, a registered instance without a service override follows the shared service template's `<instance>.yaml` mapping. Instance-name patterns do not determine whether parameters were saved: plain job IDs may also resemble derived instance names. Sync removes such an instance when its mapped YAML is absent.

---

## 19. Systemd units

## 19.1 Service template

Service template:

```ini
[Unit]
Description=Vaultkeep backup job %i
Wants=network-online.target
After=network-online.target
ConditionPathExists=/etc/vaultkeep/jobs/%i.yaml

[Service]
Type=oneshot
ExecStart=/usr/local/bin/vaultkeep --config /etc/vaultkeep/jobs/%i.yaml run
User=root
Group=root
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
LimitCORE=0
KillMode=control-group
TimeoutStopSec=5min
```

The service runs as root because jobs can require access to system files. Hardening that blocks arbitrary configured source or mounted destination paths is not enabled.

Because backup jobs can require access to arbitrary system files and mounted shares, the hardening policy cannot assume fixed source or destination paths.

## 19.2 Timer template

The timer template contains common `[Unit]` and `[Install]` defaults but no `OnCalendar` value. Job-specific `[Timer]` values are supplied through Vaultkeep-owned instance drop-ins below:

```text
/etc/systemd/system/vaultkeep@<job>.timer.d/schedule.conf
```

Timer template:

```ini
[Unit]
Description=Vaultkeep backup timer %i

[Timer]
Unit=vaultkeep@%i.service
AccuracySec=1us
Persistent=true

[Install]
WantedBy=timers.target
```

Generated window drop-in:

```ini
[Timer]
OnCalendar=
OnCalendar=<rendered-window-start>
RandomizedDelaySec=<window-duration>
FixedRandomDelay=yes
AccuracySec=1us
Persistent=<true-or-false>
```

Generated exact-time drop-ins use `RandomizedDelaySec=0` and `FixedRandomDelay=no`.

Each job has an independent timer instance.

---

## 20. Locking

A local job lock retains execution/progress ownership using canonical configuration
path, job ID, and runtime parameters. Per-file state also includes its file key.
This local lock remains separate from destination mutual exclusion.

User-mode local paths come from the selected HOME/XDG environment, as specified in
[user-mode locations](../user-mode.md#user-mode-locations). Local job locks use
`$XDG_RUNTIME_DIR/vaultkeep/locks`, falling back to
`${XDG_CACHE_HOME:-~/.cache}/vaultkeep/locks` when no runtime directory is set.
Manual, scheduled, and triggered executions need the same effective runtime/cache
namespace to share that local job lock. `PATH` affects neither the lock directory nor
the job identity. Trigger's separate recovery root does not relocate Backup state,
workspaces, or locks.

`run`, mutating `verify`, and actual `prune` acquire an exclusive lock on the
persistent regular `<history>/.vaultkeep.lock` file before inspecting mutable
history. The same protocol covers local and network filesystems, aliases, root/user
execution, and cooperating clients reaching the same server lock domain. The file
is opened read/write, never truncated or removed, and checked for a single regular
inode and stable identity. Its contents are not ownership evidence.

A per-file job acquires one child's lock at a time through discovery, archive
creation or verification, marker updates, and cleanup. A direct job targeting that
child acquires the same lock. Children remain independent: no parent or share-wide
lock reserves the batch, and failures in one child do not prevent processing its
siblings. The parent writable probe takes only a temporary parent lock. Held-lock
reuse is restricted to the exact canonical history directory; a parent lock cannot
authorize a child's probe or NFS rename fallback.

Reject CIFS `nobrl` and NFS `nolock`/`local_lock=all`/`local_lock=flock`; there is no
machine-local fallback. Mount identity and options come from `/proc/self/mountinfo`,
selected by the actual directory descriptor's mount ID from `/proc/self/fdinfo`,
including stacked mounts. Subtree mounts, bind-subtree aliases, and mounted Btrfs
subvolumes are supported. Mounts nested inside a destination, unsupported
filesystems, inaccessible anchors, and lock failures stop mutation. Mount topology
must remain stable during execution. A coordinated upgrade of all writing clients
is required when replacing ancestor-directory or share-root locking.

`list`, `status`, and `prune --dry-run` create no locks and authorize no future
deletion. Mutation always refreshes locked discovery and candidate validation.

---

## 21. Modular architecture

The implementation groups execution and initiation responsibilities as follows:

```text
vaultkeep/
├── cli/           # parsing, commands, unified status collection and presentation
├── backup/
│   ├── workflow.py    # archive, hooks, finalization, retention, archive state
│   ├── execution.py   # parent lock and execution lifecycle
│   ├── paths.py       # root/user local paths
│   ├── progress.py    # atomic phase snapshots
│   ├── records.py     # bounded execution evidence
│   ├── results.py     # common outcomes and error classification
│   └── status.py      # read-only backup interpretation
├── application.py # shared application identity, detection and offline checks
├── monero.py      # Monero Wallet GUI and RPC wallet selection
├── trigger/       # shutdown confirmation, dispatch and recovery
├── schedule/      # systemd timers and scheduler health
├── config/
├── validation/
├── sources/
├── archive/
├── destination/
├── retention/
├── state/         # common identity, archive state and atomic persistence
├── hooks.py
├── locking.py
└── diagnostics.py
```

The dependency is Manual / Schedule / Trigger → Backup. The status collector reads
these three components independently. Shared archive, configuration, destination,
and persistence modules remain common; no launcher hierarchy or execution service
is needed.

## 21.1 Layering

```text
CLI
↓
Application workflows
↓
Domain modules
↓
Filesystem and subprocess adapters
```

Rules:

- CLI contains no backup business logic.
- Application workflows coordinate modules.
- Retention does not scan or delete files.
- Destination discovery does not decide retention.
- Modules communicate through typed data structures.

## 21.2 Core typed models

Core domain models:

```text
JobConfig
SourceConfig
SourceEntry
SourceSnapshot
ArchiveResult
BackupRecord
RetentionPolicy
RetentionPlan
ScheduleConfig
TimerPlan
HookConfig
HookResult
ValidationIssue
```

## 21.3 Shared application identity

`ApplicationConfig` holds raw YAML fields: application name, optional system-scope
user override, data directory, and matcher. Resolution does not mutate this object,
insert runtime values into `JobConfig`, or store private provenance in configuration.
`ResolvedApplication` is a separate frozen value holding application name, canonical
username, numeric owner UID, canonical directory, and a detached matcher snapshot with account-relative
paths resolved. Nested entrypoints, argv tokens, and environment predicates are deep
copied; consumers treat them as read-only. Canonical serialization returns fresh
containers, so raw or serialized mutations cannot change a captured identity,
execution policy, or fingerprint.

`vaultkeep.application` owns scope checks, account/path resolution, the pure execution
policy snapshot, and the shared UID-restricted process provider, matcher, and detector.
It does not import validation, Backup workflows, or Trigger adapters. Shared job
preparation in `vaultkeep.validation` orchestrates these lower-level capabilities:

```text
Backup / Schedule / Trigger / Installer
                  ↓
       validation.prepare_job
                  ↓
       application identity and scope
```

### Execution scope

| Scope | Execution requirement | Application owner |
| --- | --- | --- |
| User | Effective process UID | Execution account; explicit `application.user` is rejected |
| System | Effective UID 0 | Root by default, or an explicitly selected existing account |
| Trigger | Non-root user execution only | Execution account |

Scope is checked before privileged runtime paths, state writes, operation locks, or
service mutation, including jobs without an application. User-mode overrides are
rejected before any application account lookup. The default account comes from the
validated effective UID, with home expansion from the OS account record;
`HOME`, `USER`, `LOGNAME`, `SUDO_USER`, and YAML location do not select the owner.
Expected identity errors identify the absolute YAML path and relevant property.

### Preparation and inspection boundaries

`prepare_job` returns `tuple[JobConfig, ResolvedApplication | None]`: absent optional
application produces `None`; a configured valid application produces one resolved
identity; missing required or invalid identity raises a validation error rather than
fabricating an identity or returning `None`. The returned configuration retains raw
application fields and the existing runtime-parameter expansion conventions.

Normal preparation resolves an application once per operation/context. Backup,
Trigger, Schedule install/update/bulk preflight, full validation, and installer
maintenance use the shared contract. Downstream policy, fingerprints, directory
checks, and combined/per-file workflows reuse that value. Disabled jobs and templates
with deferred parameters still receive independent identity/context checks.
Preparation validates accounts and context without requiring source or destination
availability, installed application executables, process observations, or directory
readiness; full runtime checks apply those additional requirements afterward.
Schema-only validation performs no account lookup or runtime readiness checks.

`prepare_config` applies configuration, parameter, and semantic checks without
requiring current application identity. Archive `list` and `verify` use this path:
original sources, application executables/processes, and application accounts are not
prerequisites for inspection. Listing retains its all-zero retention allowance and
source-independent per-file history discovery. Inspection still validates execution
scope, destinations, credentials, archive members, and shared locks where required;
it never fabricates current identity or grants deletion/replacement authority.
Pruning retains its separate coverage and replacement authorization without adding
source-availability or application-process prerequisites.

### Runtime safety and identity limits

The shared process provider restricts inspection to the selected UID before reading
metadata and retains PID-reuse/liveness checks and fail-closed uncertainty handling.
Offline checks independently revalidate canonical username against UID, authorized
inspection scope, and strict canonical directory ownership. Account deletion/remapping,
symlink changes, and ambiguous or unavailable observations cannot silently replace
captured identity. These checks are safety revalidation, not repeated preparation.

Trigger adapts instances to the shared detector while retaining its own lifecycle,
request, attempt, receipt, monitor, and persisted-state models. Parent preflight and
worker/child boundaries independently validate frozen UID, matcher, directory, and
execution policy against the child's single effective configuration.

Configuration fingerprints and execution policy retain canonical application fields
and separate UID inputs. Replacement-history identity remains username-based and
excludes UID. Account recreation under the same name or account rename can therefore
affect history identity differently from runtime ownership. This limitation does not
establish UID continuity for historical archives or authorize changing replacement
compatibility rules.

---

## 22. Main workflow

The v1 `run` workflow remains concise:

```text
parse CLI
→ load one effective configuration and resolve the application owner/identity
→ acquire local execution ownership and shared physical destination exclusion
→ run before_check
→ preliminary offline check when configured
→ discover and hash sources; discover the active compatible history
→ validate eligible recovery points and replacement requirements
→ if unchanged: run on_unchanged, persist state, return without cleanup
→ allocate backup ID and intended paths; run before_archive
→ repeat offline check; refresh source snapshot/digest and hash-based paths
→ build archive, rehash sources, verify structure/stream/checksums, remove private TAR
→ final offline check after every source read
→ attempt after_archive exactly once; only backup artifact reads follow
→ validate staging layout; verify original checksum after a configured after_archive hook
→ commit immutable manifest and archive atomically
→ rediscover committed archive metadata
→ persist required successful backup state
→ run configured on_success; attempt checksum verification even if the hook fails
→ fail before cleanup on hook or integrity failure; report both when both fail
→ persist successful hook outcome
→ record compatible suspect replacement relationships
→ rediscover, plan and validate complete per-history cleanup
→ guarded suspect cleanup and ordinary retention with replacement dependencies
→ report final result and cleanup diagnostics; release locks
```

Pre-commit failure path:

```text
capture original error
→ run after_archive when armed and not already completed
→ remove partial artifacts
→ preserve previous state
→ run on_failure when hook lifecycle rules permit
→ atomically record the final run result
→ return mapped exit code
```

Post-commit failure path:

```text
preserve the committed backup
→ record or reconstruct committed-backup state
→ run on_failure when hook lifecycle rules permit
→ atomically record the final run result
→ report the failed post-commit stage
→ return the mapped non-zero exit code
```

The execution result depends on the failed phase:

| Failure | Result | Cleanup authorization |
| --- | --- | --- |
| Source/archive work or final offline check before commit | Failed; remove owned partial artifacts | None |
| Committed-archive integrity | Failed; mark suspect when justified | None |
| Required successful state persistence or `on_success` | Failed; preserve committed archive without inferring corruption | None |
| Replacement-marker update, retention planning, or pruning after reliable creation and successful hooks | Created with cleanup warning | Stop unsafe further cleanup; retain exact partial results |

Corruption of the newly committed archive is a failed execution even if discovered
during cleanup, including when its marker cannot be saved. Ordinary cleanup errors
keep `run: created` and exit zero. Structured results and cleanup diagnostics are
available through execution records and `status --json`; `run` has no JSON interface.
Destination-derived **Cleanup pending** and recorded **Previous cleanup error** are
separate: retained work does not prove a prior failure when that record is missing.
Final reporting persistence cannot retroactively undo safe completed deletion.

Retention deletion is idempotent but not transactional. If one deletion succeeds and a later deletion fails, Vaultkeep reports the exact partial result and never describes the already committed backup as failed or absent.

---

## 23. Exit codes

V1 exit code map:

```text
0   Success, including unchanged
2   Invalid command-line arguments
3   Invalid configuration
5   Destination, mount, finalization, or retention error
7   Source, archive, verification, or generic execution failure
10  Job lock already held
11  Hook execution failure
14  Timer management failure
15  Local state or status-inspection error
130 Interrupted by SIGINT
143 Interrupted by SIGTERM
```

The classifier in `vaultkeep.backup.results` maps `ConfigurationError` and
`ApplicationIdentityError` to 3, `DestinationError` (including `RetentionError` and
`PruneError`) to 5, `LockError` to 10, `HookError` to 11, `TimerError` to 14, and
`StateError` to 15. Other execution errors, including source hashing and archive
verification errors, map to 7. Argument parsing supplies code 2.

Caught SIGTERM/SIGINT record INTERRUPTED through the common execution lifecycle.
Unhandled exceptions can exit 1. Callers must treat any other nonzero result as a
failure and retain diagnostics. A direct subprocess return code is negative for
signal termination; preserve the signal separately from normal exit codes rather
than assuming shell-style 128 + signal encoding.

Exit-code stability becomes part of the public CLI contract after `1.0.0`.

---

## 24. Default configuration file

The default example configuration contains every v1 parameter.

Configurable parameters that are not required are commented out with brief explanations.

The example is safe by default:

- it must not point to sensitive real sources;
- it contains no future-enhancement fields;
- its installed copy has the inactive `.yaml.example` extension;
- it passes schema-only validation.

Repository file:

```text
examples/vaultkeep-schedule.yaml
```

Installed path:

```text
/etc/vaultkeep/jobs/vaultkeep-schedule.yaml.example
```

Example:

```yaml
# Vaultkeep job configuration.
# Copy this file to /etc/vaultkeep/jobs/<job-id>.yaml and edit it.
# The file name without .yaml must match job.id.

config_version: 2

job:
  # Unique job identifier. Use letters, numbers, underscores, and hyphens.
  id: example

sources:
  # Each source is a file or directory. Paths must be absolute.
  - path: /path/to/source

    # Archive member path mode. Values: prefix, preserve.
    archive_path_mode: prefix

    # Required with archive_path_mode: prefix.
    # Empty string stores source contents directly at the archive root.
    archive_prefix: source

    # Exclusions apply only to this source.
    # exclude:
    #   - cache/
    #   - "*.tmp"
    #   - "**/node_modules/**"

# Exclusions applied to all sources.
# exclude:
#   - "*.swp"
#   - "**/.cache/**"

source_options:
  # Archive symlinks themselves instead of following their targets.
  follow_symlinks: false

  # Do not descend into another mounted filesystem below a source.
  cross_filesystems: false

  # Fail when a configured source is missing.
  ignore_missing: false

destination:
  # Root directory for this job, on a supported local filesystem or CIFS/NFS share.
  root: /mnt/backups/example

  # Vaultkeep derives the directory, archive, checksum, and manifest names
  # from this shared base. Only directory names receive numeric suffixes on collision.
  name_template: "backup-{job}-{timestamp_utc:%Y%m%dT%H%M%SZ}"

  # Optional regular marker file that must exist below destination.root.
  # Vaultkeep never creates it automatically.
  # marker_file: ".vaultkeep-target"

  # Optional exact kernel filesystem type backing destination.root.
  # Checked with findmnt in the running process's mount namespace before
  # destination writes or backup management; the type check rejects unintended fallback filesystems.
  # Independent of marker_file: configure either, both, or neither safety check.
  # expected_fstype: ext4

archive:
  # Supported values: tar.zst, tar.7z.
  format: tar.zst

  # Compression level for the selected format.
  # compression_level: 6

encryption:
  # Use none with tar.zst and password with tar.7z.
  mode: none

  # Required with tar.7z. The file must be root:root mode 0600.
  # password_file: /etc/vaultkeep/secrets/example.passphrase

retention:
  # Keep the newest backup from each of the newest N eligible hourly buckets.
  hourly: 24

  # Keep the newest backup from each of the newest N eligible daily buckets.
  daily: 7

  # Keep the newest backup from each of the newest N eligible ISO-week buckets.
  weekly: 8

  # Keep the newest backup from each of the newest N eligible monthly buckets.
  monthly: 12

  # Keep the newest backup from each of the newest N yearly buckets.
  yearly: 3

schedule:
  # The installed example never activates a timer.
  enabled: false

  # Supported values: hourly, daily, weekly, monthly.
  interval: daily

  # Exactly one of window or at is required.
  window: "01:00-05:00"
  # at: "03:30"

  # Required for weekly schedules.
  # day: sunday

  # Required for monthly schedules; valid range: 1-28.
  # day: 1

  # Run one catch-up activation after downtime.
  persistent: true

hooks:
  # Each phase is null or one shell command string executed with /bin/sh -c.
  before_check: null
  before_archive: null
  after_archive: null
  on_success: null
  on_failure: null
  on_unchanged: null

  # Example hook:
  # before_check:
  #   command: '/usr/local/sbin/prepare-app-backup --job "{job}"'
  #   timeout_seconds: 300

logging:
  # Supported values: error, warning, info, debug
  level: info

  # Include subprocess output in normal logs.
  # include_command_output: false
```

Future schema versions add fields only when their features are implemented. The v1 principle is:

> Every supported option appears in the default example. Optional options are commented out and briefly documented.

---

## 25. Debian installer

`install.sh` is the single root-run deployment transaction. Its stdlib-only
`scripts/install_support.py` helper validates ownership metadata, installed package
inventories, live managers, effective units, runtime locks, and recognizable foreground
processes. The shell owns release staging, activation and rollback. The stdlib-only
`scripts/install_maintenance.py` orchestrates launcher inventory, pause, job refresh
and resume with a private transaction journal. Job rendering and file changes run
as the owning account through `vaultkeep.maintenance`; restoration uses stdlib
code independently of the candidate interpreter or package.

The tested release platform is Debian 13 `trixie` on amd64/arm64. An existing Python
below 3.13 fails before apt or deployment mutation. A clean supported host may install
Debian Python through apt, then verifies it before creating a venv. No alternate
interpreter is provisioned. Apt package changes are outside rollback.

## 25.1 Installation paths

By default, installations use `/opt/vaultkeep/releases/<version>` and contain `src`, one
fresh `venv`, and `deployment.json`. `/opt/vaultkeep/current` is the activation pointer;
`/usr/local/bin/vaultkeep` points through `current/venv/bin`. Scheduling and Trigger
share one package version and entry point.

Installer path overrides are recorded in the existing release `deployment.json`,
which is readable by users (`0644`). Installed commands resolve the layout relative
to their virtual environment, independently of session and systemd environments;
explicit environment overrides take precedence. Root job discovery, timer registry,
state/temp paths, and the deployment lock use that layout. Older releases without
layout metadata retain the defaults. Shared unit sources are templates rendered
with the selected binary and configuration paths, with literal systemd escaping.
Maintenance accepts the configured executable and the legacy default executable
so updates can refresh units generated before custom layouts were supported.

Core system templates stay under `/etc/systemd/system`. The shared Trigger worker
template uses `/etc/systemd/user`; monitor services are generated explicitly per job
in the owning user's unit directory. The job YAML contains the optional trigger
settings, mutually exclusive with scheduling. See [Trigger design](trigger.md).

## 25.2 Installer responsibilities

The installer validates the host, source, schema-specific manifest, version/source
policy and artifact ownership. It serializes installer transactions, records active
launchers and exact enablement, and stops active Vaultkeep timers and monitors. It
never stops backup services/workers or changes schedule enablement. Active or
inconclusive backup activity causes refusal and resumption of original launchers.

The hash-locked dependencies install with `--require-hashes --only-binary=:all:`.
The root project installs with `--no-deps --no-build-isolation`. Staged checks
cover the application version, distribution inventory, imports, pip check, script
paths, all job examples and the built-in Trigger CLI. Synthetic systemd copies validate units without starting services.
After relocation, the root package is reinstalled to repair console scripts.

Synchronizing source excludes Git/editor metadata, venvs, caches, build output and
local environment/agent/credential directories. The input checkout is never changed.
Production dependency resolution is never opportunistic. Packaged examples remain
inactive. Existing managed jobs are refreshed and validated; adding jobs and
configuring credentials remain explicit operator actions.

## 25.3 Installer command modes

```sh
sudo ./install.sh install [--dry-run]
sudo ./install.sh update [--dry-run]
sudo /opt/vaultkeep/current/src/install.sh uninstall [--dry-run] [--purge]
```

All installations include Trigger support without enabling monitoring. `update` requires a
manifest and accepts a newer version or an identical version/source; changed source
at the same version requires `install`. `install` allows a same-version source
refresh but refuses a different installed version. Downgrades are refused.

Exact version/source matches verify the environment; damage triggers a
protected complete rebuild. Missing owned links/templates reconcile after ownership
and activity checks. A healthy match makes no release changes but still refreshes
existing jobs and resumes previously active launchers. Modified units,
unrelated links, masks and conflicting overrides require explicit operator resolution.
Inventory checks do not establish arbitrary installed-file integrity.

Dry runs inspect metadata/ownership and print dependencies, paths,
activity checks, retained release and preserved data without apt, writes, locks,
builds, manager reloads or service actions. They are not a live quiescence guarantee.

## 25.4 Installation ownership manifest

`install-manifest.json` records version/source, active/retained paths, fixed paths
and typed owned artifacts. Schema 3 describes the unified package without component
selection. Readers retain strict validation for schema 1 (legacy core) and schema 2
(legacy core or combined deployments), including their original release suffixes,
command links and templates. A migration replaces these artifacts transactionally;
old metadata never expands the deletion allowlist into user homes.

A combined-deployment upgrade retires the managed standalone Trigger command and
global monitor template, retaining the previous release and restoring old links,
templates, and metadata on rollback. This deployment-metadata compatibility does
not provide schema-1 backup/configuration migration.

Unknown fields/schemas, duplicate or missing artifacts, unsafe paths, inconsistent
metadata and invalid artifact targets are refused. Hashes and exact link targets
detect local ownership conflicts. The timer registry remains a separate managed file.

## 25.5 Update and rollback safety

The installer inventories system and running/lingering user managers, including
unloaded/disabled launcher files. Accounts without running managers are scanned
at their standard user unit location without starting sessions. Running managers'
exported XDG config/state/cache roots are preserved for account-level operations;
custom offline XDG roots need a running owning manager for discovery.

The complete resume list is journaled before the first stop. Only active timers
and monitors are stopped. After pausing, the installer takes an exclusive lock on
`/opt/vaultkeep/maintenance.lock` and checks services/workers, queued jobs, known
runtime/job locks and recognizable foreground processes. Normal backup, verification,
pruning and service-management CLI commands hold a nonblocking shared lock for their
lifetime. Read-only status/version/config validation remain available. The stable
lock inode is never replaced. Older releases, source checkouts without that file,
custom launchers and direct API calls may not participate; the first upgrade still
requires control of these launchers. Live activity checks repeat before activation.
Unreachable/inconclusive managers block apply.

All existing jobs are rendered with the candidate package, preserving config paths,
parameters and unit identities. Local unit overrides, unknown directives,
missing registries and identity changes cause refusal. Every account's file snapshots
are journaled before applying any changes. File changes and rollback run with that
account's privileges, never by writing user paths as root. No refresh action starts,
enables, or reloads services. All discovered jobs receive semantic validation; jobs
being resumed also receive runtime validation, including Trigger preflight for active
monitors. The system and running user managers reload before readiness validation.

The transaction snapshots `current`, selected command links, core/Trigger templates,
the manifest and core registry. Generated job files have separate account-level
snapshots; runtime evidence is never snapshotted or restored. An active directory
replaced at the same version is saved until commit. A version/component transition retains the preceding active
release. Exact-match reconciliation does not rotate retention. There is no release
garbage collector.

After relocation and command repair, install templates/links, switch `current`, write
schema-3 metadata, reload the system and applicable running user managers, and
perform read-only post-activation checks. Commit only after those checks succeed.
ERR exits and handled INT/TERM/HUP clean staging or restore snapshots and the replaced
release. Generated units are restored using stdlib code before candidate cleanup,
independently of candidate package health. Restoration attempts continue after
individual errors; failed recovery snapshots remain with path/account diagnostics.
After successful commit or completed rollback, release the maintenance lock and start
only originally active launchers. Incomplete rollback leaves schedules paused. A
post-commit resume failure retains the deployment and resume journal and attempts
remaining launchers. Retained journals block further installs pending recovery.
SIGKILL/power loss is not an atomic rollback guarantee. Apt changes cannot be rolled
back here.

## 25.6 Config preservation

Existing YAML/TOML, secrets, user state and archives are never rewritten by the
installer. Packaged `.example` files may be refreshed. Complete disabled YAML examples for scheduling and the three supported apps ship
with the release; copying one into a user's configuration is explicit.

Per-job Trigger preflight refuses unreviewed legacy shared JSON under the account's
fixed recovery root. Moving settings and reviewing legacy work is an explicit
operator procedure; installer upgrades neither relabel nor replay uncertain requests.
See [legacy Trigger recovery](../maintenance.md#legacy-trigger-recovery-evidence).

Enablement links, user overrides and persistent timer timestamps remain in place.
After validation, the installer resumes only previously active schedules; calendar
timers may legitimately catch up. The installer directly replays no completed backup attempt.

## 25.7 Uninstallation

Whole-deployment uninstall validates schema-1/schema-2/schema-3 ownership, requires paused and
disabled schedules and drained services/workers/jobs, repeats live checks, removes
selected managed command links/shared templates and reloads managers, then removes
the managed prefix, core temp and registry. It does not recursively edit user homes,
remove per-user units/drop-ins/enablement, or terminate active work.

Normal uninstall preserves core config/secrets/job state. Purge additionally removes
only managed `/etc/vaultkeep` and `/var/lib/vaultkeep`. Both preserve every user's
Trigger config, state, requests, receipts, launches, blocks and warnings, user-mode
core data, wallets, hook executables and archives. System dependencies remain installed.
Operators must review offline accounts' enablement before a later reinstall.

---

## 26. Repository structure

Repository layout (one package with optional Trigger behavior):

```text
vaultkeep/
├── pyproject.toml
├── requirements.in
├── requirements.lock
├── requirements-dev.in
├── requirements-dev.lock
├── .gitignore
├── README.md
├── LICENSE
├── CHANGELOG.md
├── install.sh
├── .github/
│   └── workflows/
│       └── ci.yml
├── src/
│   └── vaultkeep/              # includes trigger/
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── trigger/
│   └── fixtures/
├── examples/
│   ├── vaultkeep-schedule.yaml
│   ├── electrum-trigger.yaml
│   ├── bisq-trigger.yaml
│   ├── monero-trigger.yaml
│   └── wasabi-trigger.yaml
├── systemd/
│   ├── vaultkeep@.service
│   ├── vaultkeep@.timer
│   └── vaultkeep-trigger-exec@.service
├── scripts/
└── docs/
    └── design/
        ├── architecture_and_design.md
        └── trigger.md
```

`docs/design/architecture_and_design.md` remains the authoritative design and implementation specification.

---

## 27. Testing strategy

Use `pytest`.

Testing must mirror the modular design.

Every continuous-integration run executes Ruff format/lint, core strict mypy, one root pytest suite including Trigger and installed-worker tests, and unified distribution checks. See [development/testing](../development/testing.md). Release integration gates remain additional to these per-commit checks.

Core test areas:

```text
configuration parsing
duplicate YAML key rejection
unknown option rejection
strict type validation
cross-field validation
source exclusion matching
source traversal
symlink handling
cross-filesystem behavior
deterministic source hashing
template rendering
derived directory, archive, checksum, and manifest naming
destination discovery
manifest parsing
atomic finalization
archive creation
archive verification
encrypted inner-TAR cleanup
password-file validation
password-terminal prompt handling
encrypted-header verification
credential-continuity and password-rotation rejection
configuration fingerprinting
local-state reconstruction
missing-state recovery with no destination backups
missing-state recovery to unchanged from a valid destination manifest
missing-state recovery followed by backup on digest or configuration mismatch
corrupt and incompatible state replacement
encrypted-state reconstruction and credential-continuity failure
last-unchanged timestamp transitions
retention bucket grouping
retention union selection
retention deletion plans
failure cleanup
local locking
final-name collision handling
timer schedule rendering
systemd drop-in generation
timer registry synchronization
hook schema and executable validation
hook phase ordering
hook environment isolation
hook timeout and process-group termination
hook output bounds and failure precedence
installer staging and rollback
installation-manifest validation
uninstall and purge planning
CLI exit codes
version output
```

## 27.1 Retention tests

Retention requires extensive table-driven tests.

Required cases:

- multiple backups in one hour;
- missing hours;
- sparse backups spanning years;
- one archive satisfying multiple tiers;
- all tiers set to one;
- only one enabled tier;
- finer-tier candidates clipped by the next enabled coarser horizon;
- equality at the oldest retained coarser bucket boundary;
- disabled intermediate tiers skipped when resolving a coarser horizon;
- weekly buckets spanning month and year boundaries under cascading horizons;
- timezone boundary cases;
- ISO week-year boundary;
- leap years;
- month-end;
- daylight-saving changes;
- malformed backup entries;
- unrelated destination directories;
- no deletion when no tier count is exceeded.

## 27.2 Hashing tests

Test:

- deterministic traversal order;
- content changes;
- file rename;
- permission changes;
- symlink target changes;
- ignored modification times;
- excluded paths;
- empty directories;
- unusual filenames;
- files changing during hashing;
- hard links;
- rejected sockets, FIFOs, and device nodes;
- lossless non-UTF-8 path handling;
- digest-format version changes;
- backup-relevant configuration changes.

## 27.3 Integration tests

Use temporary local filesystems for most tests.

V1 integration suites cover:

- shared physical destination exclusion and unsupported-mount rejection;
- real `tar`;
- real `zstd`;
- Debian's real `7z`;
- real hook executables covering success, non-zero exit, timeout, signal, in-group descendant cleanup, and bounded output;
- systemd service and timer templates;
- timer installation, persistence, disablement, and removal;
- installer execution, update rollback, uninstall preservation, and purge on supported Debian releases.

Real-tool local-filesystem tests run in continuous integration. Systemd, shared-lock release validation, and full installer suites can require an explicit Debian VM or container environment, but passing them on every supported Debian release is a v1 release gate.

Encrypted-archive integration tests inspect `/proc/<pid>/cmdline` and the captured environment while `7z` runs to prove that the passphrase is absent. They prove that unauthenticated listing does not reveal the inner TAR name, test the installed Debian `7zip` binary's stdin behavior, exercise credential-continuity failures, and force interruption and command failure at every stage to verify cleanup of the private plaintext TAR.

---

## 28. Security considerations

- Validate the destination's configured filesystem type and marker before writes.
- Use safe YAML loading.
- Reject path traversal.
- Do not follow symlinks by default.
- Do not cross filesystems by default.
- Do not delete nonmatching destination content.
- Do not delete malformed backups automatically.
- Use temporary names that cannot match final templates.
- Preserve previous valid state on failure.
- Quote and pass subprocess arguments without shell interpretation by default.
- Avoid `shell=True`.
- Refuse finalization when the final path already exists.
- Treat local state as reconstructable cache rather than proof that a destination backup exists.
- Never log passwords or place them in command-line arguments, environment variables, manifests, checksums, or error messages.
- Pass 7z passwords only through a no-echo child-process pseudo-terminal.
- Disable core dumps before reading a password, pass only the intended pseudo-terminal descriptor to 7-Zip, and close it immediately after use.
- Treat in-process password-memory erasure as best effort; Python and external tools do not provide a verifiable guarantee that every temporary copy is overwritten.
- Restrict password files and the local plaintext-TAR workspace exactly as defined in section 10.
- Remove local plaintext TAR files before the destination commit point and report any cleanup failure.
- Validate generated systemd instance names and modify only files recorded in the ownership registry.
- Resolve and verify every destructive installer target before synchronization or old-version cleanup.
- Validate the installation manifest against a fixed allowlist before uninstall and preserve ownership-conflicting paths.
- Treat hook configuration as trusted executable code for the job's execution identity; securely manage the configuration and all code it invokes.
- Execute hook command strings with a validated `/bin/sh`, a fixed environment, no inherited standard input, and no password-related context.
- Terminate and reap the complete hook process group on timeout or Vaultkeep cancellation.

Hook commands execute as trusted code with the job's execution privileges.

---

## 29. Operational behavior

Every `run` reports whether local state was loaded, reconstructed, or initialized empty. Reconstruction is reported at normal verbosity and does not change the final `created`, `unchanged`, or `failed` result.

## 29.1 Successful backup

A successful run reports:

- job ID;
- result;
- source digest;
- final archive path;
- archive size;
- archive checksum;
- retained backup count;
- removed backup count;
- configured hook outcomes;
- duration.

## 29.2 Unchanged run

An unchanged run reports:

- job ID;
- result: `unchanged`;
- unchanged confirmation timestamp in UTC;
- source digest;
- previous backup path;
- no retention performed;
- `on_unchanged` outcome when configured;
- duration.

Exit status: `0`.

## 29.3 Failed run

A failed run reports:

- job ID;
- failing stage;
- concise error;
- partial cleanup result;
- whether failure occurred before or after the backup commit point;
- committed backup path when a post-commit stage failed;
- primary and secondary hook failures without replacing the original workflow error;
- exit code.

## 29.4 Prune command

`prune`:

- validates configuration;
- discovers backups;
- calculates the retention plan;
- validates the plan without deletion and prints `prune: planned` when `--dry-run` is set; individual keep/delete paths are not currently rendered;
- never requires source paths to exist;
- refuses to delete malformed or unrelated content.

## 29.5 List command

`list`:

- validates configuration without requiring source paths;
- discovers valid and matching-but-malformed backup entries;
- renders a newest-first inventory of stored UTC creation times, filesystem archive sizes, retention decisions, and inline suspect reasons, with the job, destination, and policy above the table;
- reports matching malformed entries as warnings and counts them separately;
- shows current retention selections from the existing prune planner independently per history, with `UNKNOWN` for incomplete histories;
- shares compact table formatting and narrow-terminal fallback with `verify`, placing complete relative backup directories beneath each row;
- supports all-zero retention counts for read-only listing without relaxing validation for other commands;
- reads manifests and filesystem metadata for either supported archive format, without reading archive or checksum sidecar contents;
- skips unrelated destination entries;
- never verifies full archive content, modifies state, or applies retention.

## 29.6 Verify command

`verify`:

- validates configuration without requiring source paths;
- discovers valid and matching-but-malformed backup entries;
- validates each manifest and its relationship to the directory and archive names;
- recalculates and compares the archive SHA-256 checksum;
- runs full Zstandard stream verification for `.tar.zst`;
- runs full password-based 7-Zip verification for `.tar.7z`;
- validates the outer `.tar.7z` member and streams its inner TAR for inspection;
- validates every TAR member list for duplicate, absolute, and traversal paths;
- reports every verified, failed, and structurally malformed backup;
- never modifies archives, manifests, checksums, local state, or retention;
- may atomically record a suspect marker for demonstrated corruption under the shared destination lock.

A v1 release also requires automated restore drills for `.tar.zst` and `.tar.7z`. Each drill extracts a generated archive into an empty temporary directory and compares content, paths, links, permissions, numeric ownership where permitted, and modification times with the source fixture.

---

## 30. Resolved v1 decisions

The v1 decisions are closed:

1. YAML is parsed as YAML 1.2 with `ruamel.yaml` safe, pure-Python loading and validated with strict Pydantic v2 models.
2. Exclusions use the documented GitWildMatch subset without negation.
3. TAR preserves modification times, while the source digest excludes modification time. ACLs, extended attributes, and SELinux attributes are excluded.
4. Every backup uses its own directory named from the rendered base name, with a numeric suffix starting at `-2` when that name is occupied; its archive, checksum, and JSON manifest share the unchanged base name.
5. V1 lifecycle hooks are `before_check`, `before_archive`, `after_archive`, `on_success`, `on_failure`, and `on_unchanged`; they use shell command strings executed by `/bin/sh -c`, a controlled environment, bounded output, timeouts, and fixed failure semantics.
6. A matching but malformed backup blocks destructive pruning and is never automatically deleted.
7. A source change during hashing or archiving fails immediately without an automatic retry.
8. Scheduling uses one systemd timer instance per job, native calendar timers, persistent catch-up, and deterministic fixed random delay for configured windows.
9. Debian is the only v1 target.
10. V1 archive formats are unencrypted `.tar.zst` and password-protected `.tar.7z` containing one inner TAR.
11. V1 installation and updates use the root-run Debian `install.sh`, complete versioned releases, an atomic `current` symlink switch, and one retained rollback release.
12. Retention evaluates enabled tiers from yearly through hourly, and each selected coarser tier limits how far back the next enabled finer tier can retain backups.
13. Local state is a disposable cache; missing or unusable state is reconstructed automatically from valid destination manifests and never blocks execution by itself.

Future enhancements are introduced through a new configuration version, implementation, tests, documentation, and an updated status in this specification. Merely documenting a planned behavior does not make it part of the active product.

---

## 31. Completed implementation history

### Milestone 1 — Project foundation

Status: **Complete**.

- [x] create repository;
- [x] approve the v1 architecture and scope;
- [x] define `pyproject.toml`;
- [x] set the Python baseline and runtime dependency ranges (3.13 in 0.2.0);
- [x] generate the hashed release dependency lock;
- [x] generate the development dependency lock;
- [x] add PEP 440 version;
- [x] implement `vaultkeep --version`;
- [x] establish package layout;
- [x] add the root `.gitignore`;
- [x] configure Ruff, strict mypy, pytest, and pytest-cov;
- [x] add Python continuous-integration jobs (3.13 in 0.2.0);
- [x] add strict config models.

### Milestone 2 — Validation and source discovery

Status: **Complete**.

- [x] YAML duplicate-key rejection;
- [x] strict unknown-field validation;
- [x] semantic checks;
- [x] source traversal;
- [x] exclusions;
- [x] deterministic source entries.

### Milestone 3 — Hashing and state

Status: **Complete**.

- [x] full-content digest;
- [x] metadata policy;
- [x] local job state;
- [x] automatic missing, corrupt, incompatible, and stale state reconstruction;
- [x] unchanged detection;
- [x] atomic state writes.

### Milestone 4 — V1 archive creation

Status: **Complete**.

- [x] `.tar.zst`;
- [x] password-protected `.tar.7z` with one inner TAR;
- [x] password-file validation and no-echo pseudo-terminal 7-Zip credential delivery;
- [x] credential-continuity enforcement and password-rotation rejection;
- [x] private local plaintext-TAR lifecycle and failure cleanup;
- [x] checksums;
- [x] real `tar`, `zstd`, and `7z` verification;
- [x] cleanup and atomic finalization.

### Milestone 5 — Destination discovery and retention

Status: **Complete**.

- [x] naming templates;
- [x] manifests;
- [x] valid backup discovery;
- [x] count-based calendar-bucket retention;
- [x] cascading coarser-tier retention horizons;
- [x] dry-run prune planning;
- [x] safe deletion.

### Milestone 6 — Complete v1 workflow and CLI

Status: **Complete**.

- [x] error mapping;
- [x] full run workflow;
- [x] `validate`, `run`, `list`, `verify`, and `prune`;
- [x] operational output and exit-code tests.

### Milestone 7 — Lifecycle hooks

Status: **Complete**.

- [x] strict hook configuration models;
- [x] executable ownership, mode, path, and runtime validation;
- [x] direct subprocess execution with a fixed environment;
- [x] phase ordering and guaranteed `after_archive` attempts;
- [x] timeout and process-group termination;
- [x] bounded output capture and logging controls;
- [x] failure precedence, exit-code mapping, and state reporting;
- [x] unit and real-process integration tests.

### Milestone 8 — Scheduling and systemd

Status: **Complete**.

- [x] shared service and timer templates;
- [x] native hourly, daily, weekly, and monthly calendar rendering;
- [x] exact-time and deterministic-window scheduling;
- [x] persistent catch-up behavior;
- [x] timer lifecycle commands and ownership registry;
- [x] all-job list, sync, dry-run, and validation commands;
- [x] manual and scheduled workflow parity;
- [x] per-job concurrency lock.

### Milestone 9 — Debian installer

Status: **Complete**.

- [x] Debian, root, systemd, and package preflight;
- [x] dependency installation and executable verification;
- [x] safe checkout synchronization;
- [x] explicit install and update modes with non-mutating dry-run plans;
- [x] complete versioned-release staging;
- [x] configuration, secret, state, and temporary directories;
- [x] inactive `.example` configuration templates;
- [x] systemd template installation and verification;
- [x] atomic current-release switch and rollback;
- [x] strict installation ownership manifest;
- [x] uninstall dry-run, preservation, and purge modes;
- [x] post-install version, schema, timer, and daemon-reload validation.

### Milestone 10 — V1 hardening and release

Status: **Complete for repository release gates; external Debian release execution remains required before publishing v1**.

- [x] real `tar`, `zstd`, and `7z` integration tests;
- [x] Shared-lock release-host gate;
- [x] systemd timer and installer release gates for every supported Debian release;
- [x] crash and failure-injection checklist;
- [x] restore drills;
- [x] permission and security review checklist;
- [x] packaging and release process;
- [x] README and operational documentation.

---

## 32. Active v1 design summary

V1 Vaultkeep is designed as:

- a Python application;
- configured through one strict YAML file per job;
- versioned with PEP 440 and Semantic Versioning semantics;
- version-sourced from `pyproject.toml`;
- invoked manually or through one managed systemd timer instance per job;
- capable of backing up multiple files and directories with exclusions;
- content-hash based;
- able to skip unchanged backups;
- able to reconstruct missing or unusable local state automatically from destination manifests;
- able to create independent unencrypted `.tar.zst` archives;
- able to create password-protected `.tar.7z` archives containing one inner TAR;
- readable without Vaultkeep;
- guarded by per-history regular-file locks on local and CIFS/NFS destinations;
- configured with one directory per backup;
- strict about unknown and malformed configuration;
- count-based and calendar-bucketed for hourly/daily/weekly/monthly/yearly retention with coarser-tier horizons limiting finer-tier selections;
- equipped with controlled lifecycle hooks for preparation, source quiescing, cleanup, and result notification;
- equipped with helper commands for timer installation, updates, next-run reporting, disabling, removal, validation, and synchronization, with timer health in unified job status;
- installed, updated, and uninstalled by an idempotent root-run Debian installer with an atomic current-release switch, retained rollback release, ownership manifest, non-mutating update and removal plans, and explicit purge mode;
- modular and extensively testable;
- conservative about deletion and partial failures.

Extended metadata, encrypted-namespace password rotation, non-Debian support, a separate distributed lock service, and automatic retries remain outside the current implementation. Shared per-history locking on supported local and CIFS/NFS filesystems is implemented; live server and cross-machine release checks remain required.
