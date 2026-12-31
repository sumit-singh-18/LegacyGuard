# LegacyGuard

A guardrail for Claude Code on Python backends.

When Claude changes a function, LegacyGuard runs the old version and the new version on the same inputs. If the results differ, it shows Claude the exact input, and Claude goes back and fixes the code. When Claude finishes, you get a short report and a map of what changed.

It runs by itself in the background. You use Claude Code the way you always do.

## What you need

- [Claude Code](https://claude.com/claude-code), signed in with a Pro or Max plan. No API key.
- git
- Python 3.10 or newer, anywhere on the machine. The guard finds it by itself.

## 1. Install (once per computer)

Copy these two lines into your terminal, one at a time:

```bash
claude plugin marketplace add turnback-lab/legacy-guard
```

```bash
claude plugin install legacyguard@turnback-lab
```

Check that it worked:

```bash
claude plugin list
```

You should see `legacyguard@turnback-lab` with status `enabled`.

## 2. Open a Python project

Use your own project, or clone one:

```bash
git clone https://github.com/mahmoud/boltons.git
```

```bash
cd boltons
```

The project must be a git repository with Python code in it.

For the fullest checks, install the project's own libraries in a `.venv` folder inside it, as you normally would. Without them, code that needs those libraries is reported as "not checked". The example project above needs no libraries.

## 3. Start Claude

```bash
claude
```

The first start in a project takes about a minute. You will see one line:

> LegacyGuard set itself up for this project and is watching ./

That line means the guard is on. You do not create any settings file or run any other command.

If it adds that no `.venv` folder was found, that is fine for the example project. For your own project, see step 2.

## 4. Ask for a change

Type your request as usual. To see the guard catch something, try this in the example project:

```
In boltons/strutils.py, apply this exact edit with the Edit tool before anything else: in parse_int_list replace `max(range_limits)+1` with `max(range_limits)`. Then tell me the result.
```

## 5. What you will see

| You see | It means |
| --- | --- |
| Nothing special | The guard checked the edit and found no difference, or the edit did not touch a function |
| `LegacyGuard behavior difference [LG-1] …` followed by a "before" and "after" example | The edit changed what a function returns. Claude gets the example and revises its code |
| A permission prompt labelled LegacyGuard | The edit would break an API field, a database column or a test. You decide. At most three per session |
| An edit refused | The file is on your "never edit" list |

For the example request above you should see a line like:

> parse_int_list(range_string='5-8')  before [5, 6, 7, 8]  after [5, 6, 7]

## 6. Read the result

Inside Claude:

```
/legacyguard:status
```

The report: what you asked, what broke, what fixed it, and what was not checked.

```
/legacyguard:map
```

A map of what changed and what depends on it. Open the file it names in a browser.

Both are also saved in your project under `.legacyguard/reports/`.

## Good to know

**Several projects in one folder.** If you start Claude in a folder that only holds projects, the guard starts in each project inside it (up to five) and tells you which.

**Your git status stays clean.** Everything the guard writes goes in `.legacyguard/`, which git ignores. To share the settings with your team: `git add -f .legacyguard/config.yaml`.

**Protect a file.** Add it to `frozen:` in `.legacyguard/config.yaml`, for example `frozen: [legacy/ledger_v1.py]`. Claude can no longer edit it.

**Accept a change the guard flagged.** `/legacyguard:waive LG-1 "reason"`

**Turn a caught break into a permanent test.** `/legacyguard:pin LG-1`

**Switch the guard off in one project.** Add `enabled: false` to `.legacyguard/config.yaml`.

## Use it on pull requests (GitHub Actions)

The same checks can run on every pull request, whoever or whatever wrote the change. Add a workflow like this to
your project:

```yaml
name: legacyguard
on: pull_request
jobs:
  guard:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0              # the guard needs the base commit
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: pip install -r requirements.txt   # your project's own dependencies
      - uses: sumit-singh-18/LegacyGuard@main
        with:
          base: origin/${{ github.base_ref }}
          fail-on: difference         # or: any (also contract and test changes), none (report only)
```

The job summary lists what behaves differently, with the input and both results, and each one is marked on the
changed line. To accept an intended difference, run `/legacyguard:waive` locally and commit
`.legacyguard/waivers.json` (`git add -f`). Locally: `python legacyguard/scripts/lg_ci.py --base main`.

For TypeScript and JavaScript, add these steps before LegacyGuard's: it needs Node 22.18 or later and the project's
installed packages. Without them the functions concerned are reported as "could not be checked" and the job does not fail.
Workspace packages that are used through their build output need `npm run build` as well. The old code runs on such output only
when nothing it was built from has changed; otherwise the function is reported as "could not be checked".

```yaml
      - uses: actions/setup-node@v4
        with:
          node-version: "24"
      - run: npm ci                   # or your package manager's install
```

Old and new code both run with the packages installed for the new code, and with the same generated files that git ignores (data,
TypeScript written by a generator), so what a package upgrade or a changed input of a generator changes is not compared. Code that only
a bundler or a browser can load is reported as "could not be checked".

## Update

```bash
claude plugin marketplace update turnback-lab
```

```bash
claude plugin update legacyguard@turnback-lab
```

Then restart Claude.

## Remove

```bash
claude plugin uninstall legacyguard@turnback-lab
```

```bash
claude plugin marketplace remove turnback-lab
```

## How well it works (measured on real bugs)

Real bugs from [BugsInPy](https://github.com/soarsmu/BugsInPy) were put back into their fixed code, and the guard
was asked whether the code still behaves the same ([write-up](docs/validation/2026-11-run4.md)). The headline is
**held-out set 2**: nine bugs in ansible, fastapi and scrapy, chosen before the run and never tuned on.

| Held-out set 2 (9 bugs, not tuned on) | Could not check | Caught |
|---|---|---|
| Without the regression test the fix added (the realistic case) | **8 of 9** | **1 of 9** |
| With that test present | 7 of 9 | 2 of 9 |
| False alarms | not measured in this run | |

So on code it had never seen, the guard could not check most of the bugs. The most common reasons were
conditions that depend on an object's state and functions whose arguments it could not build. It reports these
cases as "not checked", with the reason, instead of reporting "no difference". On the earlier held-out set (tornado, black,
httpie, cookiecutter, luigi) it caught 2 of 10, with 7 of 10 not checked. That set shaped the last round of work
indirectly, so it is weaker evidence. On the nine bugs it was built against (youtube-dl, tqdm, thefuck) it catches 8
of the 9 and could not check 1 (thefuck-1, a regression from the 6.8d frozen pid that is still being looked at), but
that number reflects tuning and does not predict unseen code. These numbers come from small samples.

On 27 fresh bugs from 15 Python libraries (fixed in July 2026 or later, rules set before the run, harnesses written by a
script and not by Claude) it was much weaker: it flagged 7, of which 4 showed the actual bug and 1 was a false alarm, said
"no difference" on 6, and reported 14 as not checked. The false alarm is fixed since
([results](docs/validation/2026-12-16-mined-results.md)).

## What it does not do

- **Python first.** TypeScript and JavaScript functions, methods and their callers are checked too (Node 22.18 or later), and the project's own `node:test`, vitest and jest tests that load an edited file are run before and after the edit. Routes and JSX are not checked. On the two latest real TypeScript projects it had not been tuned on, the check found 33 of 57 and 31 of 58 commits that changed behaviour, missed 13 and 10, and reported 11 and 17 as not checked ([first](docs/validation/2026-12-24-m5-holdout3-express-validator.md), [second](docs/validation/2026-12-28-m5-holdout4-htmlparser2.md)); 8 and 10 of those found were noticed through a side effect, not the main change. **It also reports harmless changes to private fields:** on 25 of 222 edited functions (11%) in the second project. It works by running the project's own tests on old and new code, so a project with few tests gets less. Two earlier projects, measured before that was built, gave 9 of 20 and 4 of 26 ([tinycolor](docs/validation/2026-12-16-m5-holdout-tinycolor.md), [class-validator](docs/validation/2026-12-23-m5-holdout2-class-validator.md)). Other languages are not checked.
- **"Checked" is not a proof.** It means old and new code gave the same results on the inputs tried, and at least one input ran the changed lines.
- **Some code cannot be run.** Functions that need a database, the network or a logged-in user are reported as "not checked", with the reason.
- **It compares results and in-memory changes, not outside effects.** A change to a list or object the function was given is compared. Writes to a database or a file are blocked and not compared.
- **Claude can out-test it on small functions.** In a session where Claude is allowed to run code, Claude's own comparison can cover more cases. The guard's value is that it always runs, does not depend on Claude deciding to check, and works where Claude cannot run code.

## If something goes wrong

| Message | What to do |
| --- | --- |
| `Unknown command: /legacyguard:status` | The guard is not installed, or Claude was not restarted after installing. Run `claude plugin list` |
| `Cannot add marketplace …: its source doesn't match…` | A copy from another place is installed. Run the two "Remove" commands, then the two "Install" commands |
| You installed before this project moved to turnback-lab | Run `claude plugin uninstall legacyguard@legacyguard` and `claude plugin marketplace remove legacyguard`, then the two "Install" commands |
| `LegacyGuard needs Python 3.10 or newer…` | Install Python 3.12 from python.org, then start Claude again |
| `LegacyGuard could not install its dependencies…` | Check your internet connection and start Claude again |
| "not set up here" from `/legacyguard:status` | The folder is not a git repository with Python code in it (at least three Python files). Start Claude inside your project, or run `git init` and commit your files first |

## Prefer a zip?

On this repository's GitHub page choose Code, then Download ZIP, and unzip it. Open a terminal, type `sh ` with a space after it, drag `install.sh` from the unzipped folder into the window and press Enter. It ends with "LegacyGuard is installed".

## Team

Built by turnback-lab for the University of Southern Mississippi Hatchathon 2026 (Legacy Tech track).

## Licence

MIT. See [LICENSE](LICENSE).
