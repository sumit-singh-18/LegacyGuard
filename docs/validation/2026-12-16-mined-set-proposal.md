# Mined Python set: list for review (2026-12-16)

**Update: run on 2026-12-16, see [the results](2026-12-16-mined-results.md). The claim below that no project was used before is wrong for
humanize.** Status when written: **a proposal. Nothing is cloned, installed or run, and LegacyGuard has not seen any of these bugs.** It is the
second, cleaner set of decision D1 (b) in the [M4b plan](../research/2026-12-12-m4b-plan.md). It will be reported apart and is never a gate number.

28 real bug fixes from 15 projects. No project is in BugsInPy or has been used to validate the guard before. Every fix
is dated July 2026 or later, so a model is less likely to have seen it in training.

## How they were chosen

`tools/mine_fixes.py` read commits through the GitHub API, newest first, in 18 pure-Python projects that Claude named.
It stopped at 6 candidates per project. A commit was a candidate when:

1. its message says it fixes something, and its title is not about docs, typing or CI;
2. it adds lines to a test file;
3. it modifies one or two source files, at most 40 lines in all, and has one parent.

Claude then read the source diffs dated July 2026 or later, newest first, up to 4 per project, and took at most two per project that also

4. change a function that exists before and after (checked by script from both versions of each file);
5. can be reached by a call in memory that both versions accept, with no compiled extra package;
6. change a result, not only speed.

Whether LegacyGuard would find the bug was not considered.

## The list

| # | Project | Fix | Date | What was wrong | Changed functions |
|---|---|---|---|---|---|
| 1 | marshmallow | [5761beab3](https://github.com/marshmallow-code/marshmallow/commit/5761beab3985d654d712f9326e08bfb2e2ec9c4c) | 2026-10-19 | a plucked field with an empty `data_key` used the wrong key | `Pluck._field_data_key` |
| 2 | marshmallow | [902f99c41](https://github.com/marshmallow-code/marshmallow/commit/902f99c4151d1f0c4c3b8e8dfbafc7b6a76aeaa6) | 2026-08-08 | a URL with a `#fragment` right after the host was rejected | `URL.RegexMemoizer._regex_generator` |
| 3 | werkzeug | [884437aef](https://github.com/pallets/werkzeug/commit/884437aef93e543ebaff3b9cdbe857ee47e7e00c) | 2026-07-29 | an internal link was built as an external URL without subdomain or host matching | `MapAdapter.build` |
| 4 | click | [7e2545f4d](https://github.com/pallets/click/commit/7e2545f4d99bf0233020e6e1c04d2f4e2f46b259) | 2026-11-19 | two option names that normalize to the same text: one became unreachable, now `TypeError` | `Command.parse_args` |
| 5 | click | [c53d3732b](https://github.com/pallets/click/commit/c53d3732b98c764932e146c007146ad402acb229) | 2026-10-06 | help text for an empty or list `envvar` | `Option.get_error_hint`, `Option.get_help_extra` |
| 6 | wtforms | [467eb9ad6](https://github.com/pallets-eco/wtforms/commit/467eb9ad6a94de5027d1553e0f91071305832446) | 2026-11-01 | lazy labels in dict choices read as option groups | `SelectFieldBase._is_shorthand_dict` |
| 7 | wtforms | [153f171f6](https://github.com/pallets-eco/wtforms/commit/153f171f600a715f7a64a32138cbd9945e14915d) | 2026-11-01 | nested list entries got the old index after renumbering | `FieldList.__init__`, `FieldList._add_entry` |
| 8 | sqlparse | [bb3c50a52](https://github.com/andialbrecht/sqlparse/commit/bb3c50a52dc2f267c786f0d99c27b25519f9331f) | 2026-10-20 | `$` not escaped in PHP output (security fix) | `OutputPHPFilter._process` |
| 9 | sqlparse | [f66d12c24](https://github.com/andialbrecht/sqlparse/commit/f66d12c245412f28c58f045b646eb53c0e691b8b) | 2026-07-25 | the real name of `a.b.c` was the middle part | `NameAliasMixin.get_real_name` |
| 10 | packaging | [cf2cdf099](https://github.com/pypa/packaging/commit/cf2cdf099375f7e208168cd2d8880699aeef0583) | 2026-11-19 | free-threaded build missed when a generic ABI comes first | `_is_threaded_cpython` |
| 11 | packaging | [5a7d3386d](https://github.com/pypa/packaging/commit/5a7d3386d2777180a381eb947f21293124ce8df5) | 2026-11-13 | `===x, >= 1` not parsed as two specifiers | `_try_parse_specifier_set` |
| 12 | tomlkit | [cb9cb4c4a](https://github.com/python-poetry/tomlkit/commit/cb9cb4c4a434463891592479e1c01cabe5d68e06) | 2026-12-04 | a `str` subclass written through its own `__str__` | `escape_string` |
| 13 | tomlkit | [ce90030aa](https://github.com/python-poetry/tomlkit/commit/ce90030aad6f76495469a308547111dd3e5c770e) | 2026-12-04 | invalid UTF-8 bytes accepted, now `UnicodeDecodeError` | `Parser.__init__` |
| 14 | babel | [fcead2cc4](https://github.com/python-babel/babel/commit/fcead2cc43a5a07027259abedc469cdd94c651e8) | 2026-11-24 | plural form picked before rounding | `_get_compact_format` |
| 15 | babel | [19e8571f8](https://github.com/python-babel/babel/commit/19e8571f82a27491486d62ab50fcfadfcfc73201) | 2026-11-24 | crash when no compendium is given | `MergeCatalog.finalize_options` |
| 16 | icalendar | [a8aaee0fb](https://github.com/collective/icalendar/commit/a8aaee0fbe7f13b076839212aefa5d601da1515d) | 2026-11-23 | a zero-length period accepted, now `ValueError` | `vPeriod.__init__`, `vPeriod.from_xcal` |
| 17 | icalendar | [2eb6c1d9a](https://github.com/collective/icalendar/commit/2eb6c1d9afeec9ba53338cda730f0ac00fe18e99) | 2026-11-14 | characters not allowed in XML kept in the output | `_to_valid_xml_string`, `vCalAddress.to_xcal` |
| 18 | networkx | [2fbfa1447](https://github.com/networkx/networkx/commit/2fbfa1447c2780e80d357df01e5c940186356a05) | 2026-12-01 | a non-chordal graph gave cliques instead of an error | `chordal_graph_cliques` |
| 19 | networkx | [6855cd586](https://github.com/networkx/networkx/commit/6855cd586982cc2e4710b8eb87251ccf56674bf1) | 2026-11-12 | edge direction dropped from graph hashes | `_neighborhood_aggregate_directed`, `weisfeiler_lehman_graph_hash`, `weisfeiler_lehman_subgraph_hashes` |
| 20 | cattrs | [5bf7c9729](https://github.com/python-attrs/cattrs/commit/5bf7c972939248b8e48c9f750fbfd982e5c5b1f9) | 2026-09-14 | quotes in a type name gave `SyntaxError` | `make_hetero_tuple_structure_fn` |
| 21 | cattrs | [f2e42f3c6](https://github.com/python-attrs/cattrs/commit/f2e42f3c69dabd48dd1a5b8fb1aad9c1d39c339a) | 2026-08-09 | quotes in a TypedDict key broke the generated code | `make_dict_unstructure_fn`, `make_dict_structure_fn` |
| 22 | humanize | [318888db3](https://github.com/python-humanize/humanize/commit/318888db38ac12e5aaf3144546a11b8ebe60555d) | 2026-11-12 | `OverflowError` for far-future dates | `_abs_timedelta` |
| 23 | humanize | [392aef707](https://github.com/python-humanize/humanize/commit/392aef707c0e74341ab4a51420984e9ea6b566c5) | 2026-09-16 | years cut down instead of rounded | `naturaldelta` |
| 24 | markdown | [6c359afeb](https://github.com/Python-Markdown/markdown/commit/6c359afebabad18c6c4cc54b92f3c9787f2b19cc) | 2026-11-27 | boolean code-block attributes written wrongly | `FencedBlockPreprocessor.run` |
| 25 | markdown | [2c96e36ba](https://github.com/Python-Markdown/markdown/commit/2c96e36ba4750cf18583d62e2fcecff49e077419) | 2026-11-17 | crash on a heading attribute with no value | `TocTreeprocessor.run` |
| 26 | isort | [940b5ae13](https://github.com/PyCQA/isort/commit/940b5ae134f031691c0e1b830439a27d4fde614d) | 2026-11-15 | section headings ignored `comment_prefix` | `sorted_imports`, `Config.section_comments`, `Config.section_comments_end` |
| 27 | isort | [8f7d3268b](https://github.com/PyCQA/isort/commit/8f7d3268b17be7817938fe7f60df4bf43459edb2) | 2026-11-15 | `import x; # comment` skipped | `skip_line`, `file_contents` |
| 28 | apispec | [e916ed417](https://github.com/marshmallow-code/apispec/commit/e916ed4179c9376ab10f7b3d5d69cd2eba511c0b) | 2026-10-03 | choices from two validators not combined | `FieldConverterMixin.field2choices` |

Full hashes, files and tests: `tools/validation/mined-proposal.json`. The version before each fix is its parent commit.

## What approval would cover

- **Clone** these 15 repositories into `~/lg-validation` (about 185 MB by GitHub's size figures; networkx is about 96 MB of that).
- **Install** their few dependencies and pytest from PyPI into separate Python 3.12 environments there: markupsafe, python-dateutil,
  tzdata, attrs, typing-extensions, marshmallow, packaging, mypy-extensions.
- **Babel only:** its source needs locale data that is not in the repository. Its build script downloads it from the
  Unicode project. Without that, drop row 14 (row 15 may not need it).
- **Run** each fix's own tests on both versions to confirm the bug is real. Like any test run, that executes the
  projects' code outside the guard's sandbox. Then run LegacyGuard on each bug, without the fix's tests.

Before the guard runs, the final set and the scoring rules are committed, as for the tinycolor run. A case whose tests do
not fail before the fix and pass after it is removed and listed.

## Weak points

- Claude named the projects, so they are not a random sample. All are libraries; none is a web backend.
- Claude read the diffs to choose, as for held-out set 3, so the set is clean of tuning but not blind.
- Small, tested fixes are easier to check than typical edits. The result will not speak for large changes.
- "Reached by a call in memory" was judged from the diff; nothing was run. Rows 2, 8, 15, 20 and 21 are the least certain:
  2 changes a regex builder, 8 is a generator, 15 shows only in an attribute, and 20 and 21 return generated functions.

## Left out

- **No fix in the window:** jinja (newest candidate December 2024).
- **parso 512e78c1a:** changes only on Python 3.15. **pint:** needs Python 3.13 or later.
- **Speed only:** markdown 182bde121 and 3d2c99c92, icalendar d13fe01d8.
- **No existing function changed:** icalendar d7b4ec408 (new property), sqlparse a194d3187 (a keyword table).
- **Needs the machine or files:** packaging 17517100c (asks the operating system).
- **Needs extra packages:** networkx a9e038d3c (matplotlib) and 892de25b3 (numpy), cattrs 354a1419f (msgspec).
- **No steady result to compare:** cattrs bc34a466a (set order), packaging f91ea7931 (shows only if the argument changes later).
- Werkzeug and apispec had one fix each in the window. Candidates past a project's second pick were not judged.
