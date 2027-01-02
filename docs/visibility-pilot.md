# Visibility pilot (#9, #11)

A pilot that adds two bound Codex threads to the existing **Agent Output** timeline (#9) and gives an advisor a finite, read-only JSON projection of the project's stores (#11). Both are opt-in. The Agent Output threads are available only in an existing canonical project whose private [binding](#binding-ducklabpilot-bindingv1) the coordinator has provisioned with the owner's explicit authorization for that project and its bound conversations. A project without one has no pilot data access. The projection stays authorized for project `ducklab` only. With the pilot off, Agent Output behaves as before.

Nothing here starts a turn, sends a message, raises a notification, or dispatches work. A handoff or ACK is something a person reads in the timeline. It is never an instruction. Codex threads stay canonical; the pilot keeps only small, completed, sanitized excerpts. [Communication](../engineering.md#communication) sets who sends what and what a handoff, receipt or ACK means.

## Established boundary

Ducklab Reports `0f4271360f05`, `f21804cecac0`, `5238e85e5e15` and `35a341c35115` establish the following. Anything beyond them needs its own owner-approved proof. The Scotty of those Reports isn't the [guest-local session](operations.md#guest-administration), which has no established G-Dawg route: until one is proven, the owner carries its messages. [Publication requests](public-pr-publication.md#publication-requests) are private files that Scotty stages and performs on the owner's direct decision, not a message route. G-Dawg has no part in them. Where this page has the coordinator act on the owner workstation, the owner does it.

| Path | Established |
| --- | --- |
| Scotty → G-Dawg | Authorized. In an authorized Scotty turn, a native send to the existing G-Dawg Work chat starts one conversational turn there. Scotty reads the reply back from that chat. |
| G-Dawg → Scotty | Not established. In the attempts those Reports record, two direct reverse sends from the G-Dawg Work chat failed, and that Work environment did not reach the VM over the route tried. This is the result of those attempts, not a permanent limit. G-Dawg replies in its own chat, and Scotty reads the reply back. |
| G-Dawg reads Ducklab | Through the approved read-only [projection](#projection-11), staged as a private workstation file. G-Dawg opened it, matched its digests and saw `captured_at` advance after a refresh. Refresh is operator-initiated: someone reruns and restages the projection. Compare each freshness field only with earlier values from the same source, because workstation and VM clocks can differ by seconds. |
| Handoffs and ACKs | Passive and directed. Agent Output showed an addressed request and its correlated ACK in each direction, kept one of each per exchange, and replayed them without adding entries. This covers display and correlation. It does not cover live dispatch or provider-level exactly-once delivery. |
| Activation | None. The pilot starts no agent and sends no notification or dispatch, and no automated activation is approved. |
| Owner authorship | Chat input cannot prove it. A message the owner typed and the same text sent programmatically produced records with identical exposed fields and no human-origin field. |
| Codex App Server | An isolated, ephemeral Codex receiver woke on one explicit `turn/start` and returned a no-op ACK. That receiver was not the live Scotty session. The result qualifies neither that session nor any route to it from G-Dawg. |
| External or plugin routes | Workspace Agent channels and custom MCP apps remain research only. This installation does not need them, and none was created. |

## Files

Each project's pilot state lives in one private directory under that project's runtime state (shown here for `ducklab`; another project uses its own name). That directory and every file in it must be owned by the `ducklab` user, writable by no one else, and must not be a symbolic link. Nothing is collected automatically: a project's directory exists only when the coordinator provisions its binding.

```text
~/.local/state/ducklab/projects/NAME/pilot/
  binding.json    private binding (written by the coordinator; never committed)
  snapshot.json   the latest delivered snapshot (replaced atomically on each delivery)
  ledger.jsonl    accepted records, appended once each (written by ingest)
  ledger.lock     ingest lock (created 0600; refused if it is a link, shared or foreign-owned)
```

### Binding (`ducklab.pilot-binding.v1`)

The coordinator provisions a project's binding only with the owner's explicit authorization for that project and the two conversations it binds. The binding records that approved scope of the pilot. Changing it, including rebinding a conversation, needs the same authorization. A running pane reads the binding when it opens the pilot threads and keeps it. After an authorized rebinding, close or reopen each pane that shows them.

```json
{
  "schema": "ducklab.pilot-binding.v1",
  "project": "ducklab",
  "issue": "9-11",
  "threads": {
    "Scotty": "00000000-0000-4000-8000-00000000000a",
    "G-Dawg": "00000000-0000-4000-8000-00000000000b"
  },
  "withhold": ["optional private term"]
}
```

- `project` must name the project whose directory holds the file. A binding copied from another project opens nothing.
- `threads` maps exactly two labels to two distinct native thread IDs (UUIDs). Each label comes only from this file. Inbound text never chooses a label, a project or a recipient. If you change a label, already retained records show the new label.
- Bind each private conversation to one project only. If another project's binding also names one of these threads, both projects refuse to open their pilot until it is removed from one of them. The check reads only each sibling project's `pilot/binding.json`; one that cannot be read is skipped.
- `withhold` (optional, at most 64 terms of 3 to 128 characters) lists private names, hostnames or addresses. Text containing any of them, ignoring case, is rejected or withheld. Keep the real terms only in this private file.

### Snapshot (`ducklab.pilot-snapshot.v1`)

The coordinator reads completed, visible items from the two approved threads with the Desktop typed thread reader. It normalizes them by hand or with a local script into this envelope. Any other key is rejected:

```json
{
  "schema": "ducklab.pilot-snapshot.v1",
  "project": "ducklab",
  "captured_at": "2026-01-01T18:30:00Z",
  "items": [
    {"thread": "THREAD_ID", "turn": "TURN_ID", "item": "ITEM_ID",
     "type": "agentMessage", "status": "completed", "completed_at": "2026-01-01T18:01:00Z",
     "text": "Routine progress."},
    {"thread": "SCOTTY_THREAD_ID", "turn": "T2", "item": "I2", "type": "agentMessage", "status": "completed",
     "completed_at": "2026-01-01T18:02:00Z", "text": "Please assess the plan.",
     "handoff": {"kind": "request", "exchange": "DL9-11-COMMS-01", "to": "G-Dawg"}},
    {"thread": "GDAWG_THREAD_ID", "turn": "T3", "item": "I3", "type": "agentMessage", "status": "completed",
     "completed_at": "2026-01-01T18:05:00Z", "text": "ACK DL9-11-COMMS-01",
     "handoff": {"kind": "ack", "exchange": "DL9-11-COMMS-01", "to": "Scotty",
                 "ref": {"thread": "SCOTTY_THREAD_ID", "turn": "T2", "item": "I2"}}}
  ]
}
```

An item is accepted only if every one of these holds:

- `type` is `agentMessage` and `status` is `completed`. Reasoning, tool calls, user prompts and in-progress items are rejected.
- It has no keys beyond those shown and no nested objects other than `handoff`.
- `thread` is one of the two bound threads. `turn` and `item` are native IDs (`[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}`).
- `completed_at` (and the envelope's `captured_at`) is UTC (`Z` or `+00:00`).
- `text` is non-empty, at most 2,000 characters and fewer than 40 lines. It has no terminal or control codes and nothing that looks like a credential, an email address, a home directory, an IP or MAC address, or a `withhold` term.
- A `handoff` `request` is addressed `to` the other bound label. Its `exchange` matches `[A-Z0-9][A-Z0-9-]{2,47}`.
- A handoff `ack` is addressed `to` the other bound label. It references, by `ref`, a request that is already retained or is in the same snapshot, with the same `exchange`, sent by that other thread and addressed to this one. An ACK with no reference, a wrong reference or a wrong recipient is rejected.

The whole snapshot is rejected if it is for another project, if it is over 256 KiB or 200 items, or if it doesn't match the schema. Text that only looks like an approval or a command, such as `$(...)` or `APPROVED: run it`, is shown as plain text and never run.

### Delivery

From the owner workstation, over the existing owner SSH route, write the snapshot beside its target and rename it into place:

```sh
ssh ducklab 'umask 077 && cat > ~/.local/state/ducklab/projects/ducklab/pilot/.snapshot.incoming &&
  mv ~/.local/state/ducklab/projects/ducklab/pilot/.snapshot.incoming ~/.local/state/ducklab/projects/ducklab/pilot/snapshot.json' < snapshot.json
```

For another bound project, use its own directory, and its own name as the snapshot's `project`.

## Agent Output (#9)

```sh
ducklab-project --project NAME agent-output follow           # normal pane: uses the saved view, including the pilot opt-in
ducklab-project --project NAME agent-output follow --pilot   # one-off run with this project's bound threads
ducklab-project --project NAME agent-output pilot ingest     # merge snapshot.json into this project's ledger; prints counts
ducklab-project --project NAME agent-output pilot show       # finite readback of every retained pilot record
```

Each command reads and writes only `NAME`'s own pilot directory and fails with `no pilot binding` where none is provisioned.

While the pilot is shown, Agent Output ingests each new delivery it sees and shows new records in the existing chronological timeline, in Central time like every other entry. Labels read `9-11  Scotty [codex 0123abcd]`. Kinds are `Agent` for routine output, `Handoff` (`→ G-Dawg · EXCHANGE · advisory`) and `ACK` (`→ Scotty · EXCHANGE · re TURN/ITEM`). Rejections and conflicts appear once each as `Notice` lines. In a running pane, a later snapshot, ledger line or binding nested too deeply for the parser is refused with a short notice, and the pane keeps running. The ledger is unchanged, and the next valid replacement snapshot ingests normally with every retained record kept. A one-off `--pilot` run whose binding is invalid when it starts exits instead, with a brief diagnostic.

### Normal pane and saved view

The **normal pane** is plain `follow` on a terminal, as the launcher's Agent Output tab starts it. It reads the project's own saved view from `~/.local/state/ducklab/projects/NAME/preferences.json` (section `agent_output`) and saves each change there:

| Key | Effect |
| --- | --- |
| `a` | Choose agents (Claude, Codex, or a bound label such as Scotty or G-Dawg). |
| `r` | Choose roles (Writer, Reviewer, Coordinator, Advisor, Researcher, Investigator, Other). |
| `c` | Clear both filters. |
| `p` | Turn the saved pilot opt-in on or off. Offered only where the project's binding is provisioned or its saved opt-in is on. |
| `h` | Page all retained history that matches the current filter; `q` returns. |

A chooser lists numbered values. Type numbers separated by spaces or commas to toggle each one, `0` to select all (clear that filter), or Enter to keep the current choice. Chosen values combine as a union within agents or within roles, and the two filters intersect. An empty filter shows everything. Pilot notices are always shown. Each change redraws the view as if it had just started.

The pilot opt-in is saved. Once `p` has saved it on, every later normal pane, including one reopened after a restart, reads the pilot directory until `p` saves it off. The scope line ends `+ pilot threads` while the pilot is shown. If the binding cannot be opened, the pane shows `Pilot threads unavailable` and the opt-in stays saved. `p` still turns it off and saves that, and a pane reopened afterwards starts with the pilot off. If the preferences file cannot be read safely, the pane starts unfiltered with the pilot off and saves nothing that session.

### One-off runs

Any of `--pilot`, `--agent NAME` or `--role ROLE` (each repeatable), or a non-terminal standard input, makes a **one-off run**. It neither reads nor writes the saved view. It has no `p` control and shows the pilot threads only with `--pilot`. Its `--agent` and `--role` filters apply to that run and are not saved. Filters act after ingest, so the ledger, deduplication, projection and transcripts are unaffected.

### Deduplication

The ledger, not any viewer's memory, decides what is new. Each project has its own ledger, and each record names its project; a reader skips any record naming another project. Records written before records named their project count as Ducklab's, so a ledger copied into another project shows nothing there. Each record is keyed by thread, turn and item and stores a digest of its time, text and handoff. A handoff also has a logical identity: its exchange and kind (request or ACK).

| Case | Result |
| --- | --- |
| The same snapshot read again, or a replacement that repeats retained items | `replayed`; nothing new is shown |
| The same key twice in one snapshot with identical content | `duplicate`; retained once |
| The same key twice in one snapshot with different content, not yet retained | `rejected … ambiguous`; neither is retained |
| A retained key arrives again with different content | `conflict`; the retained record stands |
| Another request, or another ACK, for an exchange that already has one retained, under a different native ID (in the same snapshot or a later one) | `duplicate` if the same sender, text and reference; otherwise `conflict`. Either way it is not retained, and the first record and its native IDs stand. Each exchange retains at most one request and one ACK. An ACK must reference that retained request. |
| A viewer restarts or reopens, or `pilot show` runs again | Every retained record is shown exactly once. This is normal replay of the single retained record, not a duplicate. A reader also skips any later ledger line that repeats a native key or an exchange's request or ACK. It skips a malformed line, and an ACK that doesn't reference its exchange's retained request from the other thread. A skipped ACK leaves the exchange's ACK slot free. |

Ingest holds an exclusive lock and appends only whole lines. If a crash leaves a torn last line, it is skipped and never joined to a later record.

## Projection (#11)

```sh
ducklab-agent-output --project ducklab projection --report ID [--report-sha256 HEX [--report-body]] [--run RUN_ID ...]
ducklab-project --project ducklab agent-output projection --report ID ...   # same command through the launcher
```

The projection prints one JSON document to standard output and writes nothing. It refuses, with no output, in these cases:

- the project isn't given explicitly or isn't `ducklab`;
- the report ID isn't 12 hex digits or doesn't exist;
- the report doesn't match `--report-sha256`;
- the report, a store or the state directory is a symbolic link or isn't private, or `activity.jsonl` or `build.log` isn't an owner-only (for example `0600`) regular file owned by this user;
- a selected `--run` isn't among recent runs;
- `--report-body` is given without `--report-sha256`. The body is included only for a report matching the approved digest. Without `--report-body`, a lookup by ID returns metadata only, with or without a digest;
- `--report-body` is given and the body is over 16 KiB, contains control codes, or fails the privacy check.

The command takes no path arguments. The launcher's read commands (`agent-output …`, `reports`, `report`, `build-log`) no longer run the state initialization, so reading changes no file in the project state.

```json
{
 "schema": "ducklab.projection.v1",
 "project": "ducklab",
 "captured_at": "2026-01-01T18:40:00Z",
 "generator": {"tool": "ducklab-agent-output", "sha256": "SHA-256 of the tool file that produced this"},
 "limits": {"report_bytes": 65536, "report_body_bytes": 16384, "activity_events": 20, "build_runs": 10,
            "agent_output_entries": 20, "agent_output_text": 500, "tail_bytes": 2097152},
 "report": {"id": "0123456789ab", "issue": "8", "actor": "Scotty", "published_at": "2026-01-01T16:05:03Z",
            "title": "…", "bytes": 2116, "sha256": "…", "body": "only with --report-body"},
 "activity": {"latest_at": "…Z", "events": [{"at": "…Z", "issue": "…", "actor": "…", "kind": "report", "report_id": "…"}]},
 "build": {"latest_at": "…Z", "runs": [{"run": "…", "issue": "…", "actor": "…", "started_at": "…Z",
                                         "finished_at": "…Z", "result": "PASS", "exit": 0, "seconds": 2.1}]},
 "agent_output": {"latest_at": "…Z", "snapshot_captured_at": "…Z",
                  "entries": [{"at": "…Z", "source": "Scotty", "kind": "message|handoff|ack", "turn": "…", "item": "…",
                               "text": "…", "exchange": "…", "to": "…", "ref": {"turn": "…", "item": "…"}}]}
}
```

- **Identity and version.** `report.id` and `report.sha256` identify the exact report. `schema` and `generator.sha256` identify the format and the code that produced it.
- **Freshness.** `captured_at` is when the projection ran. Each section's `latest_at` is its newest record. `agent_output.snapshot_captured_at` is the freshest snapshot whose records are retained.
- **Safe fields only.** Activity carries time, issue, actor, kind and, for report events, the report ID. It never carries the message body. Build & Test carries run metadata, never commands, working directories or output. Agent Output omits native thread IDs; `source` comes from the binding. Its text is the already-accepted excerpt, at most 500 characters, checked again. `agent_output` is `null` when no binding exists.

Stage the output on the owner workstation by redirecting it into the approved private folder, for example:

```sh
ssh ducklab 'ducklab-agent-output --project ducklab projection --report ID --report-sha256 HEX' > APPROVED_FOLDER/ducklab-projection.json
```

## Staged reports

Owner-approved reports are staged on the owner workstation in one private file that G-Dawg reads by exact project and report ID. A systemd user timer runs a oneshot refresh. Nothing stays running, nothing asks a model, and nothing scans Reports or infers approval. Only the owner's private approvals file and, for ddsonic handoffs, an [admission](#standing-ddsonic-handoffs) under the owner's standing authority decide what is staged. Adding an entry to the approvals file needs the owner's explicit authorization and an amendment to that file. This changes neither the [projection](#projection-11) nor how it is staged.

### VM export

```sh
ducklab-agent-output --project NAME report-export --report ID --report-sha256 HEX
```

The export prints one `ducklab.report-export.v1` document with the report's `header` and `body`, `sha256` (the canonical file, which is `header` + blank line + `body`), `body_sha256`, `published_at`, `issue`, `actor`, `title` and `exported_at`. It reads only `~/.local/state/ducklab/projects/NAME/reports/ID.md` and writes nothing. It works for any canonical project (a primary checkout at `~/NAME`). It refuses, with no output, in these cases: the project isn't explicit or canonical, the ID isn't 12 hex digits or isn't in that project, the digest is missing or doesn't match, the report or its directory is a link or isn't private, or the body is over 16 KiB, contains control codes or fails the privacy check (including the project's `withhold` terms when it has a binding).

### Approvals (`ducklab.report-approvals.v1`)

The owner keeps this private file at `~/.config/ducklab/report-stage.json` (mode `0600`, never committed):

```json
{
 "schema": "ducklab.report-approvals.v1",
 "ssh_alias": "ducklab",
 "approved": [
  {"project": "ducklab", "report_id": "0123456789ab", "sha256": "64 lowercase hex digits"}
 ]
}
```

`ssh_alias` names the existing SSH alias. Each entry is one exact (project, report ID, SHA-256) triple, with at most 32 entries and no duplicates. Any other key, a malformed value or an unsafe file makes the whole file invalid.

### Staging file (`ducklab.report-stage.v1`)

`ducklab-report-stage refresh` writes `~/.local/state/ducklab/report-stage/reports.json`, or the file that `--staged` names. The installed pilot names a file in the owner's Documents pilot folder, which G-Dawg reads, as in [Workstation install](#workstation-install-examples). Create that directory beforehand with mode `0700`. The file has this shape:

```json
{
 "schema": "ducklab.report-stage.v1",
 "captured_at": "2026-01-01T18:45:00Z",
 "status": "ok | failed | withheld",
 "approvals_sha256": "digest of the approvals file used, or null",
 "failures": [{"project": "ducklab", "report_id": "0123456789ab or null", "error": "fetch failed"}],
 "projects": {"ducklab": {"0123456789ab": {
   "project": "ducklab", "report_id": "0123456789ab", "sha256": "…", "body_sha256": "…",
   "published_at": "2026-01-01T16:05:03Z", "exported_at": "…Z", "checked_at": "…Z",
   "issue": "8", "actor": "Scotty", "title": "…", "bytes": 2116, "header": "> Report …", "body": "…"}}}
}
```

- **Lookup.** Read `projects[PROJECT][ID]`. A missing project or ID means not approved, so there's no body. Recheck `sha256` over `header` + `"\n\n"` + `body`, and `body_sha256` over `body`. `ducklab-report-stage lookup --project NAME --report ID` does this and reads only the staging file. A wrong project, an unapproved ID and a missing ID all give the same `no approved report NAME/ID`.
- **Freshness.** `published_at` is the canonical publication time observed in the source. `checked_at` is when the workstation last verified that entry against the VM, and `exported_at` is the VM's time for that export. `captured_at` is when this file was written by the latest run. Compare each field only with earlier values of the same field, because the clocks can differ.
- **Failed runs.** A refresh that cannot verify an approved report exits non-zero and writes `status: failed` with that report in `failures`. The previous entry stays only if it has the same project, ID and approved digest, so it holds the same approved bytes, and its unchanged `checked_at` shows how old it is. A failed run never adds unverified content.
- **Revocation and rollback.** Anything not in the current approvals file is dropped on the next refresh, even when every fetch fails. If the approvals file is missing or invalid, the refresh writes `status: withheld` with no reports. `ducklab-report-stage withhold` does the same at once, with no network. Each write replaces the file atomically (a reader sees the old or the new file), under one lock, `.reports.lock`. A refresh that finds the lock held changes nothing. A linked or foreign destination is refused. A refresh reads the approvals file and the standing ledger again just before it publishes. If either one's bytes changed during its fetches, or it became unreadable or invalid, it exits non-zero and writes `status: withheld` with no reports, not the bodies it fetched. This check is not a recall. An edit made after the recheck takes effect only at the next refresh, and a staging file a reader has already read stays read. So any edit to the approvals file follows the order in [Workstation install](#workstation-install-examples).
- **Bounds.** Each fetch runs `ssh -T -o BatchMode=yes -- ALIAS 'exec "$HOME/.local/bin/ducklab-agent-output" …'`, the installed export named directly because a noninteractive login's `PATH` may lack `~/.local/bin`, with arguments that were validated first and quoted. Its output is capped at 64 KiB and its time at `--timeout` (default 30 seconds). Remote errors are reduced to `fetch failed`, `fetch timed out`, `fetch output too large` or `export failed verification`.

### Standing ddsonic handoffs

The owner can grant a standing authority for final, privacy-checked ddsonic handoff reports (Report `020e1ee5b81c`). It covers project `ddsonic` only. It starts only when the owner activates it, and the owner can revoke it at any time. Ordinary publication stays passive. Report text, titles, tags and requests carry no admission authority.

```sh
ducklab-report-stage authorize --reference REPORT_ID --staged ~/Documents/PILOT/reports.json  # owner, once
ducklab-report-stage admit --project ddsonic --report ID --report-sha256 HEX --staged ~/Documents/PILOT/reports.json
ducklab-report-stage revoke --report ID --staged ~/Documents/PILOT/reports.json   # withdraw one standing entry
ducklab-report-stage revoke --authority --staged ~/Documents/PILOT/reports.json   # withdraw the authority and its set
```

`PILOT` stands for the owner's Documents pilot folder. Give every standing command exactly the timer's `--staged` path.

- **Admission.** The coordinator runs `admit` after reviewing the exact report bytes. This explicit designation is the privacy attestation. `admit` fetches the report through the export and rechecks its digest. It then records the tuple, the authority reference and the privacy disposition in the ledger and refreshes at once. It succeeds only if that refresh leaves the exact report staged. The timer keeps the entry fresh.
- **Effective approvals.** The approvals file holds only individual approvals, and no standing command writes it. Each refresh, the timer's included, derives what it serves under the staging lock: every individual approval, then the active standing entries in the ledger. This union is an implementation decision for the owner's exact-candidate review. The report proposed writing standing entries into the approvals file. Deriving them keeps an individual approval independent even when it names the same project, ID and digest as a standing entry. That individual approval survives rotation, withdrawal and revocation. A standing entry whose ID is approved individually under another digest is never served. The refresh then names it in `failures` and exits non-zero until the operator withdraws it.
- **Evidence and binding.** Each standing decision is one durable append to the private ledger `~/.config/ducklab/report-stage.standing.jsonl`, beside the approvals file, and takes effect on its own. The ledger holds the owner's authorization reference, every admitted, retired, withdrawn and revoked ID with its digest, and the privacy disposition, but no report body. Nothing standing is written beside the staging file that G-Dawg reads: `authorize`, `admit` and `revoke` refuse, before touching anything, a `--staged` path whose directory, after resolving links, is the ledger's directory or contains it. Ordinary refresh and `withhold` keep no such check, since they never write the ledger. `authorize` binds the authority to the one absolute `--staged` path it was given. While that authority lasts, `authorize`, `admit` and `revoke` with any other path, a sibling file included, refuse and change nothing, and a refresh of another path serves no standing entry. A new binding needs the authority revoked first. The ledger's own lock serializes the binding. Standing commands hold it exclusively. A refresh holds it shared and refuses at once if a standing command holds it. A refresh or `withhold` with no ledger creates no file, and `withhold` never reads the ledger.
- **Capacity.** Individual approvals always keep their slots. Active standing entries use the spare slots, newest first. When a new admission doesn't fit, it retires the oldest standing entries that hold a slot, and its record names them. If individual approvals fill every slot, the admission is refused. When the owner adds individual approvals, the refresh stops serving the oldest standing entries that no longer fit and notes each one. No owner action is needed. Such an entry is displaced, not retired, so it returns if a slot frees before a later admission retires it. Withdraw it to end it.
- **Retries and denials.** An identical retry records nothing and keeps its place. It fails if the entry isn't staged afterwards. A report admitted once can't be admitted again after it is retired or withdrawn. A revoked authority can't be renewed. A new authority needs a new owner approval reference. A digest mismatch, another project, an individually approved ID, a conflicting digest or a missing authority is refused, and the refusal writes nothing.
- **Withdrawal.** `revoke` waits for an active refresh to finish. It then publishes the withheld view, appends the withdrawal and refreshes. A rotating admission withholds the same way before it records the retirement. Once the record exists, no refresh serves the withdrawn entries. If `revoke` stops early, run it again. A refusal that names no active entry or authority means the withdrawal was already recorded. Individually approved entries keep serving after the refresh. Canonical reports are never touched. Bytes already read can't be recalled.
- **Unusable ledger.** A ledger that is torn, malformed, linked or writable by others is refused as a whole. A record other than `authorize` is malformed unless it names the authority active at that point; with no active authority, before the first `authorize` or after a `revoke`, every such record is refused. Refresh then serves individual approvals only and exits non-zero, and every standing command refuses. To stop serving at once, follow the [stop and withhold order](#workstation-install-examples). It needs no ledger. Repair the ledger only with the owner's approval.
- **Trust.** `authorize` checks only that the reference has the form of a Report ID. It can't confirm that the owner approved it. Standing commands assume a trusted operator on the owner workstation who runs `authorize` only on the owner's direct instruction.

### Workstation install (examples)

Install only with the owner's approval. The VM needs a `ducklab-agent-output` that has `report-export`, installed as in [Install](#install). Copy `bin/ducklab-report-stage` from the approved commit to `~/.local/bin/` (mode `0755`). Then add these two user units:

```ini
# ~/.config/systemd/user/ducklab-report-stage.service
[Unit]
Description=Stage owner-approved Ducklab reports (read-only)

[Service]
Type=oneshot
UMask=0077
ExecStart=%h/.local/bin/ducklab-report-stage refresh --staged %h/Documents/PILOT/reports.json
```

```ini
# ~/.config/systemd/user/ducklab-report-stage.timer
[Unit]
Description=Refresh staged Ducklab reports

[Timer]
OnCalendar=*:0/15
Persistent=true

[Install]
WantedBy=timers.target
```

Qualify by hand before enabling the timer:

```sh
install -d -m 700 ~/Documents/PILOT
ducklab-report-stage refresh --staged ~/Documents/PILOT/reports.json; echo "exit $?"
ducklab-report-stage lookup --project ducklab --report ID --staged ~/Documents/PILOT/reports.json
systemctl --user daemon-reload && systemctl --user enable --now ducklab-report-stage.timer
systemctl --user list-timers ducklab-report-stage.timer; journalctl --user -u ducklab-report-stage.service -n 20
```

To revoke an approval or stop serving reports, follow this order. A staging file that a reader has already read can't be recalled, and a timer left running can refill the file after `withhold`. The order makes a deliberate revocation or rollback take effect without a latch, a daemon or another approval system:

1. Stop the timer: `systemctl --user disable --now ducklab-report-stage.timer`.
2. Run `ducklab-report-stage withhold --staged ~/Documents/PILOT/reports.json`. It waits for any active refresh to finish, then serves nothing. It works even when the standing ledger is unusable.
3. Edit the approvals file atomically: write a private copy and rename it over the file.
4. Only then run `ducklab-report-stage refresh --staged ~/Documents/PILOT/reports.json` by hand or re-enable the timer. To stop serving altogether, skip this step.

Keep the approvals file, the standing ledger and the staging file as the pilot's evidence.

## Exact-report access

`ducklab-report-access` serves each approved report as one file at a predictable path, with no limit on how many reports are active. It is opt-in and separate. Until the owner approves a cutover, [Staged reports](#staged-reports) stays as it is. The cutover imports that tool's approvals and ledger once. After that, this tool's private store is the only authority: the old files are never read again, and nothing here ever writes them.

```text
ROOT/PROJECT/ID.json
```

`ROOT` is a dedicated private folder that the reader can already open, for example `~/Documents/PILOT/exact`. No index, service, VM access or command is needed to read a report.

### Read one report

Open the exact path for the project and 12-digit report ID. If there is no file, the report isn't approved now. The file is the [VM export](#vm-export) document (`ducklab.report-export.v1`) without its `generator` field, plus `checked_at`, which is when the workstation verified those bytes against the VM. It is at most 64 KiB.

Check that `project` and `report.id` match the path. Then recompute `report.sha256` over `header` + `"\n\n"` + `body`, and `report.body_sha256` over `body`, both in UTF-8. Where the tool can run, `ducklab-report-access lookup --root ROOT --project NAME --report ID` does the same and reads only that file.

### Commands

```sh
ducklab-report-access activate --reference REPORT_ID --root ROOT --staged ~/Documents/PILOT/reports.json \
  --approvals-sha256 HEX --ledger-sha256 HEX                                 # owner, once
ducklab-report-access admit --project NAME --report ID --report-sha256 HEX   # routine, after the privacy screen
ducklab-report-access refresh                                                # timer or by hand
ducklab-report-access withhold --project NAME --report ID                    # one report, for good
ducklab-report-access withhold --all                                         # everything, until a new activate
```

- **Admission.** The coordinator screens the exact published bytes for privacy, then runs `admit`. That designation is the privacy attestation, and it needs no separate owner decision. Any canonical project works, new ones included, because the VM export refuses a name that isn't a primary checkout. Publication alone admits nothing. A refused admission records nothing, and an identical retry changes nothing.
- **Import.** The first `activate` reads both old files under the old ledger's lock, checks that neither changed, and commits everything in one transaction. For one project and ID:
  - An individual approval wins, whatever the ledger says.
  - Otherwise, a withdrawal in the ledger stays a withdrawal, and `admit` can't undo it.
  - Otherwise, a standing admission is served, including one the old tool retired only for capacity. The exception is a retired report whose old authority was later revoked: it isn't imported, and serving it needs a new `admit`.
  - `activate` prints how many of the approved reports the old tool had retired only for capacity. The old tool couldn't withdraw those, so review them at cutover and withhold any that shouldn't be served.
- **Refused imports.** The first `activate` needs the approved digest of each old file: `--approvals-sha256` and `--ledger-sha256`. It changes nothing if either file has another digest or is missing, malformed, unlocked or in use. An empty ledger counts as missing. If this workstation never had a standing admission, the owner confirms that with `--no-ledger` in place of `--ledger-sha256`, which is refused if the ledger has records. A ledger whose authority was revoked is a normal import: its withdrawals are kept.
- **After the import.** Editing the old approvals file or running the old tool's `admit` or `revoke` has no effect here. Use this tool's `admit` and `withhold` for every report, imported ones included. A report's approved digest never changes; publish changed content under a new ID.
- **Withholding.** `withhold` records the decision and then removes the file, with no network. It never waits for a fetch, and a fetch already running can't restore the report. If it can't record the decision, it still removes the bytes, exits non-zero and asks you to run it again. Do that before the next refresh, which could otherwise restore them. `withhold --all` lasts through every refresh until the owner runs `activate` with a new reference. Reports withheld one by one stay withheld after that. Withholding one report can't be undone, so to share that content again, publish it under a new ID. Bytes someone has already read can't be recalled.
- **Private store.** Decisions and verified copies are in `~/.local/state/ducklab/report-access/authority.sqlite3`, outside the reader root. Copies are kept after a withdrawal, but only privately. The store records its own location and refuses to run from a copy elsewhere.
- **Cutover record.** `~/.config/ducklab/report-access.cutover.json` is written after the import commits and before any report is served. It holds one digest that binds the import, the store's location, the reader root, the authorities and every withdrawal. It names none of them, and no option moves it. A lock file beside it lets only one command at a time check and write it, so if two first activations overlap, even with different `--state` folders, only one is ever served and the other is refused. While it exists, the old files are never imported again, with any reference, `--state` or `--approvals`. If the store is lost or damaged, or is an older or different copy, nothing is served or admitted. See [Restore the private store](#restore-the-private-store). Never delete or edit the record: without it, a lost store would look like a workstation that never had a cutover.
- **Refresh.** An approved report is downloaded once. After that, a refresh repairs or restores its file from the private copy, with no network. It first removes every file whose bytes aren't exactly the approved copy, then writes. If a write fails or is interrupted, that path is absent until the next refresh, never stale. It starts no new fetch after `--budget` seconds (600 by default), and the next refresh continues with the rest. Each fetch keeps the staging tool's time and size limits.
- **Reader root.** It must be a real, private folder of this user, empty at first activation, and must not overlap the private store, the approvals folder, the cutover record's folder or the old staging file's folder. It may sit inside that folder. Links in a report's place are removed, never followed. The tool leaves files it didn't create alone, but reports them and exits non-zero.

### Before activation: reader proof

Run this on the owner workstation from a checkout of the approved commit. It needs Python 3 and Git, uses only invented reports in a throwaway home, and contacts nothing. Name a new empty folder the reader can open, never the live staging folder:

```sh
install -d -m 700 ~/Documents/PILOT-proof
python3 -B tests/report_access_reader_proof.py ~/Documents/PILOT-proof
```

It prints exact paths and digests, then pauses while the reader confirms three things: every file opens and matches, one withheld file is gone, and all files are gone. It then removes what it wrote, and fails if anything is left in the folder.

### Activate

Activate only with the owner's approval of the exact commit and of the all-project scope. The approval reference must be new; the older ddsonic reference is refused.

1. Confirm that `cmp bin/ducklab-report-stage ~/.local/bin/ducklab-report-stage` prints nothing. The new tool loads its verification code from the staging tool beside it. If they differ, stop and report to the owner.
2. Copy `bin/ducklab-report-access` to `~/.local/bin/` (mode `0755`).
3. Freeze the old tool: run `systemctl --user disable --now ducklab-report-stage.timer`, and from now on don't edit its approvals file or run its `admit`, `revoke` or `refresh`. In particular, `revoke --authority` before the import would withdraw every standing admission for good. The old staging file stays readable meanwhile.
4. Record the snapshot with `sha256sum ~/.config/ducklab/report-stage.json ~/.config/ducklab/report-stage.standing.jsonl`.
5. Create the root with `install -d -m 700 ROOT`, then run the `activate` command above with those two digests. It prints how many approved and withdrawn reports it imported, and how many of them it is bringing back from capacity retirement. If it is interrupted at any point, run the same command again. Until the cutover record exists, nothing has been served; if the store is lost before then, the same command imports afresh. After that, the command continues from the store. Reports in the staging file whose digest is still approved aren't downloaded again.
6. Check several exact paths against their approved digests, including an old individual approval and an old ddsonic admission. Check that a withdrawn report has no file.
7. Stop the old serving: `ducklab-report-stage withhold --staged ~/Documents/PILOT/reports.json`. Keep the old approvals file and ledger unchanged as migration evidence.
8. Enable a timer like the [old one](#workstation-install-examples), under the name `ducklab-report-access`, with `ExecStart=%h/.local/bin/ducklab-report-access refresh`.

### Roll back

1. Stop the new timer: `systemctl --user disable --now ducklab-report-access.timer`.
2. Run `ducklab-report-access withhold --all` and confirm `ROOT` holds no files.
3. Keep the private store and both old files as evidence. Leave the old timer off and don't run the old `refresh`: the old files don't know about later withdrawals, so it could serve a withheld report again. To resume, the owner runs `activate` here with a new reference.

If activation fails before step 7 of the cutover, the old staging file is still in place. Whether to go back to the old tool is then the owner's decision, and any report withheld here must first be withdrawn there too.

### Restore the private store

If the private store is lost or damaged, or doesn't match the cutover record, `refresh`, `admit` and `activate` refuse, and files already in `ROOT` stay as they were. The owner supervises the recovery:

1. Stop the timer. Delete the files in `ROOT` by hand to stop serving.
2. Set the damaged store aside, with any `authority.sqlite3-journal` beside it, and keep both. Leave the cutover record and the old files alone.
3. Restore the newest copy of `authority.sqlite3` to its original path with mode `0600`, in a directory with mode `0700`. Keep the backup itself unchanged. A usable copy was made while no command was running.
4. If the copy has every withdrawal, `refresh` works again. If it refuses because the store doesn't match the record, the copy is older. Repeat, in any order, each `withhold` that came after the copy, and if there was a `withhold --all`, that too. If the owner had since activated a new reference, finish with that `activate` command, with the same reference and `ROOT`. A copy older than two such activations can't be made to match.

   If the last `withhold` before the loss was interrupted or exited non-zero, repeat it too, after everything else in this step, **even if `refresh` works without it**. The record may not include that withdrawal, so nothing would refuse, and `refresh` would serve the report again. If the copy lacks no other withdrawal, repeat it before running `refresh`.
5. Each `withhold` is recorded, but exits non-zero until nothing is missing. Then the store matches and serving can resume. Make no new withdrawal before that: the store could then never match, and you would have to start again from the backup. Reports admitted after the copy need a new `admit`.

If no copy can be made to match, or the record itself is lost or damaged, stop there: nothing is served. A lost record may be replaced by a backup of it, but only beside the current store, never beside a restored one. Otherwise report to the owner. Never delete the record to start over; that would bring back withdrawn reports.

## Install

Install only after the owner approves it, and only from the landed canonical `main` in `~/ducklab`. PR #12 changed two runtime files, `bin/ducklab-project` and `bin/ducklab-agent-output`. Install both together, because the launcher runs `ducklab-agent-output` from `PATH`.

1. **Record the rollback point.** Before updating `~/ducklab`, record its `HEAD` as `PREVIOUS` and the installed copies' digests as `PROJECT_SHA256` and `AGENT_OUTPUT_SHA256`. Confirm the installed copies match `PREVIOUS`:

   ```sh
   git -C ~/ducklab rev-parse HEAD   # PREVIOUS
   sha256sum ~/.local/bin/ducklab-project ~/.local/bin/ducklab-agent-output
   cmp ~/ducklab/bin/ducklab-project ~/.local/bin/ducklab-project
   cmp ~/ducklab/bin/ducklab-agent-output ~/.local/bin/ducklab-agent-output
   ```

   If either copy differs, stop and report to the owner.
2. **Bring in the landed source.** Run the baseline check in [Install on a guest](../README.md#install-on-a-guest) against the owner-approved `COMMIT`, which contains PR #12. A credential-free guest takes that commit through [Existing offline guest](fresh-guest.md#existing-offline-guest).
3. **Install and verify.** Stop any `follow` pane. From `~/ducklab`, run the [Project viewers](fresh-guest.md#agent-tooling) install. Repeat both `cmp` checks from step 1, which should print nothing, and confirm the launcher resolves the installed copy:

   ```sh
   command -v ducklab-agent-output   # ~/.local/bin/ducklab-agent-output
   ```

   A viewer that was left running keeps the code it started with. Restart or reopen it to use the installed files.

4. **Opt in.** The coordinator writes the [binding](#binding-ducklabpilot-bindingv1). Then either run the one-off `ducklab-project --project ducklab agent-output follow --pilot`, or press `p` in the normal pane to save the opt-in. Until then, Agent Output behaves as before.

## Rollback

Turning the view off and reverting the code are separate steps. Turning it off changes no installed file and deletes nothing. Revert the code only when the owner decides to.

### Turn the view off

1. Stop any `follow --pilot` one-off run.
2. In each normal pane whose scope line ends `+ pilot threads` or that shows `Pilot threads unavailable`, press `p`. Confirm the redrawn pane shows neither and no `view not saved` notice appears. A reopened normal pane then starts with the pilot off.
3. Stop delivering snapshots and staging projections.

Keep the pilot directory (binding, snapshot, ledger), the saved `preferences.json` and any staged projection file. They are the pilot's evidence and approved private files. A later removal is a separate, authorized step under [Workspace retention](operations.md#workspace-retention), and only after [Before removing anything](operations.md#before-removing-anything) passes. Canonical Codex threads, Claude transcripts, Activity, Build & Test and Reports are never written by the pilot and need no change.

### Revert the code

Turn the view off first, stop every viewer, and wait for the safe idle point in [Existing offline guest](fresh-guest.md#existing-offline-guest). Substitute `PREVIOUS`, `PROJECT_SHA256` and `AGENT_OUTPUT_SHA256` from [Install](#install) step 1. The block below stages both previous files beside the installed copies and checks them against the recorded digests. It replaces a file only after both staged files pass. If staging or that check fails, it replaces nothing and removes its staging copy. The two final renames are separate operations, so if one of them fails the installed pair can be mixed. The closing check compares both installed files with the recorded digests:

```sh
( set -eu
  umask 077
  cd ~/.local/bin
  stage=$(mktemp -d .ducklab-revert.XXXXXX)
  trap 'rm -rf -- "$stage"' EXIT
  for f in ducklab-project ducklab-agent-output; do
    git -C ~/ducklab show "PREVIOUS:bin/$f" > "$stage/$f"
  done
  printf '%s  %s\n' PROJECT_SHA256 ducklab-project AGENT_OUTPUT_SHA256 ducklab-agent-output |
    (cd "$stage" && sha256sum --check --strict --quiet)
  chmod 0755 "$stage/ducklab-project" "$stage/ducklab-agent-output"
  mv -f "$stage/ducklab-agent-output" ducklab-agent-output
  mv -f "$stage/ducklab-project" ducklab-project
)
printf '%s  %s\n' PROJECT_SHA256 ducklab-project AGENT_OUTPUT_SHA256 ducklab-agent-output |
  (cd ~/.local/bin && sha256sum --check --strict)   # both lines must read OK
```

If the block stops with an error or either line reads `FAILED`, the revert is halted: leave the files as they are and report the mismatch to the owner. Otherwise restart or reopen each viewer so it uses the reverted files.

## Tests

`tests/test_visibility_pilot.py`, `tests/test_agent_output_filters.py` and `tests/test_report_staging.py` use only synthetic bindings, snapshots, preferences, approvals and project stores in a throwaway `HOME`. The staging tests reach the export through a fake `ssh` that runs it locally. They also cover standing admission, rotation, withdrawal, interrupted runs, identical individual approvals, an unusable ledger, a ledger kept beside the approvals file away from a synthetic Documents pilot folder, sibling or alternate staging paths that can't change or expose the bound authority, ledger records without an active authority or of the wrong shape, and staging paths beside or above the ledger. `tests/test_report_access.py` covers [exact-report access](#exact-report-access) the same way, reading each report as a plain file. That includes a lost, truncated or older private store, a damaged cutover record and an interrupted import.
