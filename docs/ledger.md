# Ledger

[Experiment rules](experiment-rules.md) take precedence. See the [architecture](architecture.md)
for modules, model calls, and errors.

## Money

| Area | Rule |
|---|---|
| Storage | Store and sum integer micro-USD (US$1 = 1,000,000). |
| Floats | Never use `float`. |
| Names | Include the unit, e.g. `cost_micro_usd`. |
| Parsing | Parse prices and costs directly as `Decimal`, e.g. `json.loads(..., parse_float=Decimal)`. |
| Precision | Calculate the whole amount, then round once, because token prices can be below one micro-USD. |
| Round up | Costs, reservations, and refunds of income |
| Round down | Income and refunds of costs |
| Monthly splits | Preserve the total and allocate leftover micro-USD to the earliest months. Never give a month without a share any leftover. |

## Entries

| Entry | Spending limits | Counts toward success |
|---|---|---|
| Opening spend | Yes, in its UTC day and month | As a cost |
| Reservation | Until settled | No |
| Settlement | Yes | As a cost |
| Settlement correction | Yes, but it never lowers the call below its settlement | Yes |
| Other cost, income, refund, and their corrections | No | Yes |
| Credit purchase | No | Only its fee, as an other cost |
| Create, restore, stop, resume, block, lift | No | No |

## Entry rules

| Area | Rule |
|---|---|
| Open reservation | A reservation stays open until a settlement with the same call ID exists. |
| Call period | Settlements and their corrections use the reservation's UTC day and month, whenever they are written. |
| Settlement month | A settlement stores its reservation's UTC month. |
| Cost months | Another cost stores the month it was paid, or all months it covers. |
| Later months | A cost of only one month never counts after the current month, but one of several months may. |
| Income month | Income stores the month it was received, which is never after the current month. |
| Month checks | The `ledger` module, not a trigger, checks for later months, because a new trigger would need a new schema version. |
| Opening spend month | Opening spend stores no month and counts in the UTC month it was written. |
| Corrections | Append a signed difference that references the original entry and counts in the same months. A zero difference is valid only when it names an unrecorded-cost line. |
| Corrections and limits | A corrected call counts toward spending limits as its latest correct amount or its settlement, whichever is higher, so a mistyped correction can be undone but spent allowance never returns. |
| Corrected months | Split the correct total as if it had been entered first, then store each month's difference. Correcting 100 to 101 over three months turns 34/33/33 into 34/34/33, so the correction stores 0/1/0. |
| Correctable entries | Only settlements, other costs, income, and refunds can be corrected. |
| Refunds | Reference the settlement, other cost, or income they return, and count only in its months. Split them in the proportions it counts for with its corrections, or over only the affected months for part of a period. Split evenly if it counts for nothing there. |
| Refunded months | When the original counts in several months, `admin` requires the months the refund is for, even if it is for all of them. |
| Refund conversion | `admin` shows the original's currency conversion, and says so if the refund has none. |
| Correction conversion | `admin` requires a conversion when the original has one, unless the correct amount is zero or unchanged. |
| Corrected conversion | A correction's conversion replaces the original's in what `admin` shows and requires. `settle` takes no conversion, so use `correct` when one is needed. |
| Refund above its original | Accept it, because exchange rates move. `admin` shows the original's amount and earlier refunds, and warns before the human types `yes`. |
| Refund above one month | `admin` also warns when the refunds exceed what the original counts for in one of its months, beyond the micro-USD that splitting can add. |
| Correction below its refunds | `admin` gives the same warnings for a correction. |
| Months below zero | No month of an entry with its corrections may count below zero. |
| Wrong correction | Append another correction to the original entry. |
| Stop | The latest stop or resume controls the stop. |
| Block | The latest block or lift controls the block. |
| Independent controls | Stop and block never change each other or any total. |
| Reasons | Stop, block, resume, and lift require a reason. |
| Money reasons | `admin` also requires a reason for every other cost, income, refund, credit purchase, and correction. |
| Overrun block | When a settlement or correction leaves a call's cost above its reservation, the `ledger` module, not a trigger, also appends a block in the same transaction. Record the call ID, reservation, and actual cost with the reason. |
| Run lock | Opening spend, resume, lift, a repair, and settling a call by its ID require it. |
| No run lock | The commands for a stop, block, other cost, income, refund, credit purchase, and correction never need it. |
| Admin lock | Every `admin` write, stop included, takes `<name>.db.admin-lock` without waiting, so only one `admin` command writes at a time. A run never takes it, so stop works while the agent runs. |
| When to lock | Create, replace, and restore hold it for the whole command. Stop takes it at once. Every other write takes the admin lock, then any run lock it needs, only after the human types `yes`, reads the state again, and releases both after the write, so a command waiting at its prompt never blocks stop. |
| Backup lock | A backup takes only the admin lock, at once and for the whole command, so it works while the agent runs. |
| Lock order | `admin` takes the admin lock first, then any run lock it needs, and releases both on any refusal. |
| Before locking | Every command except create, replace, and restore, such as stop, a correction, or a show, checks that it exists, showing the resolved path, before it creates any lock file. Replace and restore show the resolved path and require only that `data/` exists, so they still recover a lost ledger or an interrupted archive. |
| Reading only | A command that only shows opens the ledger read-only and creates no file. |

## Storage rules

| Area | Rule |
|---|---|
| SQLite | Use `STRICT` tables and `synchronous=EXTRA`, because with `FULL` a power failure on Linux can undo the latest commit. |
| Append-only | Triggers reject updates, deletes, and replacement inserts, including `INSERT OR REPLACE`. |
| Entry order | Number entries 1, 2, 3, and so on without gaps. |
| Entry rules | Enforce them with constraints and triggers wherever SQLite can, so they hold for every writer. |
| Rejected entry | It undoes its whole transaction, even if the caller catches the error. |
| Settle once | Triggers reject a second settlement for a call. |
| Proof | Test each prohibition. |
| Creation | Only `admin` creates a ledger. `ledger` provides the creation function, and only `admin` and tests call it. A failed creation leaves an unreadable file. It refuses if an SQLite companion file exists at the new name, because SQLite would delete it. |
| Opening the file | Opening a ledger file never creates one. |
| File name | Require a `.db` suffix, covered by git ignore and pre-commit. |
| Location | Keep ledgers in `data/` under the working directory, so humans run `admin` from the repo root, where git ignores the folder. Only `admin` create makes the folder. |
| Ledger names | 1 to 64 lowercase letters, digits, `_`, and `-`, starting with a letter or digit, and never a Windows device name: `con`, `prn`, `aux`, `nul`, `com0` to `com9`, or `lpt0` to `lpt9`. So one ledger's name never matches another's temporary or archive name. |
| File handles | Read an open ledger only through SQLite. On Linux and macOS, closing any other handle to the file releases the locks that SQLite holds in the same process. |
| Journal mode | Every connection uses SQLite's rollback journal (`journal_mode=DELETE`), never WAL, so a read-only open creates no file and the only companion file is `<name>.db-journal`, left only by an interrupted write. |
| Final names | The ledger `<name>.db`, its SQLite companion files, its unrecorded-cost file `<name>.db.unrecorded`, its run lock `<name>.db.lock`, and its admin lock `<name>.db.admin-lock`. |
| Name timestamps | `YYYYMMDDTHHMMSSffffffZ` in UTC from the injected clock, e.g. `20261224T031500123456Z`, because Windows forbids `:` in file names. One attempt uses one timestamp for every file it names. |
| Temporary name | `<name>.db.tmp-<timestamp>`, plus SQLite's own companion suffixes. |
| Backup name | `<name>.db.backup-<timestamp>`. |
| Archive names | `<name>.db.archive-<timestamp>` followed by the archived file's suffix after `<name>.db`, e.g. `x.db.archive-<timestamp>`, `x.db.archive-<timestamp>-journal`, and `x.db.archive-<timestamp>.unrecorded`. Lock files are never archived. |
| No overwrite | Create temporary files exclusively. Move a file only under the run lock, after checking that the target is absent, with one atomic `os.rename`; only `admin` creates these names, and only under the lock. A collision refuses the attempt; never add a counter. |
| Startup names | Startup checks only the exact final paths of the ledger and its unrecorded-cost file. |
| Create names | Create refuses on the files listed under [create or restore](#create-or-restore), lists leftover temporary files and continues, and never counts a lock file. |
| Repair names | Repair reads only the final unrecorded-cost file. |
| Replace and restore names | They refuse if any name with the attempt's timestamp exists before the attempt creates it, list leftover temporary files of earlier attempts and continue, archive the ledger, its SQLite companion files, and its unrecorded-cost file but never a lock file, and read archived unrecorded-cost files for opening spend. |
| Install check | Immediately before moving the prepared ledger to its final name, require that no SQLite companion file exists at a final name, and refuse the attempt otherwise. The run and admin locks keep every other writer out, so a companion file there can only come from an earlier crash. |
| Clock in tests | A test that repeats an attempt advances the controlled clock, so each attempt gets new names. |
| Unreadable | An unreadable ledger never means zero spending. |
| Empty file | Refuse a file of zero bytes before SQLite opens it, because SQLite would delete the files beside it. |
| Missing parts | A missing file, table, trigger, first entry, test/live mark, or schema version makes the ledger unreadable. |
| Damage | A failed SQLite integrity check, a gap in the entry numbers, a row that refers to a missing entry, or an entry whose months do not add up to its amount makes the ledger unreadable. |
| WAL file | A file in WAL mode is unreadable. |
| Undetected loss | Missing latest entries cannot be detected. |
| Hot journal | A read-only open cannot roll back an interrupted write, so a show reports the ledger as unreadable after an interrupted write and points the human to a write command, which rolls it back. |
| Rollback check | Before any open for writing rolls back an interrupted write, try it on a copy, and refuse without changing a file if the ledger stays unreadable, because SQLite would delete the journal anyway. |
| Text | Text in an entry that is not valid UTF-8 makes the ledger unreadable. |
| Time format | Use timezone-aware datetimes and one UTC ISO 8601 text format with microseconds, e.g. `2026-12-24T03:15:00.123456Z`. |
| Write time | Read each entry's write time inside the transaction and reject a time earlier than the latest entry, with an error of its own. |
| Metadata row | Store the test/live mark and an integer schema version in one metadata row written at creation. |
| Metadata protection | Triggers reject any insert, update, or delete of metadata after creation. |
| Reading metadata | Any number of metadata rows other than one makes the ledger unreadable. |
| Current version | The `ledger` module defines one current version, starting at 1. |
| Other versions | A missing, older, or newer version makes the ledger unreadable. |
| Schema check | On opening, compare every schema entry in the file, including extra ones, with the expected schema for its version. |
| Schema difference | Any difference makes the ledger unreadable. |
| Version changes | A PR that changes the schema raises the current version. |
| Version test | A test fails when the expected schema changes without a new version. |
| Upgrades | Add upgrade rules here before the current version passes 1. |
| Matching model | Fake models require test ledgers, and real providers require live ledgers. |
| Test ledgers | They follow the same rules and are excluded from experiment results. |

## Back up

`admin backup` saves a copy of a ledger beside it.

| Backup | Rule |
|---|---|
| Content | Copy the whole ledger as of one moment, without a write in progress. |
| No confirmation | Write at once, without a confirmation or a terminal, because it changes no existing file. |
| Durability | Flush the file and, on Linux and macOS, its folder, then read it back and compare it. |
| Shown | Show its file name, mark, creation time, latest entry time, and entry count. |
| Unrecorded costs | Warn that the unrecorded-cost file is not in the backup. |
| Failed backup | Its file may stay, and is refused as a restore source if it is unreadable. |

## Create or restore

Applies to new ledgers, replacements for lost or damaged ledgers, and restored backups.

```mermaid
flowchart TD
    Lock["Take admin lock, then run lock"] --> Prepare["Prepare ledger under temporary name"]
    Prepare --> Mark["Append create/restore entry, stop, and block atomically"]
    Mark --> Close["Close it and confirm no SQLite companion files"]
    Close --> Archive["Archive old files"]
    Archive --> Install["Move prepared ledger to final name"]
    Install --> Corrections["Re-enter lost corrections and settle open calls with a known cost"]
    Corrections --> Opening["Record opening spend"]
    Opening --> Clear["Resume and lift separately"]
    Clear --> History["Re-enter other lost entries"]
```

| Installation | Rule |
|---|---|
| Who | Only `admin` creates, replaces, or restores a ledger. |
| Run lock | Hold it until the ledger has its final name. |
| Admin lock | Hold it for the whole command, so a stop during a create, replace, or restore refuses at once. The new ledger starts stopped. |
| Manual copies | Never copy a backup into place by hand. |
| Create | Refuse if a ledger, SQLite companion file, unrecorded-cost file, archive of one, or backup exists for the same ledger name. |
| Replace or restore | Use a separate explicit command whenever old files, archived files, or backups exist, with a reason that the new entry stores. |
| Replace | `admin replace` installs an empty ledger. |
| Restore | `admin restore` installs a copy of a backup or an archived ledger. |
| Restore source | Name a file in `data/` that is a backup or an archived ledger of the same ledger name, listed without this input. The list also names each file that cannot be a source, and why. |
| Refused sources | Refuse an unreadable source, which includes another schema version, and a source with another mark. |
| Old ledger | It is the ledger at the final name or, without one, the latest archived ledger. |
| Restore confirmation | Show the creation time, latest entry time, and entry count of the source and the old ledger. |
| Restore warning | Warn of each of these that differs, that no readable old ledger exists to compare with, or that a readable copy other than the old ledger has a later entry, with its entry count, because only the old ledger is compared. A later entry does not mean more history, because a replacement starts empty. |
| Left out | List every money entry that a readable old ledger has and the restored one will lack, with its corrections. Show lost settled calls as one total per month, and each lost open call on its own, because an archived unrecorded-cost file can hold its cost too. |
| Entered again | Mark each other cost, income, refund, and credit purchase that the restored ledger already has with the same reason, amount, and months. Warn if the restored ledger also has entries that the old one lacks, because what a human entered again after an earlier replace or restore can be in both in another form. |
| Old controls | Show the active stops and blocks of a readable old ledger, also when it is already archived. |
| Restored entries | Append the restore entry, a stop, and a block, and name the source in the reason of both controls. |
| Test/live mark | Replacing or restoring keeps the old or archived ledger's mark. |
| Live after test | Create the live ledger under a new name, because a ledger name keeps its mark. |
| Live ledgers | `admin` creates only test ledgers until the real provider milestone. |
| Unreadable old mark | A human must state the mark explicitly. |
| Only backups | Without an old or archived ledger, a restore keeps the mark of its source, and a replacement needs a stated mark. |
| Other marks | Refuse a mark that differs from that of any readable old ledger, archived ledger, or backup of the name. |
| Archived ledgers | Open an archived ledger only read-only. It counts as unreadable without a journal that it may need, so the human states the mark and restore refuses it as a source. |
| Needed journal | An archived ledger may need the journal beside it, and a journal without its ledger belongs to the latest ledger archived before it, if there is one. A journal with an empty or zeroed start is not needed, because its write had not changed the ledger. |
| Archive | Include the old ledger, its SQLite companion files, and its unrecorded-cost file, moved in that order. An interrupted write is first rolled back if that makes the ledger readable, so a journal left beside a readable one is not needed. The ledger goes first, so a failed or interrupted move leaves no ledger at the final name, which prevents a run. |
| Unreadable cost file | Refuse to archive an unrecorded-cost file that cannot be read or is not a regular file, because opening spend could not show it. The human notes its costs and keeps it elsewhere. |
| Late clock | Warn before a replacement if the clock is behind the old ledger's latest entry, because an archive's name tells its month. |
| Clock that ran ahead | Entries dated in the future block every write until then. Correct the clock, then restore a backup from before them, or replace the ledger. |
| Names | Git must ignore the temporary, archive, and backup names. |
| Unique names | Every attempt uses new temporary and archive names. |
| Leftover temporary file | Leave it in place and never reuse it. |
| Existing files | Never overwrite or delete files. |
| Durability | On Linux and macOS, flush the folder after the archive, before the move, and again after it. A failure before the move refuses it. One after it warns, because the ledger is already in place. |
| Interruption | Before the move, the missing final ledger prevents a run and the same command can be repeated, which keeps the files archived so far. |

| Opening spend | Rule |
|---|---|
| Preconditions | Take the run lock again and require an active stop. |
| Unrecorded costs | Refuse opening spend while the ledger's unrecorded-cost file exists, because its calls count as their reservations until `admin repair`, which can lower them. |
| Open calls | List those of the current UTC month with a warning to settle any with a known cost first, because opening spend subtracts their reservations. |
| Earlier open calls | List those of earlier months, such as calls that a restore reopened, with a warning to settle any with a known cost and never to enter one as other cost, because the next run settles it. |
| Test ledger totals | Enter 0 for both, or a chosen amount to test a limit, because a fake model has no provider. With archived costs the ledger lacks, enter what it already counts plus those, unless an earlier opening spend includes them. After a restore, include the lost model costs of the month too. Count a call that is in both once, at its archived cost. |
| Archived costs | Show every line of every archived unrecorded-cost file, grouped by reservation month, with the total of each month. |
| Archived calls in the ledger | Mark each whose reservation the ledger has as open, or as settled with its cost after correction. The human settles an open one instead of entering it as other cost, which would count it twice. |
| Already entered | For each earlier month with archived costs, show the opening spend and other costs that the ledger already has for it. |
| Clock that ran ahead | Show apart each archived cost reserved after today or after its file was archived, so the human counts it in the month it was really made. Show those that the ledger already holds on their own, because only an open one still needs a settlement. |
| Orphaned companions | Show every other archived file that has no archived ledger with the same timestamp, such as the `-journal` of an unreadable ledger whose archive was interrupted. |
| Damaged lines | Show each with its file and line number, and refuse until the human states the UTC day and cost of its call, named by file and line number. If the ledger has the call, the human corrects it with `settle` and states a cost of 0, so it does not count twice. |
| Handled damaged lines | Need no statement. An entry handled the line if its line number and SHA-256 match and it was written before the file was archived, with no call reserved in between. |
| Unknown time | Treat a line without a valid reservation time as damaged. |
| Earlier damaged lines | Only show a damaged line whose file was archived in an earlier UTC month, because it cannot hold a call of the current month. |
| Date | Show the UTC date for confirmation and refuse the entry if the day changes afterward. |
| Totals | After the stop, a human reads and enters the provider totals for the current UTC month and day. |
| Missing monthly costs | The human adds archived costs reserved this UTC month that are missing from the provider's monthly total. |
| Missing daily costs | The human adds archived costs reserved today that are missing from the provider's daily total. |
| Archived costs left out | Before the human types `yes`, warn if the opening spend of the month or day, earlier and new, is below the archived costs of that period whose calls the ledger lacks, because only opening spend can count them. Earlier opening spend cannot hold a call reserved after it. For a stated day, assume the latest time the call can have: the end of the day, or the archive time if that is on the same day. |
| Zero | Require explicit totals even when zero. |
| Difference | Subtract what the ledger already counts for each period: earlier opening spend, open reservations, and settlements. |
| Corrected settlements | Subtract what they cost after correction, even when lowered, so costs match the provider's and limits can only count too much. |
| Refunds | Do not subtract them, because they never restore the allowance. |
| Negative difference | Raise it to zero. |
| Daily above monthly | Raise the monthly amount to the daily amount. |
| Adjustments | Show every raised amount before the human confirms. |
| Entry | Append one entry with the monthly amount and its daily portion, even when both are zero. |
| Too low | Repeat with corrected totals. |
| Too high | Create a new ledger or restore a backup without the incorrect entry. |

| Reopening | Rule |
|---|---|
| Resume and lift | Require opening spend after the latest create/restore entry. |
| Human check | Check why the old ledger was stopped or blocked, then clear each control separately with a reason. |
| Lost corrections | Before opening spend, re-enter those of entries the ledger has, and settle each open call with a known cost. Opening spend subtracts what these count, so entering them afterward would count them twice. |
| Lost entries | Re-enter lost other costs, income, refunds, and credit purchases for every affected month. |
| Lost model costs | Enter those from earlier months as other costs, except for calls the ledger has as open, which `settle` closes. Include those of the current month in the opening spend totals, also for a test ledger. |
| Success | Defer judging affected months until their history is restored. |

## Unrecorded costs

| File | Rule |
|---|---|
| Location | Keep it next to the ledger under its [final name](#storage-rules), so git ignores it. |
| Format | Store one line per call: the SHA-256 of its JSON text, a space, and that text. |
| Fields | The JSON text holds `call_id`, `cost_micro_usd`, the reservation's UTC time as `reserved_at`, and as `reason` why the cost is not the reported one, or null. |
| Append-only | Never rewrite a line, and start a new one after a line that was cut off. |
| Durability | Flush each line to disk with `fsync` before continuing, and on Linux and macOS its folder as well. |
| Startup | A file present at startup prevents a run. |

For a ledger still in use, a human runs `admin repair`:

```mermaid
flowchart TD
    Read["Read every line"] --> Check["Check each line against the ledger"]
    Check --> Ask{"Any line needs a human?"}
    Ask -->|Yes| List["List those lines, write nothing, and exit"]
    List --> Settle["Human runs settle with the line, call ID, and correct cost"]
    Settle --> Read
    Ask -->|No| Confirm["Human types yes"]
    List --> Archive["For a call the ledger lacks, human runs backup and restores it"]
    Confirm --> Write["Settle each open call that has a line, with any required block, in one transaction"]
    Write --> Remove["Remove file"]
```

A repair uses the first row that applies to a line:

| Line | Repair |
|---|---|
| Intact, and equal to its call's settlement | Skip it |
| Handled by an earlier entry | Skip it |
| Damaged | Ask a human |
| Its call is not in the ledger | Refuse, and point to a backup and a restore |
| Its call was reserved at another time, or is settled at another cost | Ask a human |
| Its cost is too large to store | Ask a human |
| Intact, and its call is open | Settle it |

| Repair | Rule |
|---|---|
| Transaction | Settle all lines and append any required blocks in one transaction, so a repair is never half done. |
| Interruption | Skipping equal settlements makes the command safe to repeat. |
| Completion | Remove the file only after every line is settled or skipped and the ledger is written. If it cannot be removed, the command says so and can be repeated. |
| Order | An earlier line counts as settled when a later one is checked. |
| Open calls without a line | Show them before the human types `yes`, because the next run settles them at their reservations. |
| File type | Read only a regular file, never a link. |
| Damaged line | Show how it starts and its SHA-256, so a change anywhere in it while the human reads is noticed. A line with a valid checksum but values that `budget` never saves, such as a negative cost, counts as damaged. |
| Handled lines | The settlement or correction stores the file, line number, and SHA-256 of the line's raw bytes without its newline in their own fields, never in the reason. A later run skips a line only when all three match and no call was reserved after that entry. The file prevents new reservations, so a later one means the entry handled a line of an earlier file. |
| Unknown call | Back up the ledger and [restore](#create-or-restore) that backup, which keeps the history, archives the file, and shows its costs for opening spend. |

`admin settle` records a cost that a human states for one call, with or without a file:

| Settle | Rule |
|---|---|
| Inputs | The call ID, the correct cost, a reason, and the line number if the file has a line for the call. |
| Open or settled call | Settle an open call, and correct a settled one. |
| Block | Block if the cost exceeds the reservation. |
| Lines | Accept only a line that a repair would ask about, and only for its own call if the line is intact and the ledger has that call. |
| Nothing to correct | If the call already counts as the stated cost, close the line with a zero correction that names it. Without a line, refuse. |
| Unknown call | Refuse an intact line whose call the ledger does not have, because no entry could hold its cost. Refuse a call without a line too, and point to opening spend for this month or other cost for an earlier one. |
| Above the reservation | Before settling an open call, warn that the limits keep counting the amount even if it is corrected later. |
| Call not saved | If the cost could not be saved, the file may have no line for it, a damaged one, or an intact one. A repair handles an intact line. Otherwise the human uses the call ID and cost from the error that ended the run. |
| Opening spend entered after the call | Lowering the call, with `settle` or `correct`, warns that this opening spend can now be too low, because it left out what the call counted for then. In the call's month, enter opening spend again. Later, enter what that month lacks as an other cost. |
