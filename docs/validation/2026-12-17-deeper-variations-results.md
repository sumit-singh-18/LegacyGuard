# Deeper variations: results (2026-12-17)

**On 46 fresh bugs from 25 new projects, the guard found 24, against 23 for the previous guard. Both left the same 8 unchecked.**
No harness, no model, without the fix's own tests. Rules fixed before the run, committed with the code (3d82f0f):
[pre-registration](2026-12-17-deeper-variations-preregistration.md).

| Mined set 3, one run each | guard 3d82f0f | previous guard 164d22d |
|---|---|---|
| found, by the pre-registered rule | **24 of 46** | 23 of 46 |
| of those, the example shown is clearly about the bug (Claude's reading) | 23 | 22 |
| missed: compared and called unchanged | 14 | 15 |
| unchecked | 8 | 8 |
| median / p95 time per bug | 7.0 s / 33.1 s | 7.0 s / 32.9 s |

**False alarms, pre-registered run:** 2 of 139 edited functions (101 judged on live calls). Before freezing, on the second set's
projects: 0 of 152 (seed 1) and 1 of 149 (seed 2).

## What changed, and what it did here

The changes came from reading the 14 misses of the second mined set (where 8 of them are now found; not clean, that set was read).
On this fresh set the gain is small:

- **virtualenv 1b63f2b** is the one new find: a varied live call (`self.version` changed) reaches the code that reads the wheel's metadata.
- **Two passes are now untested instead of verified** (XlsxWriter `Workbook.define_name`, w3lib `_urlsplit`): their inputs ran the
  changed lines, but none of the 8 and 3 bugs planted there changed a result. Both bugs were in other functions; the w3lib one is still
  missed.
- **Errors the old code raises on purpose** gave two more examples on oauthlib a34239c (`ValueError` became `TypeError`); that row was
  already found.
- No new false alarm came from the new rules, and the time per bug did not move.

The honest reading: the earlier set's misses were mostly cases where the right value was close to the tests' own values. On new projects
most misses have other causes (below), so the deeper variations add one bug in 46.

## The found row that is not about the bug

coveragepy 3f94a25: the difference shown is only line numbers inside printed traceback text (a known limit: output that contains source
places). The bug itself, in `show_help`, was not reached (7 of 9 changed statements ran).

## Why 14 were missed

Passes on live calls that never take the bug's path (flask 7203fea, parsel 812222d, cmd2 47d3769, cachetools ec33a65, falcon 5fd985e,
faker 6856176, dnspython a2868a8, pluggy 4d6b10d, sqlite-utils 0ad1dcc, platformdirs 385752b, fsspec f515dd9), a function the tests never
called (python-semver 8232a8f), non-deterministic output (oauthlib 14fc30c), and w3lib f4ce2aa (now untested on the edited function, but
the case counts as quiet). Most were labelled weak.

## The false alarms

- **flask `send_from_directory`**: a response built from a file. First the `Last-Modified` header differed because a checkout stamps each
  file with its own time. **Fixed after the run (not clean):** when a baseline is built, files with the same bytes as in the working
  tree get the working tree's times (`baseline.match_times`, also in `ci.run`). Re-run on flask: the times now agree, but the ETag
  still differs, because Flask puts a checksum of the file's absolute path in it, and the two trees live at different paths. Path
  masking cannot reach a value computed from a path. Left as a limit.
- **fsspec `DirFileSystem.created`**: an event loop was created in the new run only. It did not come back when the same draw was run
  again; cause not found.

## Limits

- One run per guard; the one-bug difference is within what a rerun can change (the earlier set showed rows that flip).
- Four projects were lost before any run because their tests did not run in the shared environment (see the pre-registration).
- Results computed from the tree's own path (hashes, ETags) read as changed.
- "Clearly about the bug" is one reader's judgement, by the author of the tool.
- The set is spent: changes made after reading it need another set to be measured.
