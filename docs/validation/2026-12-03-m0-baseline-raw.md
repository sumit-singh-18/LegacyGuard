# LegacyGuard validation

Manifest: `/Users/sumit/Documents/LegacyGuard/repo/tools/validation/manifest.yaml, /Users/sumit/Documents/LegacyGuard/repo/tools/validation/holdout.yaml, /Users/sumit/Documents/LegacyGuard/repo/tools/validation/holdout2.yaml`

## Metrics

Bug cases run twice: **without the fix commit's own tests** (the headline: a synthetic base commit whose test files are the buggy commit's, so neither side has the regression test the fix added) and with them (the fixed commit as the base). Change cases run once and count in both columns.

| Metric | **without fix tests (headline)** | with fix tests |
|---|---|---|
| Detection rate | 85.7% (12 of 14) | 86.7% (13 of 15) |
| Detection rate, held-out set (publish) | 75.0% (3 of 4; 6 unchecked) | 50.0% (2 of 4; 6 unchecked) |
| Detection rate, held-out set 2 (publish) | 100.0% (1 of 1; 8 unchecked) | 100.0% (2 of 2; 7 unchecked) |
| Detection rate, tuning set | 88.9% (8 of 9; 0 unchecked) | 100.0% (9 of 9; 0 unchecked) |
| False-alarm rate | n/a (0 of 0) | n/a (0 of 0) |
| Checked / unchecked / errors | 14 / 14 / 0 | 15 / 13 / 0 |
| Untested share | 71.7% (81 of 113) | 71.7% (81 of 113) |
| Mutation score | 65.2% (15 of 23) | 73.3% (11 of 15) |
| Time per case (median / p95 s) | 2.147 / 9.956 | 1.751 / 9.9 |
| Detected cases by input source | edit 8, generated 6 (cases with a differing input from each source); counting only inputs that do not repeat a tests/examples call: tests/examples only 0, also other sources 0, other sources only 12 | carved 2, edit 9, examples 8, generated 5 (cases with a differing input from each source); counting only inputs that do not repeat a tests/examples call: tests/examples only 1, also other sources 7, other sources only 5 |
| Control (not counted) | pysnooper-3: unchecked (expected unchecked) | pysnooper-3: unchecked (expected unchecked) |

### Without fix tests (headline)

```
Cases: 28 (14 checked, 14 unchecked, 0 errors; 12 matched the expectation)
Detection rate: 85.7% (12 of 14 checked cases expected to be detected)
False-alarm rate: n/a (0 of 0 checked change cases expected quiet)
Untested share: 71.7% (81 of 113 functions)
Mutation score: 65.2% (15 of 23 planted bugs caught)
Time per case: median 2.147 s, p95 9.956 s
Unchecked (nothing compared, left out of the rates): tornado-5, tornado-14, black-19, httpie-3, cookiecutter-2, luigi-22, ansible-3, ansible-5, fastapi-2, fastapi-3, fastapi-4, scrapy-1, scrapy-2, scrapy-3 (of which 2 compared only on a placeholder self)
Only on a placeholder self (not counted as detections or quiet): different 1 (luigi-22), quiet 1 (ansible-3)
Untested as non-deterministic, by cause (functions): unclassified values 1
Inputs that differed in detected cases: edit 8, generated 6 (cases with a differing input from each source); counting only inputs that do not repeat a tests/examples call: tests/examples only 0, also other sources 0, other sources only 12
Tuning set: detection rate 88.9% (8 of 9 checked), 0 unchecked, 0 errors
Held-out set: detection rate 75.0% (3 of 4 checked), 6 unchecked, 0 errors (the number to publish)
Held-out set 2: detection rate 100.0% (1 of 1 checked), 8 unchecked, 0 errors (the number to publish)
Control (never counted in any rate): pysnooper-3: unchecked, expected unchecked (as expected)
```

### With fix tests

```
Cases: 28 (15 checked, 13 unchecked, 0 errors; 13 matched the expectation)
Detection rate: 86.7% (13 of 15 checked cases expected to be detected)
False-alarm rate: n/a (0 of 0 checked change cases expected quiet)
Untested share: 71.7% (81 of 113 functions)
Mutation score: 73.3% (11 of 15 planted bugs caught)
Time per case: median 1.751 s, p95 9.9 s
Unchecked (nothing compared, left out of the rates): tornado-5, tornado-14, black-19, httpie-3, cookiecutter-2, luigi-20, ansible-3, fastapi-2, fastapi-3, fastapi-4, scrapy-1, scrapy-2, scrapy-3 (of which 1 compared only on a placeholder self)
Only on a placeholder self (not counted as detections or quiet): different 0, quiet 1 (ansible-3)
Slowdowns (not counted as detections): youtube-dl-10
Untested as non-deterministic, by cause (functions): unclassified values 2
Inputs that differed in detected cases: carved 2, edit 9, examples 8, generated 5 (cases with a differing input from each source); counting only inputs that do not repeat a tests/examples call: tests/examples only 1, also other sources 7, other sources only 5
Tuning set: detection rate 100.0% (9 of 9 checked), 0 unchecked, 0 errors
Held-out set: detection rate 50.0% (2 of 4 checked), 6 unchecked, 0 errors (the number to publish)
Held-out set 2: detection rate 100.0% (2 of 2 checked), 7 unchecked, 0 errors (the number to publish)
Control (never counted in any rate): pysnooper-3: unchecked, expected unchecked (as expected)
```

Rates count only checked cases. A case is "unchecked" when no function in it was verified, slowdown, different or broken (nothing was really compared); it and errors are listed separately. Agreement is evidence on the inputs tried, not a proof.

The input shown per case is the counterexample listed first, which the guard picks from tests, then examples; "all" lists every source that produced a differing input; "independent" leaves out sources whose differing inputs only repeat a tests/examples call (the grid and Hypothesis reuse example values).

## Cases

| Case | Set | Kind | Fix tests | Expected | Verdict | Match | Input shown (sources) | Different | Verified | Untested | Mutants | Python | Seconds |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| youtube-dl-1 | tuning | bug | without | detected | detected | yes | edit: `_match_one(filter_part='x', dct={'x': False})` (all: edit; independent: edit) | 2 | 0 | 1 | - | 3.10.22 | 4.426 |
| youtube-dl-1 | tuning | bug | with | detected | detected | yes | carved: `_match_one(filter_part='is_live', dct={'is_live': False})` (all: carved, edit, examples; independent: carved, edit, examples) | 2 | 0 | 1 | - | 3.10.22 | 3.611 |
| youtube-dl-3 | tuning | bug | without | detected | detected | yes | edit: `unescapeHTML(s='&&#47;')` (all: edit; independent: edit) | 1 | 2 | 6 | - | 3.10.22 | 9.039 |
| youtube-dl-3 | tuning | bug | with | detected | detected | yes | examples: `unescapeHTML(s='&a&quot;')` (all: edit, examples; independent: edit, examples) | 1 | 2 | 6 | - | 3.10.22 | 8.686 |
| youtube-dl-5 | tuning | bug | without | detected | detected | yes | edit: `unified_timestamp(date_str='Mar 17, 2015 02:05 PM')` (all: edit; independent: edit) | 1 | 0 | 8 | - | 3.10.22 | 6.302 |
| youtube-dl-5 | tuning | bug | with | detected | detected | yes | examples: `unified_timestamp(date_str='May 16, 2016 11:15 PM')` (all: edit, examples; independent: edit, examples) | 1 | 0 | 8 | - | 3.10.22 | 6.342 |
| youtube-dl-10 | tuning | bug | without | detected | detected | yes | edit: `js_to_json(code='"{abc_def:\'1\\\'\\\\2\\\\\\\'3"4\'}')` (all: edit; independent: edit) | 1 | 0 | 7 | - | 3.10.22 | 6.838 |
| youtube-dl-10 | tuning | bug | with | detected | detected | yes | edit: `js_to_json(code='"{abc_def:\'1\\\'\\\\2\\\\\\\'3"4\'}')` (all: edit; independent: edit) | 1 | 0 | 7 | - | 3.10.22 | 18.408 |
| youtube-dl-11 | tuning | bug | without | detected | detected | yes | generated: `str_to_int(int_str=0)` (all: generated; independent: generated) | 1 | 0 | 8 | - | 3.10.22 | 8.441 |
| youtube-dl-11 | tuning | bug | with | detected | detected | yes | examples: `str_to_int(int_str=523)` (all: examples, generated; independent: examples, generated) | 1 | 0 | 8 | - | 3.10.22 | 8.024 |
| tqdm-4 | tuning | bug | without | detected | detected | yes | edit: `format_meter(n=0, total=None, elapsed=13, unit_scale=2)` (all: edit; independent: edit) | 1 | 0 | 4 | - | 3.10.22 | 2.273 |
| tqdm-4 | tuning | bug | with | detected | detected | yes | edit: `format_meter(n=0, total=None, elapsed=13, unit_scale=2)` (all: edit; independent: edit) | 1 | 0 | 4 | - | 3.10.22 | 2.374 |
| tqdm-9 | tuning | bug | without | detected | detected | yes | edit: `format_sizeof(num=99.95)` (all: edit, generated; independent: edit, generated) | 2 | 2 | 3 | - | 3.10.22 | 1.098 |
| tqdm-9 | tuning | bug | with | detected | detected | yes | carved: `format_sizeof(num=9999, suffix='')` (all: carved, edit, examples, generated; independent: carved, edit, examples, generated) | 3 | 1 | 3 | - | 3.10.22 | 1.118 |
| thefuck-1 | tuning | bug | without | detected | quiet | no | - | 0 | 1 | 0 | 4/8 | 3.10.22 | 2.255 |
| thefuck-1 | tuning | bug | with | detected | detected | yes | examples: `get_new_command(command=Command('pip un+install thefuck', 'ERROR: unknown command "un+install" - maybe you meant "uninstall"'))` (all: edit, examples; independent: edit, examples) | 1 | 0 | 0 | - | 3.10.22 | 1.89 |
| thefuck-7 | tuning | bug | without | detected | detected | yes | edit: `match(command=Command('  php -s', ''))` (all: edit; independent: edit) | 1 | 0 | 0 | - | 3.10.22 | 0.843 |
| thefuck-7 | tuning | bug | with | detected | detected | yes | examples: `match(command=Command('php -t pub -s 0.0.0.0:8080', ''))` (all: edit, examples; independent: edit, examples) | 1 | 0 | 0 | - | 3.10.22 | 0.861 |
| tornado-5 | holdout | bug | without | detected | unchecked | no | - | 0 | 0 | 4 | - | 3.10.22 | 1.95 |
| tornado-5 | holdout | bug | with | detected | unchecked | no | - | 0 | 0 | 4 | - | 3.10.22 | 1.91 |
| tornado-14 | holdout | bug | without | detected | unchecked | no | - | 0 | 0 | 1 | - | 3.10.22 | 1.082 |
| tornado-14 | holdout | bug | with | detected | unchecked | no | - | 0 | 0 | 1 | - | 3.10.22 | 1.096 |
| black-17 | holdout | bug | without | detected | detected | yes | generated: `decode_bytes(src=b'')` (all: edit, generated; independent: edit, generated) | 6 | 1 | 2 | - | 3.10.22 | 3.405 |
| black-17 | holdout | bug | with | detected | detected | yes | generated: `decode_bytes(src=b'')` (all: edit, generated; independent: edit, generated) | 6 | 1 | 2 | - | 3.10.22 | 3.307 |
| black-19 | holdout | bug | without | detected | unchecked | no | - | 0 | 0 | 3 | - | 3.10.22 | 1.182 |
| black-19 | holdout | bug | with | detected | unchecked | no | - | 0 | 0 | 3 | - | 3.10.22 | 1.164 |
| httpie-5 | holdout | bug | without | detected | detected | yes | generated: `__init__()` (all: generated; independent: generated) | 1 | 0 | 1 | - | 3.10.22 | 0.539 |
| httpie-5 | holdout | bug | with | detected | detected | yes | generated: `__init__()` (all: generated; independent: generated) | 1 | 0 | 1 | - | 3.10.22 | 0.52 |
| httpie-3 | holdout | bug | without | detected | unchecked | no | - | 0 | 0 | 3 | - | 3.10.22 | 1.509 |
| httpie-3 | holdout | bug | with | detected | unchecked | no | - | 0 | 0 | 3 | - | 3.10.22 | 1.111 |
| cookiecutter-2 | holdout | bug | without | detected | unchecked | no | - | 0 | 0 | 4 | - | 3.10.22 | 1.975 |
| cookiecutter-2 | holdout | bug | with | detected | unchecked | no | - | 0 | 0 | 4 | - | 3.10.22 | 1.344 |
| luigi-20 | holdout | bug | without | detected | detected | yes | generated: `_handle_next_task()` (all: generated; independent: generated) | 1 | 0 | 6 | - | 3.10.22 | 9.956 |
| luigi-20 | holdout | bug | with | detected | unchecked | no | - | 0 | 0 | 7 | - | 3.10.22 | 9.9 |
| luigi-33 | holdout | bug | without | detected | quiet | no | - | 0 | 2 | 2 | 0/1 | 3.10.22 | 1.723 |
| luigi-33 | holdout | bug | with | detected | quiet | no | - | 0 | 2 | 2 | 0/1 | 3.10.22 | 1.397 |
| luigi-22 | holdout | bug | without | detected | unchecked | no | - | 0 | 0 | 0 | - | 3.10.22 | 1.178 |
| luigi-22 | holdout | bug | with | detected | quiet | no | - | 0 | 0 | 0 | - | 3.10.22 | 1.145 |
| pysnooper-3 | control | bug | without | unchecked | unchecked | yes | - | 0 | 0 | 2 | - | 3.10.22 | 0.58 |
| pysnooper-3 | control | bug | with | unchecked | unchecked | yes | - | 0 | 0 | 2 | - | 3.10.22 | 0.53 |
| ansible-2 | holdout2 | bug | without | detected | detected | yes | generated: `__gt__(other='b')` (all: generated; independent: generated) | 1 | 3 | 0 | 6/6 | 3.10.22 | 6.673 |
| ansible-2 | holdout2 | bug | with | detected | detected | yes | generated: `__gt__(other='b')` (all: generated; independent: generated) | 1 | 3 | 0 | 6/6 | 3.10.22 | 5.85 |
| ansible-3 | holdout2 | bug | without | detected | unchecked | no | - | 0 | 1 | 0 | 5/8 | 3.10.22 | 4.889 |
| ansible-3 | holdout2 | bug | with | detected | unchecked | no | - | 0 | 1 | 0 | 5/8 | 3.10.22 | 4.948 |
| ansible-5 | holdout2 | bug | without | detected | unchecked | no | - | 0 | 0 | 4 | - | 3.10.22 | 10.701 |
| ansible-5 | holdout2 | bug | with | detected | detected | yes | examples: `check_required_arguments(argument_spec={'foo': {'required': True}, 'bar': {'required': True}, 'tomato': {'irrelevant': 72}}, module_parameters={'apples': 'woohoo'})` (all: examples; independent: examples) | 1 | 0 | 3 | - | 3.10.22 | 9.881 |
| fastapi-2 | holdout2 | bug | without | detected | unchecked | no | - | 0 | 0 | 3 | - | 3.10.22 | 4.113 |
| fastapi-2 | holdout2 | bug | with | detected | unchecked | no | - | 0 | 0 | 3 | - | 3.10.22 | 1.612 |
| fastapi-3 | holdout2 | bug | without | detected | unchecked | no | - | 0 | 0 | 3 | - | 3.10.22 | 1.588 |
| fastapi-3 | holdout2 | bug | with | detected | unchecked | no | - | 0 | 0 | 3 | - | 3.10.22 | 1.527 |
| fastapi-4 | holdout2 | bug | without | detected | unchecked | no | - | 0 | 0 | 4 | - | 3.10.22 | 3.478 |
| fastapi-4 | holdout2 | bug | with | detected | unchecked | no | - | 0 | 0 | 4 | - | 3.10.22 | 1.327 |
| scrapy-1 | holdout2 | bug | without | detected | unchecked | no | - | 0 | 0 | 2 | - | 3.10.22 | 1.943 |
| scrapy-1 | holdout2 | bug | with | detected | unchecked | no | - | 0 | 0 | 2 | - | 3.10.22 | 1.578 |
| scrapy-2 | holdout2 | bug | without | detected | unchecked | no | - | 0 | 0 | 1 | - | 3.10.22 | 1.208 |
| scrapy-2 | holdout2 | bug | with | detected | unchecked | no | - | 0 | 0 | 1 | - | 3.10.22 | 1.193 |
| scrapy-3 | holdout2 | bug | without | detected | unchecked | no | - | 0 | 0 | 1 | - | 3.10.22 | 2.04 |
| scrapy-3 | holdout2 | bug | with | detected | unchecked | no | - | 0 | 0 | 1 | - | 3.10.22 | 2.038 |

### youtube-dl-1 (without fix tests)

- Synthetic base `3b8a09929ab8`; test files put back to the buggy version: `test/test_utils.py`
- Counterexample shown first (edit): `_match_one(filter_part='x', dct={'x': False})` in `youtube_dl/utils.py::_match_one`; sources of all differing inputs: edit (independent: edit)
- Different: `youtube_dl/utils.py::_match_one`: `_match_one(filter_part='x', dct={'x': False})` before `False` after `True`
- Different: `youtube_dl/utils.py::match_str` (not edited; it calls _match_one, edited in `youtube_dl/utils.py`): `match_str(filter_str='x', dct={'x': False})` before `False` after `True`
- Untested: `youtube_dl/utils.py::match_filter_func`: none of the 215 inputs tried reached the changed lines of _match_one, so the edit itself was not exercised (reached 0 of 1 changed statements)

### youtube-dl-1 (with fix tests)

- Counterexample shown first (carved): `_match_one(filter_part='is_live', dct={'is_live': False})` in `youtube_dl/utils.py::_match_one`; sources of all differing inputs: carved, edit, examples (independent: carved, edit, examples)
- Different: `youtube_dl/utils.py::_match_one`: `_match_one(filter_part='is_live', dct={'is_live': False})` before `False` after `True`
- Different: `youtube_dl/utils.py::match_str` (not edited; it calls _match_one, edited in `youtube_dl/utils.py`): `match_str(filter_str='is_live', dct={'is_live': False})` before `False` after `True`
- Untested: `youtube_dl/utils.py::match_filter_func`: none of the 215 inputs tried reached the changed lines of _match_one, so the edit itself was not exercised (reached 0 of 1 changed statements)

### youtube-dl-3 (without fix tests)

- Synthetic base `f33c0e63c3af`; test files put back to the buggy version: `test/test_utils.py`
- Counterexample shown first (edit): `unescapeHTML(s='&&#47;')` in `youtube_dl/utils.py::unescapeHTML`; sources of all differing inputs: edit (independent: edit)
- Different: `youtube_dl/utils.py::unescapeHTML`: `unescapeHTML(s='&&#47;')` before `'&/'` after `'&&#47;'`
- Untested: `youtube_dl/extractor/aenetworks.py::HistoryTopicIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/atvat.py::ATVAtIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/baidu.py::BaiduVideoIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/bbc.py::BBCIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/bild.py::BildIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/brightcove.py::BrightcoveLegacyIE._extract_brightcove_urls`: none of the 77 inputs tried reached the changed lines of unescapeHTML, so the edit itself was not exercised (reached 0 of 1 changed statements)

### youtube-dl-3 (with fix tests)

- Counterexample shown first (examples): `unescapeHTML(s='&a&quot;')` in `youtube_dl/utils.py::unescapeHTML`; sources of all differing inputs: edit, examples (independent: edit, examples)
- Different: `youtube_dl/utils.py::unescapeHTML`: `unescapeHTML(s='&a&quot;')` before `'&a"'` after `'&a&quot;'`
- Untested: `youtube_dl/extractor/aenetworks.py::HistoryTopicIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/atvat.py::ATVAtIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/baidu.py::BaiduVideoIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/bbc.py::BBCIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/bild.py::BildIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/brightcove.py::BrightcoveLegacyIE._extract_brightcove_urls`: none of the 77 inputs tried reached the changed lines of unescapeHTML, so the edit itself was not exercised (reached 0 of 1 changed statements)

### youtube-dl-5 (without fix tests)

- Synthetic base `94d61eac861b`; test files put back to the buggy version: `test/test_utils.py`
- Counterexample shown first (edit): `unified_timestamp(date_str='Mar 17, 2015 02:05 PM')` in `youtube_dl/utils.py::unified_timestamp`; sources of all differing inputs: edit (independent: edit)
- Different: `youtube_dl/utils.py::unified_timestamp`: `unified_timestamp(date_str='Mar 17, 2015 02:05 PM')` before `1426601100` after `raises AttributeError: 'tuple' object has no attribute 'timetuple'`
- Untested: `youtube_dl/extractor/flipagram.py::FlipagramIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/polskieradio.py::PolskieRadioIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/common.py::InfoExtractor._json_ld`: none of the 32 inputs tried reached the changed lines of unified_timestamp, so the edit itself was not exercised (reached 0 of 3 changed statements)
- Untested: `youtube_dl/extractor/theplatform.py::ThePlatformIE._extract_mvpd_auth`: no input ran to completion
- Untested: `youtube_dl/extractor/common.py::InfoExtractor._search_json_ld`: no input ran to completion
- Untested: `youtube_dl/extractor/aenetworks.py::AENetworksIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/nationalgeographic.py::NationalGeographicIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/syfy.py::SyfyIE._real_extract`: no input ran to completion

### youtube-dl-5 (with fix tests)

- Counterexample shown first (examples): `unified_timestamp(date_str='May 16, 2016 11:15 PM')` in `youtube_dl/utils.py::unified_timestamp`; sources of all differing inputs: edit, examples (independent: edit, examples)
- Different: `youtube_dl/utils.py::unified_timestamp`: `unified_timestamp(date_str='May 16, 2016 11:15 PM')` before `1463440500` after `raises AttributeError: 'tuple' object has no attribute 'timetuple'`
- Untested: `youtube_dl/extractor/flipagram.py::FlipagramIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/polskieradio.py::PolskieRadioIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/common.py::InfoExtractor._json_ld`: none of the 32 inputs tried reached the changed lines of unified_timestamp, so the edit itself was not exercised (reached 0 of 3 changed statements)
- Untested: `youtube_dl/extractor/theplatform.py::ThePlatformIE._extract_mvpd_auth`: no input ran to completion
- Untested: `youtube_dl/extractor/common.py::InfoExtractor._search_json_ld`: no input ran to completion
- Untested: `youtube_dl/extractor/aenetworks.py::AENetworksIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/nationalgeographic.py::NationalGeographicIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/syfy.py::SyfyIE._real_extract`: no input ran to completion

### youtube-dl-10 (without fix tests)

- Synthetic base `458c62e5f77a`; test files put back to the buggy version: `test/test_utils.py`
- Counterexample shown first (edit): `js_to_json(code='"{abc_def:\'1\\\'\\\\2\\\\\\\'3"4\'}')` in `youtube_dl/utils.py::js_to_json`; sources of all differing inputs: edit (independent: edit)
- Different: `youtube_dl/utils.py::js_to_json`: `js_to_json(code='"{abc_def:\'1\\\'\\\\2\\\\\\\'3"4\'}')` before `'"{abc_def:\'1\\\'\\\\2\\\\\\\'3"4\'}'` after `'"{"abc_def":"1\'\\\\2\\\\\'3\\"4"}'`
- Untested: `youtube_dl/extractor/krasview.py::KrasViewIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/muenchentv.py::MuenchenTVIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/patreon.py::PatreonIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/pornhd.py::PornHdIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/sbs.py::SBSIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/srmediathek.py::SRMediathekIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/tass.py::TassIE._real_extract`: no input ran to completion

### youtube-dl-10 (with fix tests)

- Counterexample shown first (edit): `js_to_json(code='"{abc_def:\'1\\\'\\\\2\\\\\\\'3"4\'}')` in `youtube_dl/utils.py::js_to_json`; sources of all differing inputs: edit (independent: edit)
- Different: `youtube_dl/utils.py::js_to_json`: `js_to_json(code='"{abc_def:\'1\\\'\\\\2\\\\\\\'3"4\'}')` before `'"{abc_def:\'1\\\'\\\\2\\\\\\\'3"4\'}'` after `'"{"abc_def":"1\'\\\\2\\\\\'3\\"4"}'`
- Slowdown (not counted as a detection): `youtube_dl/utils.py::js_to_json`: the new code ran past 5 s on js_to_json(code='"SAND Number: SAND 2013-7800P\\nPresenter: Tom Russo\\nHabanero Software Training - Xyce Software\\nXyce, Sandia\\u0027s"') while the old code finished in 0.001 s; this is a slowdown, not a proof of a wrong result
- Untested: `youtube_dl/extractor/krasview.py::KrasViewIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/muenchentv.py::MuenchenTVIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/patreon.py::PatreonIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/pornhd.py::PornHdIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/sbs.py::SBSIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/srmediathek.py::SRMediathekIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/tass.py::TassIE._real_extract`: no input ran to completion

### youtube-dl-11 (without fix tests)

- Synthetic base `febb443cf57b`; test files put back to the buggy version: `test/test_utils.py`
- Counterexample shown first (generated): `str_to_int(int_str=0)` in `youtube_dl/utils.py::str_to_int`; sources of all differing inputs: generated (independent: generated)
- Different: `youtube_dl/utils.py::str_to_int`: `str_to_int(int_str=0)` before `0` after `raises TypeError: expected string or bytes-like object`
- Untested: `youtube_dl/utils.py::parse_count`: inputs reached 1 of 2 changed statements of str_to_int; line 3523 never ran
- Untested: `youtube_dl/extractor/adobetv.py::AdobeTVIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/appleconnect.py::AppleConnectIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/camdemy.py::CamdemyIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/cloudy.py::CloudyIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/cracked.py::CrackedIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/drtuber.py::DrTuberIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/eporner.py::EpornerIE._real_extract`: no input ran to completion

### youtube-dl-11 (with fix tests)

- Counterexample shown first (examples): `str_to_int(int_str=523)` in `youtube_dl/utils.py::str_to_int`; sources of all differing inputs: examples, generated (independent: examples, generated)
- Different: `youtube_dl/utils.py::str_to_int`: `str_to_int(int_str=523)` before `523` after `raises TypeError: expected string or bytes-like object`
- Untested: `youtube_dl/utils.py::parse_count`: inputs reached 1 of 2 changed statements of str_to_int; line 3523 never ran
- Untested: `youtube_dl/extractor/adobetv.py::AdobeTVIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/appleconnect.py::AppleConnectIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/camdemy.py::CamdemyIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/cloudy.py::CloudyIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/cracked.py::CrackedIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/drtuber.py::DrTuberIE._real_extract`: no input ran to completion
- Untested: `youtube_dl/extractor/eporner.py::EpornerIE._real_extract`: no input ran to completion

### tqdm-4 (without fix tests)

- Synthetic base `12480b24c8a7`; test files put back to the buggy version: `tqdm/tests/tests_tqdm.py`
- Counterexample shown first (edit): `format_meter(n=0, total=None, elapsed=13, unit_scale=2)` in `tqdm/_tqdm.py::tqdm.format_meter`; sources of all differing inputs: edit (independent: edit)
- Different: `tqdm/_tqdm.py::tqdm.format_meter`: `format_meter(n=0, total=None, elapsed=13, unit_scale=2)` before `'0it [00:13, ?it/s]'` after `raises TypeError: unsupported operand type(s) for *=: 'NoneType' and 'int'`
- Untested: `tqdm/_tqdm.py::tqdm.__repr__`: none of the 4 inputs tried reached the changed lines of format_meter, so the edit itself was not exercised (reached 0 of 1 changed statements)
- Untested: `tqdm/_tqdm_gui.py::tqdm_gui.__iter__`: no input ran to completion; the instance was a placeholder (an instance made without calling its constructor (attributes from __init__: sp))
- Untested: `tqdm/_tqdm_gui.py::tqdm_gui.update`: no input ran to completion; the instance was a placeholder (an instance made without calling its constructor (attributes from __init__: sp))
- Untested: `tqdm/_tqdm.py::tqdm.display`: none of the 143 inputs tried reached the changed lines of format_meter, so the edit itself was not exercised (reached 0 of 1 changed statements)

### tqdm-4 (with fix tests)

- Counterexample shown first (edit): `format_meter(n=0, total=None, elapsed=13, unit_scale=2)` in `tqdm/_tqdm.py::tqdm.format_meter`; sources of all differing inputs: edit (independent: edit)
- Different: `tqdm/_tqdm.py::tqdm.format_meter`: `format_meter(n=0, total=None, elapsed=13, unit_scale=2)` before `'0it [00:13, ?it/s]'` after `raises TypeError: unsupported operand type(s) for *=: 'NoneType' and 'int'`
- Untested: `tqdm/_tqdm.py::tqdm.__repr__`: none of the 4 inputs tried reached the changed lines of format_meter, so the edit itself was not exercised (reached 0 of 1 changed statements)
- Untested: `tqdm/_tqdm_gui.py::tqdm_gui.__iter__`: no input ran to completion; the instance was a placeholder (an instance made without calling its constructor (attributes from __init__: sp))
- Untested: `tqdm/_tqdm_gui.py::tqdm_gui.update`: no input ran to completion; the instance was a placeholder (an instance made without calling its constructor (attributes from __init__: sp))
- Untested: `tqdm/_tqdm.py::tqdm.display`: none of the 143 inputs tried reached the changed lines of format_meter, so the edit itself was not exercised (reached 0 of 1 changed statements)

### tqdm-9 (without fix tests)

- Synthetic base `28369b73f340`; test files put back to the buggy version: `tqdm/tests/tests_tqdm.py`
- Counterexample shown first (edit): `format_sizeof(num=99.95)` in `tqdm/_tqdm.py::format_sizeof`; sources of all differing inputs: edit, generated (independent: edit, generated)
- Different: `tqdm/_tqdm.py::format_sizeof`: `format_sizeof(num=99.95)` before `'100'` after `'100.0'`
- Different: `tqdm/_tqdm.py::tqdm.__len__`: `__len__()` before `3` after `raises TypeError: object of type 'NoneType' has no len()`
- Untested: `tqdm/_tqdm.py::tqdm.__iter__`: none of the 4 inputs tried reached the changed lines of format_sizeof, so the edit itself was not exercised (reached 0 of 3 changed statements)
- Untested: `tqdm/_tqdm.py::tqdm.close`: none of the 4 inputs tried reached the changed lines of format_sizeof, so the edit itself was not exercised (reached 0 of 3 changed statements)
- Untested: `tqdm/_tqdm.py::tqdm.update`: none of the 171 inputs tried reached the changed lines of format_sizeof, so the edit itself was not exercised (reached 0 of 3 changed statements)

### tqdm-9 (with fix tests)

- Counterexample shown first (carved): `format_sizeof(num=9999, suffix='')` in `tqdm/_tqdm.py::format_sizeof`; sources of all differing inputs: carved, edit, examples, generated (independent: carved, edit, examples, generated)
- Different: `tqdm/_tqdm.py::format_sizeof`: `format_sizeof(num=9999, suffix='')` before `'10.0K'` after `'10.00K'`
- Different: `tqdm/_tqdm.py::tqdm.__len__`: `__len__()` before `3` after `raises TypeError: object of type 'NoneType' has no len()`
- Different: `tqdm/_tqdm.py::format_meter` (not edited; it calls format_sizeof, edited in `tqdm/_tqdm.py`): `format_meter(n=1, total=9999, elapsed=1, unit_scale=True)` before `'  0%\|          \| 1.00/10.0K [00:01<2:46:38, 1.00it/s]'` after `'  0%\|          \| 1.00/10.00K [00:01<2:46:38, 1.00it/s]'`
- Untested: `tqdm/_tqdm.py::tqdm.__iter__`: none of the 4 inputs tried reached the changed lines of format_sizeof, so the edit itself was not exercised (reached 0 of 3 changed statements)
- Untested: `tqdm/_tqdm.py::tqdm.close`: none of the 4 inputs tried reached the changed lines of format_sizeof, so the edit itself was not exercised (reached 0 of 3 changed statements)
- Untested: `tqdm/_tqdm.py::tqdm.update`: none of the 171 inputs tried reached the changed lines of format_sizeof, so the edit itself was not exercised (reached 0 of 3 changed statements)

### thefuck-1 (without fix tests)

- Synthetic base `0034ecf49d9b`; test files put back to the buggy version: `tests/rules/test_pip_unknown_command.py`

### thefuck-1 (with fix tests)

- Counterexample shown first (examples): `get_new_command(command=Command('pip un+install thefuck', 'ERROR: unknown command "un+install" - maybe you meant "uninstall"'))` in `thefuck/rules/pip_unknown_command.py::get_new_command`; sources of all differing inputs: edit, examples (independent: edit, examples)
- Different: `thefuck/rules/pip_unknown_command.py::get_new_command`: `get_new_command(command=Command('pip un+install thefuck', 'ERROR: unknown command "un+install" - maybe you meant "uninstall"'))` before `'pip uninstall thefuck'` after `raises IndexError: list index out of range`

### thefuck-7 (without fix tests)

- Synthetic base `973f294ae317`; test files put back to the buggy version: `tests/rules/test_php_s.py`
- Counterexample shown first (edit): `match(command=Command('  php -s', ''))` in `thefuck/rules/php_s.py::match`; sources of all differing inputs: edit (independent: edit)
- Different: `thefuck/rules/php_s.py::match`: `match(command=Command('  php -s', ''))` before `False` after `True`

### thefuck-7 (with fix tests)

- Counterexample shown first (examples): `match(command=Command('php -t pub -s 0.0.0.0:8080', ''))` in `thefuck/rules/php_s.py::match`; sources of all differing inputs: edit, examples (independent: edit, examples)
- Different: `thefuck/rules/php_s.py::match`: `match(command=Command('php -t pub -s 0.0.0.0:8080', ''))` before `True` after `False`

### tornado-5 (without fix tests)

- Direct call only: the project's own test for this bug cannot run on this Python, but the module the guard calls imports; the guard calls functions directly, so the case stands.
- Note: PeriodicCallback._update_next (state when the clock goes backwards); reached by PeriodicCallback(None, 10000), set _next_timeout, _update_next(998)
- Synthetic base `c532b4aca50d`; test files put back to the buggy version: `tornado/test/ioloop_test.py`
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `tornado/ioloop.py::PeriodicCallback._update_next`: no input ran to completion; line 1221 is under `if self._next_timeout <= current_time` (line 1220); the inputs reached line 1220 but `self._next_timeout <= current_time` was never true; no second pass: no input could be aimed at these conditions
- Untested: `tornado/ioloop.py::PeriodicCallback._schedule_next`: none of the 4 inputs tried reached the changed lines of _update_next, so the edit itself was not exercised (reached 0 of 1 changed statements)
- Untested: `tornado/ioloop.py::PeriodicCallback._run`: none of the 4 inputs tried reached the changed lines of _update_next, so the edit itself was not exercised (reached 0 of 1 changed statements)
- Untested: `tornado/ioloop.py::PeriodicCallback.start`: non-deterministic: old code disagreed with itself on 4 of 4 inputs: unclassified values in self (4)

### tornado-5 (with fix tests)

- Direct call only: the project's own test for this bug cannot run on this Python, but the module the guard calls imports; the guard calls functions directly, so the case stands.
- Note: PeriodicCallback._update_next (state when the clock goes backwards); reached by PeriodicCallback(None, 10000), set _next_timeout, _update_next(998)
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `tornado/ioloop.py::PeriodicCallback._update_next`: no input ran to completion; line 1221 is under `if self._next_timeout <= current_time` (line 1220); the inputs reached line 1220 but `self._next_timeout <= current_time` was never true; no second pass: no input could be aimed at these conditions
- Untested: `tornado/ioloop.py::PeriodicCallback._schedule_next`: none of the 4 inputs tried reached the changed lines of _update_next, so the edit itself was not exercised (reached 0 of 1 changed statements)
- Untested: `tornado/ioloop.py::PeriodicCallback._run`: none of the 4 inputs tried reached the changed lines of _update_next, so the edit itself was not exercised (reached 0 of 1 changed statements)
- Untested: `tornado/ioloop.py::PeriodicCallback.start`: non-deterministic: old code disagreed with itself on 4 of 4 inputs: unclassified values in self (4)

### tornado-14 (without fix tests)

- Note: IOLoop.initialize (make_current check inverted); reached by IOLoop(make_current=True)
- Synthetic base `6df3969f6307`; test files put back to the buggy version: `tornado/test/ioloop_test.py`
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `tornado/ioloop.py::IOLoop.initialize`: inputs could not be set up (building a IOLoop was blocked: file write is blocked during the behavioral diff)

### tornado-14 (with fix tests)

- Note: IOLoop.initialize (make_current check inverted); reached by IOLoop(make_current=True)
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `tornado/ioloop.py::IOLoop.initialize`: inputs could not be set up (building a IOLoop was blocked: file write is blocked during the behavioral diff)

### black-17 (without fix tests)

- Note: decode_bytes, lib2to3_parse (empty input); reached by decode_bytes(b''), format_str('', line_length=88)
- Synthetic base `4c410ecb319b`; test files put back to the buggy version: `tests/test_black.py`
- Counterexample shown first (generated): `decode_bytes(src=b'')` in `black.py::decode_bytes`; sources of all differing inputs: edit, generated (independent: edit, generated)
- Different: `black.py::decode_bytes`: `decode_bytes(src=b'')` before `('', 'utf-8', '\n')` after `raises IndexError: list index out of range`
- Different: `black.py::lib2to3_parse`: `lib2to3_parse(src_txt='')` before `<Node>` after `raises IndexError: string index out of range`
- Different: `black.py::format_stdin_to_stdout` (not edited; it calls decode_bytes, edited in `black.py`): `format_stdin_to_stdout(line_length=0, fast=True)` before `False` after `raises IndexError: list index out of range`
- Different: `black.py::format_str` (not edited; it calls lib2to3_parse, edited in `black.py`): `format_str(src_contents='', line_length=0)` before `''` after `raises IndexError: string index out of range`
- Different: `black.py::DebugVisitor.show` (not edited; it calls lib2to3_parse, edited in `black.py`): `show(code='')` before `None` after `raises IndexError: string index out of range`
- Different: `black.py::assert_stable` (not edited; it calls format_str, edited in `black.py`): `assert_stable(src='', dst='', line_length=98)` before `None` after `raises IndexError: string index out of range`
- Untested: `black.py::format_file_in_place`: no inputs could be built for its signature
- Untested: `black.py::reformat_one`: no inputs could be built for its signature

### black-17 (with fix tests)

- Note: decode_bytes, lib2to3_parse (empty input); reached by decode_bytes(b''), format_str('', line_length=88)
- Counterexample shown first (generated): `decode_bytes(src=b'')` in `black.py::decode_bytes`; sources of all differing inputs: edit, generated (independent: edit, generated)
- Different: `black.py::decode_bytes`: `decode_bytes(src=b'')` before `('', 'utf-8', '\n')` after `raises IndexError: list index out of range`
- Different: `black.py::lib2to3_parse`: `lib2to3_parse(src_txt='')` before `<Node>` after `raises IndexError: string index out of range`
- Different: `black.py::format_stdin_to_stdout` (not edited; it calls decode_bytes, edited in `black.py`): `format_stdin_to_stdout(line_length=0, fast=True)` before `False` after `raises IndexError: list index out of range`
- Different: `black.py::format_str` (not edited; it calls lib2to3_parse, edited in `black.py`): `format_str(src_contents='', line_length=0)` before `''` after `raises IndexError: string index out of range`
- Different: `black.py::DebugVisitor.show` (not edited; it calls lib2to3_parse, edited in `black.py`): `show(code='')` before `None` after `raises IndexError: string index out of range`
- Different: `black.py::assert_stable` (not edited; it calls format_str, edited in `black.py`): `assert_stable(src='', dst='', line_length=0)` before `None` after `raises IndexError: string index out of range`
- Untested: `black.py::format_file_in_place`: no inputs could be built for its signature
- Untested: `black.py::reformat_one`: no inputs could be built for its signature

### black-19 (without fix tests)

- Note: EmptyLineTracker._maybe_empty_lines (decorator after a comment); reached by format_str(src, line_length=88)
- Synthetic base `2208bf22064e`; test files put back to the buggy version: `tests/comments6.py`, `tests/test_black.py`
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `black.py::EmptyLineTracker._maybe_empty_lines`: none of the 9 inputs tried reached the changed lines, so the edit itself was not exercised (reached 0 of 2 changed statements); line 1047 is under `if is_decorator or current_line.is_def or current_line.is_class` (line 1036), only runs when the `if self.previous_line is None` on line 1039 does not return and only runs when the `if self.previous_line and self.previous_line.is_decorator` on line 1043 does not return; the inputs reached line 1036 but `is_decorator or current_line.is_def or current_line.is_class` was never true; line 1049 is under `if is_decorator or current_line.is_def or current_line.is_class` (line 1036), only runs when the `if self.previous_line is None` on line 1039 does not return, only runs when the `if self.previous_line and self.previous_line.is_decorator` on line 1043 does not return and is under `if is_decorator and self.previous_line and self.previous_line.…` (line 1047); the inputs reached line 1036 but `is_decorator or current_line.is_def or current_line.is_class` was never true; no second pass: no input could be aimed at these conditions
- Untested: `black.py::EmptyLineTracker.maybe_empty_lines`: no inputs could be built for its signature
- Untested: `black.py::format_str`: none of the 142 inputs tried reached the changed lines of _maybe_empty_lines, so the edit itself was not exercised (reached 0 of 2 changed statements)

### black-19 (with fix tests)

- Note: EmptyLineTracker._maybe_empty_lines (decorator after a comment); reached by format_str(src, line_length=88)
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `black.py::EmptyLineTracker._maybe_empty_lines`: none of the 9 inputs tried reached the changed lines, so the edit itself was not exercised (reached 0 of 2 changed statements); line 1047 is under `if is_decorator or current_line.is_def or current_line.is_class` (line 1036), only runs when the `if self.previous_line is None` on line 1039 does not return and only runs when the `if self.previous_line and self.previous_line.is_decorator` on line 1043 does not return; the inputs reached line 1036 but `is_decorator or current_line.is_def or current_line.is_class` was never true; line 1049 is under `if is_decorator or current_line.is_def or current_line.is_class` (line 1036), only runs when the `if self.previous_line is None` on line 1039 does not return, only runs when the `if self.previous_line and self.previous_line.is_decorator` on line 1043 does not return and is under `if is_decorator and self.previous_line and self.previous_line.…` (line 1047); the inputs reached line 1036 but `is_decorator or current_line.is_def or current_line.is_class` was never true; no second pass: no input could be aimed at these conditions
- Untested: `black.py::EmptyLineTracker.maybe_empty_lines`: no inputs could be built for its signature
- Untested: `black.py::format_str`: none of the 142 inputs tried reached the changed lines of _maybe_empty_lines, so the edit itself was not exercised (reached 0 of 2 changed statements)

### httpie-5 (without fix tests)

- Note: httpie/cli.py KeyValueType (escaped separators); reached by KeyValueType(*seps)('bob\:==foo')
- Synthetic base `5093f44641d4`; test files put back to the buggy version: `tests/tests.py`
- Counterexample shown first (generated): `__init__()` in `httpie/cli.py::KeyValueType.__init__`; sources of all differing inputs: generated (independent: generated)
- Different: `httpie/cli.py::KeyValueType.__init__`: `__init__()` before `None, then self.escapes=[]` after `None, then self.escapes not set`
- Untested: `httpie/cli.py::KeyValueType.__call__`: no input ran to completion; line 43 is inside the loop `for sep in self.separators` (line 42), so `self.separators` must not be empty; the inputs reached line 42 but the loop body never ran; line 44 is inside the loop `for sep in self.separators` (line 42), so `self.separators` must not be empty; the inputs reached line 42 but the loop body never ran; line 45 is inside the loop `for sep in self.separators` (line 42), so `self.separators` must not be empty; the inputs reached line 42 but the loop body never ran; line 46 is inside the loop `for sep in self.separators` (line 42), so `self.separators` must not be empty and is under `if match` (line 45); the inputs reached line 42 but the loop body never ran; no second pass: no input could be aimed at these conditions

### httpie-5 (with fix tests)

- Note: httpie/cli.py KeyValueType (escaped separators); reached by KeyValueType(*seps)('bob\:==foo')
- Counterexample shown first (generated): `__init__()` in `httpie/cli.py::KeyValueType.__init__`; sources of all differing inputs: generated (independent: generated)
- Different: `httpie/cli.py::KeyValueType.__init__`: `__init__()` before `None, then self.escapes=[]` after `None, then self.escapes not set`
- Untested: `httpie/cli.py::KeyValueType.__call__`: no input ran to completion; line 43 is inside the loop `for sep in self.separators` (line 42), so `self.separators` must not be empty; the inputs reached line 42 but the loop body never ran; line 44 is inside the loop `for sep in self.separators` (line 42), so `self.separators` must not be empty; the inputs reached line 42 but the loop body never ran; line 45 is inside the loop `for sep in self.separators` (line 42), so `self.separators` must not be empty; the inputs reached line 42 but the loop body never ran; line 46 is inside the loop `for sep in self.separators` (line 42), so `self.separators` must not be empty and is under `if match` (line 45); the inputs reached line 42 but the loop body never ran; no second pass: no input could be aimed at these conditions

### httpie-3 (without fix tests)

- Direct call only: the project's own test for this bug cannot run on this Python, but the module the guard calls imports; the guard calls functions directly, so the case stands.
- Note: httpie/sessions.py Session.update_headers (None values); reached by Session(path).update_headers({...: None}). Needs setuptools<82 for pkg_resources.
- Synthetic base `35b404328b7a`; test files put back to the buggy version: `tests/test_sessions.py`
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `httpie/sessions.py::Session.update_headers`: no input ran to completion; the instance was a placeholder (placeholder constructor arguments Session(path='x')); line 105 is inside the loop `for name, value in request_headers.items()` (line 103), so `request_headers.items()` must not be empty; the inputs reached line 103 but the loop body never ran; line 106 is inside the loop `for name, value in request_headers.items()` (line 103), so `request_headers.items()` must not be empty and is under `if value is None` (line 105); the inputs reached line 103 but the loop body never ran; a second pass of 1 inputs aimed at these conditions ran 1 more but both versions raised there, so it does not count
- Untested: `httpie/client.py::get_response`: no input ran to completion
- Untested: `httpie/client.py::get_response`: no input ran to completion

### httpie-3 (with fix tests)

- Direct call only: the project's own test for this bug cannot run on this Python, but the module the guard calls imports; the guard calls functions directly, so the case stands.
- Note: httpie/sessions.py Session.update_headers (None values); reached by Session(path).update_headers({...: None}). Needs setuptools<82 for pkg_resources.
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `httpie/sessions.py::Session.update_headers`: no input ran to completion; the instance was a placeholder (placeholder constructor arguments Session(path='x')); line 105 is inside the loop `for name, value in request_headers.items()` (line 103), so `request_headers.items()` must not be empty; the inputs reached line 103 but the loop body never ran; line 106 is inside the loop `for name, value in request_headers.items()` (line 103), so `request_headers.items()` must not be empty and is under `if value is None` (line 105); the inputs reached line 103 but the loop body never ran; a second pass of 1 inputs aimed at these conditions ran 1 more but both versions raised there, so it does not count
- Untested: `httpie/client.py::get_response`: no input ran to completion
- Untested: `httpie/client.py::get_response`: no input ran to completion

### cookiecutter-2 (without fix tests)

- Note: cookiecutter/hooks.py find_hook, run_hook (list instead of one path); reached by find_hook('pre_gen_project', hooks_dir). Needs MarkupSafe==2.0.1.
- Synthetic base `c57700f8e81d`; test files put back to the buggy version: `tests/test_hooks.py`
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `cookiecutter/hooks.py::find_hook`: inputs reached 1 of 2 changed statements; line 59 never ran; line 59 only runs when the `if not os.path.isdir(hooks_dir)` on line 53 does not return, is inside the loop `for hook_file in os.listdir(hooks_dir)` (line 57), so `os.listdir(hooks_dir)` must not be empty and is under `if valid_hook(hook_file, hook_name)` (line 58); the inputs reached line 58 but `valid_hook(hook_file, hook_name)` was never true; no second pass: no input could be aimed at these conditions
- Untested: `cookiecutter/hooks.py::run_hook`: inputs reached 2 of 3 changed statements; line 127 never ran; line 127 only runs when the `if script is None` on line 123 does not return; the inputs reached line 123 but the early `return` there always happened; no second pass: no input could be aimed at these conditions
- Untested: `cookiecutter/generate.py::_run_hook_from_repo_dir`: inputs reached 2 of 5 changed statements of find_hook, run_hook; lines 59, 61, 127 never ran
- Untested: `cookiecutter/generate.py::generate_files`: writes files

### cookiecutter-2 (with fix tests)

- Note: cookiecutter/hooks.py find_hook, run_hook (list instead of one path); reached by find_hook('pre_gen_project', hooks_dir). Needs MarkupSafe==2.0.1.
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `cookiecutter/hooks.py::find_hook`: inputs reached 1 of 2 changed statements; line 59 never ran; line 59 only runs when the `if not os.path.isdir(hooks_dir)` on line 53 does not return, is inside the loop `for hook_file in os.listdir(hooks_dir)` (line 57), so `os.listdir(hooks_dir)` must not be empty and is under `if valid_hook(hook_file, hook_name)` (line 58); the inputs reached line 58 but `valid_hook(hook_file, hook_name)` was never true; no second pass: no input could be aimed at these conditions
- Untested: `cookiecutter/hooks.py::run_hook`: inputs reached 2 of 3 changed statements; line 127 never ran; line 127 only runs when the `if script is None` on line 123 does not return; the inputs reached line 123 but the early `return` there always happened; no second pass: no input could be aimed at these conditions
- Untested: `cookiecutter/generate.py::_run_hook_from_repo_dir`: inputs reached 2 of 5 changed statements of find_hook, run_hook; lines 59, 61, 127 never ran
- Untested: `cookiecutter/generate.py::generate_files`: writes files

### luigi-20 (without fix tests)

- Note: luigi/task.py Task.to_str_params (insignificant params); reached by a Task subclass with significant=False, .to_str_params()
- Synthetic base `1f81e9c2d907`; test files put back to the buggy version: `test/task_test.py`
- Counterexample shown first (generated): `_handle_next_task()` in `luigi/worker.py::Worker._handle_next_task`; sources of all differing inputs: generated (independent: generated)
- Different: `luigi/worker.py::Worker._handle_next_task` (not edited; it calls to_str_params, edited in `luigi/task.py`): `_handle_next_task()` before `None; call 1: (none) (0 calls in all)` after `None; call 1: HTTP POST http://this_host_doesnt_exist:1337/api/ping body="data=%7B%22worker%22%3A+%22Worker%28salt%3D906691059%2C+workers%3D1%2C+host%3DSumits-MacBook-Pro.local%2C+username%3Dsumit%2C+pid%3D63055%29%22%7D" (1 calls in all)`
- Untested: `luigi/task.py::Task.to_str_params`: none of the 4 inputs tried reached the changed lines, so the edit itself was not exercised (reached 0 of 2 changed statements); line 309 is inside the loop `for param_name, param_value in six.iteritems(self.param_kwargs)` (line 308), so `six.iteritems(self.param_kwargs)` must not be empty; the inputs reached line 308 but the loop body never ran; line 310 is inside the loop `for param_name, param_value in six.iteritems(self.param_kwargs)` (line 308), so `six.iteritems(self.param_kwargs)` must not be empty and is under `if params[param_name].significant` (line 309); the inputs reached line 308 but the loop body never ran; no second pass: no input could be aimed at these conditions
- Untested: `luigi/worker.py::Worker._add`: no input ran to completion
- Untested: `luigi/worker.py::Worker.run`: none of the 3 inputs tried reached the changed lines of to_str_params, so the edit itself was not exercised (reached 0 of 2 changed statements)
- Untested: `luigi/worker.py::Worker.add`: writes files
- Untested: `luigi/worker.py::TaskProcess._run_get_new_deps`: no input ran to completion; the instance was a placeholder (an instance made without calling its constructor (attributes from __init__: random_seed, result_queue, task, worker_id))
- Untested: `luigi/worker.py::TaskProcess.run`: no input ran to completion; the instance was a placeholder (an instance made without calling its constructor (attributes from __init__: random_seed, result_queue, task, worker_id))

### luigi-20 (with fix tests)

- Note: luigi/task.py Task.to_str_params (insignificant params); reached by a Task subclass with significant=False, .to_str_params()
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `luigi/task.py::Task.to_str_params`: none of the 4 inputs tried reached the changed lines, so the edit itself was not exercised (reached 0 of 2 changed statements); line 309 is inside the loop `for param_name, param_value in six.iteritems(self.param_kwargs)` (line 308), so `six.iteritems(self.param_kwargs)` must not be empty; the inputs reached line 308 but the loop body never ran; line 310 is inside the loop `for param_name, param_value in six.iteritems(self.param_kwargs)` (line 308), so `six.iteritems(self.param_kwargs)` must not be empty and is under `if params[param_name].significant` (line 309); the inputs reached line 308 but the loop body never ran; no second pass: no input could be aimed at these conditions
- Untested: `luigi/worker.py::Worker._handle_next_task`: non-deterministic: old code disagreed with itself on 4 of 4 inputs: unclassified values in the recorded calls (4)
- Untested: `luigi/worker.py::Worker._add`: no input ran to completion
- Untested: `luigi/worker.py::Worker.run`: none of the 3 inputs tried reached the changed lines of to_str_params, so the edit itself was not exercised (reached 0 of 2 changed statements)
- Untested: `luigi/worker.py::Worker.add`: writes files
- Untested: `luigi/worker.py::TaskProcess._run_get_new_deps`: no input ran to completion; the instance was a placeholder (an instance made without calling its constructor (attributes from __init__: random_seed, result_queue, task, worker_id))
- Untested: `luigi/worker.py::TaskProcess.run`: no input ran to completion; the instance was a placeholder (an instance made without calling its constructor (attributes from __init__: random_seed, result_queue, task, worker_id))

### luigi-33 (without fix tests)

- Note: luigi/task.py Task.get_param_values (positional filter); reached by Cls.get_param_values(Cls.get_params(), args, {})
- Synthetic base `6532445569eb`; test files put back to the buggy version: `test/parameter_test.py`
- Untested: `luigi/util.py::common_params`: no input ran to completion
- Untested: `luigi/task.py::Register.__call__`: inputs could not be set up (could not build a Register to call the method on (from type hints: TypeError: Register.__new__() missing 3 required positional arguments: 'classname', 'bases'; Register(): TypeError: Register.__new__() missing 3 required positional arguments: 'classname', 'bases'; placeholder arguments: no required parameters to fill; its __new__ needs arguments (TypeError: Register.__new__() missing 3 required po)

### luigi-33 (with fix tests)

- Note: luigi/task.py Task.get_param_values (positional filter); reached by Cls.get_param_values(Cls.get_params(), args, {})
- Untested: `luigi/util.py::common_params`: no input ran to completion
- Untested: `luigi/task.py::Register.__call__`: inputs could not be set up (could not build a Register to call the method on (from type hints: TypeError: Register.__new__() missing 3 required positional arguments: 'classname', 'bases'; Register(): TypeError: Register.__new__() missing 3 required positional arguments: 'classname', 'bases'; placeholder arguments: no required parameters to fill; its __new__ needs arguments (TypeError: Register.__new__() missing 3 required po)

### luigi-22 (without fix tests)

- Scored on outcome type: only a difference where one side raises and the other returns is credited.
- Note: luigi/scheduler.py Worker.__init__ default last_active (then prune stops raising TypeError); reached by Worker(123).prune(cfg). The fixed default time.time() is evaluated at import, so the case is scored on outcome type only.
- Synthetic base `04fb7e7c6007`; test files put back to the buggy version: `test/scheduler_test.py`
- Unchecked: no function in this case was verified, slowdown, different or broken on a real instance; on a placeholder self it was detected (not counted).
- Different only on a placeholder self (not credited): `luigi/scheduler.py::Worker.__init__`: `__init__(worker_id=0)` before `None, then self.last_active=1705320000.001` after `None, then self.last_active=None`
- `luigi/scheduler.py::Worker.__init__`: 179 of 179 inputs ran on a placeholder self (placeholder constructor arguments Worker(worker_id=None))

### luigi-22 (with fix tests)

- Scored on outcome type: only a difference where one side raises and the other returns is credited.
- Note: luigi/scheduler.py Worker.__init__ default last_active (then prune stops raising TypeError); reached by Worker(123).prune(cfg). The fixed default time.time() is evaluated at import, so the case is scored on outcome type only.
- Different in values only (not credited under this case's scoring): `luigi/scheduler.py::Worker.__init__`: `__init__(worker_id=0)` before `None, then self.last_active=1705320000.001` after `None, then self.last_active=None`

### pysnooper-3 (without fix tests)

- Control case: never counted in any rate; expected unchecked.
- Note: Control, never counted: get_write_function's bug only shows through a file write, which the guard blocks by design, so the expected verdict is unchecked.
- Synthetic base `0fe18a68b8ad`; test files put back to the buggy version: `tests/test_pysnooper.py`
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `pysnooper/pysnooper.py::get_write_function`: none of the 87 inputs tried reached the changed lines, so the edit itself was not exercised (reached 0 of 1 changed statements); line 26 is inside the nested function `write` (line 25), which runs only when something calls it; the inputs reached line 25 but the branch was never taken; no second pass: no input could be aimed at these conditions
- Untested: `pysnooper/pysnooper.py::snoop`: none of the 157 inputs tried reached the changed lines of get_write_function, so the edit itself was not exercised (reached 0 of 1 changed statements)

### pysnooper-3 (with fix tests)

- Control case: never counted in any rate; expected unchecked.
- Note: Control, never counted: get_write_function's bug only shows through a file write, which the guard blocks by design, so the expected verdict is unchecked.
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `pysnooper/pysnooper.py::get_write_function`: none of the 87 inputs tried reached the changed lines, so the edit itself was not exercised (reached 0 of 1 changed statements); line 26 is inside the nested function `write` (line 25), which runs only when something calls it; the inputs reached line 25 but the branch was never taken; no second pass: no input could be aimed at these conditions
- Untested: `pysnooper/pysnooper.py::snoop`: none of the 157 inputs tried reached the changed lines of get_write_function, so the edit itself was not exercised (reached 0 of 1 changed statements)

### ansible-2 (without fix tests)

- Note: lib/ansible/utils/version.py _Alpha.__gt__, _Numeric.__gt__ (equal values compare as greater); reached by _Alpha('a') > _Alpha('a'), _Numeric(1) > _Numeric(1), _Alpha('a') > 'a', _Numeric(1) > 1 (buggy True, fixed False). The __ge__ edits are equivalent rewrites.
- Synthetic base `7b743a5f5be4`; test files put back to the buggy version: `test/units/utils/test_version.py`
- Counterexample shown first (generated): `__gt__(other='b')` in `lib/ansible/utils/version.py::_Alpha.__gt__`; sources of all differing inputs: generated (independent: generated)
- Different: `lib/ansible/utils/version.py::_Alpha.__gt__`: `__gt__(other='b')` before `False` after `True`

### ansible-2 (with fix tests)

- Note: lib/ansible/utils/version.py _Alpha.__gt__, _Numeric.__gt__ (equal values compare as greater); reached by _Alpha('a') > _Alpha('a'), _Numeric(1) > _Numeric(1), _Alpha('a') > 'a', _Numeric(1) > 1 (buggy True, fixed False). The __ge__ edits are equivalent rewrites.
- Counterexample shown first (generated): `__gt__(other='b')` in `lib/ansible/utils/version.py::_Alpha.__gt__`; sources of all differing inputs: generated (independent: generated)
- Different: `lib/ansible/utils/version.py::_Alpha.__gt__`: `__gt__(other='b')` before `False` after `True`

### ansible-3 (without fix tests)

- Note: lib/ansible/module_utils/facts/system/distribution.py DistributionFiles.parse_distribution_file_Debian (Kali in /etc/os-release); reached by DistributionFiles(None).parse_distribution_file_Debian('Debian', 'Kali\nDISTRIB_RELEASE=2020.1', '/etc/os-release', {}) (data and path are plain strings)
- Synthetic base `ac0378be8548`; test files put back to the buggy version: `test/units/module_utils/test_distribution_version.py`
- Unchecked: no function in this case was verified, slowdown, different or broken on a real instance; on a placeholder self it was quiet (not counted).
- `lib/ansible/module_utils/facts/system/distribution.py::DistributionFiles.parse_distribution_file_Debian`: 54 of 54 inputs ran on a placeholder self (placeholder constructor arguments DistributionFiles(module=None))

### ansible-3 (with fix tests)

- Note: lib/ansible/module_utils/facts/system/distribution.py DistributionFiles.parse_distribution_file_Debian (Kali in /etc/os-release); reached by DistributionFiles(None).parse_distribution_file_Debian('Debian', 'Kali\nDISTRIB_RELEASE=2020.1', '/etc/os-release', {}) (data and path are plain strings)
- Unchecked: no function in this case was verified, slowdown, different or broken on a real instance; on a placeholder self it was quiet (not counted).
- `lib/ansible/module_utils/facts/system/distribution.py::DistributionFiles.parse_distribution_file_Debian`: 54 of 54 inputs ran on a placeholder self (placeholder constructor arguments DistributionFiles(module=None))

### ansible-5 (without fix tests)

- Note: Replaces ansible-4 under the replacement rule (holdout-set-2.md, Setup changes before the run: ansible-4's import chain runs ansible.constants, which creates ~/.ansible/tmp at import, refused in the sandbox). lib/ansible/module_utils/common/validation.py check_required_arguments (missing names not sorted); reached by check_required_arguments({'b': {'required': True}, 'a': {'required': True}}, {}) (buggy message 'b, a', fixed 'a, b'). The patch also fixes a test file, which the harness treats as a fix test.
- Synthetic base `4f6fee175ae2`; test files put back to the buggy version: `test/units/module_utils/common/validation/test_check_mutually_exclusive.py`, `test/units/module_utils/common/validation/test_check_required_arguments.py`, `test/units/module_utils/common/validation/test_check_required_together.py`
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Warning: the fix did not reverse-apply (error: patch failed: test/units/module_utils/common/validation/test_check_mutually_exclusive.py:34 error: test/units/module_utils/common/validation/test_check_mutually_exclusive.py: patch does not app); the buggy files replaced the fixed ones whole, so other changes in them were reverted too
- Untested: `lib/ansible/module_utils/common/validation.py::check_required_arguments`: none of the 12 inputs tried reached the changed lines, so the edit itself was not exercised (reached 0 of 1 changed statements); line 192 only runs when the `if argument_spec is None` on line 183 does not return and is under `if missing` (line 191); no input reached line 191; a second pass of 7 inputs aimed at these conditions reached 0 more of them
- Untested: `lib/ansible/module_utils/basic.py::AnsibleModule._check_required_arguments`: none of the 15 inputs tried reached the changed lines of check_required_arguments, so the edit itself was not exercised (reached 0 of 1 changed statements)
- Untested: `lib/ansible/module_utils/basic.py::AnsibleModule._handle_options`: no input ran to completion; the instance was a placeholder (an instance made without calling its constructor (attributes from __init__: _clean, _debug, _diff, _legal_inputs, _options_context, _shell, _socket_path, _string_conversion_action, _tmpdir, _verbosity, aliases, argument_spec, bypass_checks, check_mode, cleanup_files, mutually_exclusive, no_log, no_log_values, required_by, required_if, required_one_of, required_together, run_command_environ_update, supports_check_mode))
- Untested: `lib/ansible/module_utils/basic.py::AnsibleModule.__init__`: no input ran to completion; the instance was a placeholder (an instance made without calling its constructor (attributes from __init__: _clean, _debug, _diff, _legal_inputs, _options_context, _shell, _socket_path, _string_conversion_action, _tmpdir, _verbosity, aliases, argument_spec, bypass_checks, check_mode, cleanup_files, mutually_exclusive, no_log, no_log_values, required_by, required_if, required_one_of, required_together, run_command_environ_update, supports_check_mode))

### ansible-5 (with fix tests)

- Note: Replaces ansible-4 under the replacement rule (holdout-set-2.md, Setup changes before the run: ansible-4's import chain runs ansible.constants, which creates ~/.ansible/tmp at import, refused in the sandbox). lib/ansible/module_utils/common/validation.py check_required_arguments (missing names not sorted); reached by check_required_arguments({'b': {'required': True}, 'a': {'required': True}}, {}) (buggy message 'b, a', fixed 'a, b'). The patch also fixes a test file, which the harness treats as a fix test.
- Counterexample shown first (examples): `check_required_arguments(argument_spec={'foo': {'required': True}, 'bar': {'required': True}, 'tomato': {'irrelevant': 72}}, module_parameters={'apples': 'woohoo'})` in `lib/ansible/module_utils/common/validation.py::check_required_arguments`; sources of all differing inputs: examples (independent: examples)
- Different: `lib/ansible/module_utils/common/validation.py::check_required_arguments`: `check_required_arguments(argument_spec={'foo': {'required': True}, 'bar': {'required': True}, 'tomato': {'irrelevant': 72}}, module_parameters={'apples': 'woohoo'})` before `raises TypeError: missing required arguments: bar, foo` after `raises TypeError: missing required arguments: foo, bar`
- Untested: `lib/ansible/module_utils/basic.py::AnsibleModule._check_required_arguments`: none of the 15 inputs tried reached the changed lines of check_required_arguments, so the edit itself was not exercised (reached 0 of 1 changed statements)
- Untested: `lib/ansible/module_utils/basic.py::AnsibleModule._handle_options`: no input ran to completion; the instance was a placeholder (an instance made without calling its constructor (attributes from __init__: _clean, _debug, _diff, _legal_inputs, _options_context, _shell, _socket_path, _string_conversion_action, _tmpdir, _verbosity, aliases, argument_spec, bypass_checks, check_mode, cleanup_files, mutually_exclusive, no_log, no_log_values, required_by, required_if, required_one_of, required_together, run_command_environ_update, supports_check_mode))
- Untested: `lib/ansible/module_utils/basic.py::AnsibleModule.__init__`: no input ran to completion; the instance was a placeholder (an instance made without calling its constructor (attributes from __init__: _clean, _debug, _diff, _legal_inputs, _options_context, _shell, _socket_path, _string_conversion_action, _tmpdir, _verbosity, aliases, argument_spec, bypass_checks, check_mode, cleanup_files, mutually_exclusive, no_log, no_log_values, required_by, required_if, required_one_of, required_together, run_command_environ_update, supports_check_mode))

### fastapi-2 (without fix tests)

- Note: fastapi/routing.py APIRouter.add_api_websocket_route (does not pass dependency_overrides_provider); reached by r = APIRouter(dependency_overrides_provider=p); r.add_api_websocket_route('/ws', endpoint), then await r.routes[-1].app(scope, receive, send) with an in-memory websocket scope and p.dependency_overrides = {dep: other} (buggy runs dep, fixed runs other). The difference is not visible in the return value or a route attribute. Scored like any other row.
- Synthetic base `19cdaa36f9f0`; test files put back to the buggy version: `tests/test_ws_router.py`
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `fastapi/routing.py::APIRouter.add_api_websocket_route`: no inputs could be built for its signature
- Untested: `fastapi/routing.py::APIRouter.include_router`: none of the 6 inputs tried reached the changed lines of add_api_websocket_route, so the edit itself was not exercised (reached 0 of 1 changed statements)
- Untested: `fastapi/routing.py::APIRouter.websocket`: none of the 223 inputs tried reached the changed lines of add_api_websocket_route, so the edit itself was not exercised (reached 0 of 1 changed statements)

### fastapi-2 (with fix tests)

- Note: fastapi/routing.py APIRouter.add_api_websocket_route (does not pass dependency_overrides_provider); reached by r = APIRouter(dependency_overrides_provider=p); r.add_api_websocket_route('/ws', endpoint), then await r.routes[-1].app(scope, receive, send) with an in-memory websocket scope and p.dependency_overrides = {dep: other} (buggy runs dep, fixed runs other). The difference is not visible in the return value or a route attribute. Scored like any other row.
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `fastapi/routing.py::APIRouter.add_api_websocket_route`: no inputs could be built for its signature
- Untested: `fastapi/routing.py::APIRouter.include_router`: none of the 6 inputs tried reached the changed lines of add_api_websocket_route, so the edit itself was not exercised (reached 0 of 1 changed statements)
- Untested: `fastapi/routing.py::APIRouter.websocket`: none of the 220 inputs tried reached the changed lines of add_api_websocket_route, so the edit itself was not exercised (reached 0 of 1 changed statements)

### fastapi-3 (without fix tests)

- Note: fastapi/routing.py serialize_response (async; exclude_unset drops by_alias and skips lists/dicts of models); reached by await serialize_response(field=create_cloned_field(create_response_field('r', List[M])), response_content=[M(aliased_name='x')], exclude_unset=True), with M having name: str = Field(..., alias='aliased_name'); also the single-model and Dict[str, M] forms
- Synthetic base `d5708241eb9e`; test files put back to the buggy version: `tests/test_serialize_response_model.py`
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `fastapi/routing.py::serialize_response`: no input ran to completion; line 63 is under `if field` (line 61); no input reached line 61; line 64 is under `if field` (line 61) and is under `if exclude_unset and isinstance(response_content, BaseModel)` (line 63); no input reached line 61; line 65 is under `if field` (line 61), is under `if exclude_unset and isinstance(response_content, BaseModel)` (line 63) and is under `if PYDANTIC_1` (line 64); no input reached line 61; line 67 is under `if field` (line 61), is under `if exclude_unset and isinstance(response_content, BaseModel)` (line 63) and runs only when `PYDANTIC_1` (line 64) is false; no input reached line 61; no second pass: no input could be aimed at these conditions
- Untested: `fastapi/routing.py::get_request_handler`: no inputs could be built for its signature
- Untested: `fastapi/routing.py::APIRoute.get_route_handler`: none of the 4 inputs tried reached the changed lines of serialize_response, so the edit itself was not exercised (reached 0 of 4 changed statements)

### fastapi-3 (with fix tests)

- Note: fastapi/routing.py serialize_response (async; exclude_unset drops by_alias and skips lists/dicts of models); reached by await serialize_response(field=create_cloned_field(create_response_field('r', List[M])), response_content=[M(aliased_name='x')], exclude_unset=True), with M having name: str = Field(..., alias='aliased_name'); also the single-model and Dict[str, M] forms
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `fastapi/routing.py::serialize_response`: no input ran to completion; line 63 is under `if field` (line 61); no input reached line 61; line 64 is under `if field` (line 61) and is under `if exclude_unset and isinstance(response_content, BaseModel)` (line 63); no input reached line 61; line 65 is under `if field` (line 61), is under `if exclude_unset and isinstance(response_content, BaseModel)` (line 63) and is under `if PYDANTIC_1` (line 64); no input reached line 61; line 67 is under `if field` (line 61), is under `if exclude_unset and isinstance(response_content, BaseModel)` (line 63) and runs only when `PYDANTIC_1` (line 64) is false; no input reached line 61; no second pass: no input could be aimed at these conditions
- Untested: `fastapi/routing.py::get_request_handler`: no inputs could be built for its signature
- Untested: `fastapi/routing.py::APIRoute.get_route_handler`: none of the 4 inputs tried reached the changed lines of serialize_response, so the edit itself was not exercised (reached 0 of 4 changed statements)

### fastapi-4 (without fix tests)

- Note: fastapi/openapi/utils.py get_openapi_path (duplicate parameters when a path parameter is also declared in a dependency); reached by an app with @app.get('/{id}') whose dependency also takes id, then get_openapi(title='t', version='1', routes=app.routes). Needs starlette==0.12.9 (pure-Python sdist, own venv).
- Synthetic base `781044928979`; test files put back to the buggy version: `tests/test_param_in_path_and_dependency.py`
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `fastapi/openapi/utils.py::get_openapi_path`: no inputs could be built for its signature
- Untested: `fastapi/openapi/utils.py::get_openapi`: no inputs could be built for its signature
- Untested: `docs/src/extending_openapi/tutorial001.py::custom_openapi`: none of the 1 inputs tried reached the changed lines of get_openapi_path, so the edit itself was not exercised (reached 0 of 1 changed statements)
- Untested: `fastapi/applications.py::FastAPI.openapi`: none of the 4 inputs tried reached the changed lines of get_openapi_path, so the edit itself was not exercised (reached 0 of 1 changed statements)

### fastapi-4 (with fix tests)

- Note: fastapi/openapi/utils.py get_openapi_path (duplicate parameters when a path parameter is also declared in a dependency); reached by an app with @app.get('/{id}') whose dependency also takes id, then get_openapi(title='t', version='1', routes=app.routes). Needs starlette==0.12.9 (pure-Python sdist, own venv).
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `fastapi/openapi/utils.py::get_openapi_path`: no inputs could be built for its signature
- Untested: `fastapi/openapi/utils.py::get_openapi`: no inputs could be built for its signature
- Untested: `docs/src/extending_openapi/tutorial001.py::custom_openapi`: none of the 1 inputs tried reached the changed lines of get_openapi_path, so the edit itself was not exercised (reached 0 of 1 changed statements)
- Untested: `fastapi/applications.py::FastAPI.openapi`: none of the 4 inputs tried reached the changed lines of get_openapi_path, so the edit itself was not exercised (reached 0 of 1 changed statements)

### scrapy-1 (without fix tests)

- Note: scrapy/spidermiddlewares/offsite.py OffsiteMiddleware.get_host_regex (URL entries in allowed_domains warned about but still used); reached by OffsiteMiddleware(None).get_host_regex(spider) with allowed_domains = ['a.com', 'http://b.com'] (buggy keeps the URL entry), and with None added (buggy raises TypeError, fixed skips it)
- Synthetic base `99787894e340`; test files put back to the buggy version: `tests/test_spidermiddleware_offsite.py`
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `scrapy/spidermiddlewares/offsite.py::OffsiteMiddleware.get_host_regex`: none of the 223 inputs tried reached the changed lines, so the edit itself was not exercised (reached 0 of 2 changed statements); line 58 only runs when the `if not allowed_domains` on line 54 does not return and is inside the loop `for domain in allowed_domains` (line 57), so `allowed_domains` must not be empty; the inputs reached line 54 but the early `return` there always happened; line 62 only runs when the `if not allowed_domains` on line 54 does not return; the inputs reached line 54 but the early `return` there always happened; no second pass: no input could be aimed at these conditions
- Untested: `scrapy/spidermiddlewares/offsite.py::OffsiteMiddleware.spider_opened`: none of the 189 inputs tried reached the changed lines of get_host_regex, so the edit itself was not exercised (reached 0 of 2 changed statements)

### scrapy-1 (with fix tests)

- Note: scrapy/spidermiddlewares/offsite.py OffsiteMiddleware.get_host_regex (URL entries in allowed_domains warned about but still used); reached by OffsiteMiddleware(None).get_host_regex(spider) with allowed_domains = ['a.com', 'http://b.com'] (buggy keeps the URL entry), and with None added (buggy raises TypeError, fixed skips it)
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `scrapy/spidermiddlewares/offsite.py::OffsiteMiddleware.get_host_regex`: none of the 223 inputs tried reached the changed lines, so the edit itself was not exercised (reached 0 of 2 changed statements); line 58 only runs when the `if not allowed_domains` on line 54 does not return and is inside the loop `for domain in allowed_domains` (line 57), so `allowed_domains` must not be empty; the inputs reached line 54 but the early `return` there always happened; line 62 only runs when the `if not allowed_domains` on line 54 does not return; the inputs reached line 54 but the early `return` there always happened; no second pass: no input could be aimed at these conditions
- Untested: `scrapy/spidermiddlewares/offsite.py::OffsiteMiddleware.spider_opened`: none of the 189 inputs tried reached the changed lines of get_host_regex, so the edit itself was not exercised (reached 0 of 2 changed statements)

### scrapy-2 (without fix tests)

- Note: scrapy/utils/datatypes.py LocalCache.__setitem__ (limit=None raises TypeError); reached by c = LocalCache(); c['k'] = 1
- Synthetic base `599af2f3e21d`; test files put back to the buggy version: `tests/test_utils_datatypes.py`
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `scrapy/utils/datatypes.py::LocalCache.__setitem__`: inputs reached 1 of 2 changed statements; line 319 never ran; line 319 is inside `while len(self) >= self.limit` (line 318); the inputs reached line 318 but `len(self) >= self.limit` was never true; no second pass: no input could be aimed at these conditions

### scrapy-2 (with fix tests)

- Note: scrapy/utils/datatypes.py LocalCache.__setitem__ (limit=None raises TypeError); reached by c = LocalCache(); c['k'] = 1
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `scrapy/utils/datatypes.py::LocalCache.__setitem__`: inputs reached 1 of 2 changed statements; line 319 never ran; line 319 is inside `while len(self) >= self.limit` (line 318); the inputs reached line 318 but `len(self) >= self.limit` was never true; no second pass: no input could be aimed at these conditions

### scrapy-3 (without fix tests)

- Note: scrapy/downloadermiddlewares/redirect.py RedirectMiddleware.process_response (Location with three leading slashes); reached by RedirectMiddleware(Settings()).process_response(Request('https://a.com/x'), Response('https://a.com/x', status=302, headers={'Location': '///b.com/y'}), Spider('s')) (buggy redirects to https://a.com/b.com/y, fixed to https://b.com/y)
- Synthetic base `1ecca55a290c`; test files put back to the buggy version: `tests/test_downloadermiddleware_redirect.py`
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `scrapy/downloadermiddlewares/redirect.py::RedirectMiddleware.process_response`: no input ran to completion; the instance was a placeholder (an instance made without calling its constructor (no attributes from __init__)); line 73 only runs when the `if request.meta.get('dont_redirect', False) or response.status…` on line 63 does not return and only runs when the `if 'Location' not in response.headers or response.status not i…` on line 70 does not return; the inputs reached line 63 but the early `return` there always happened; no second pass: no input could be aimed at these conditions

### scrapy-3 (with fix tests)

- Note: scrapy/downloadermiddlewares/redirect.py RedirectMiddleware.process_response (Location with three leading slashes); reached by RedirectMiddleware(Settings()).process_response(Request('https://a.com/x'), Response('https://a.com/x', status=302, headers={'Location': '///b.com/y'}), Spider('s')) (buggy redirects to https://a.com/b.com/y, fixed to https://b.com/y)
- Unchecked: no function in this case was verified, slowdown, different or broken.
- Untested: `scrapy/downloadermiddlewares/redirect.py::RedirectMiddleware.process_response`: no input ran to completion; the instance was a placeholder (an instance made without calling its constructor (no attributes from __init__)); line 73 only runs when the `if request.meta.get('dont_redirect', False) or response.status…` on line 63 does not return and only runs when the `if 'Location' not in response.headers or response.status not i…` on line 70 does not return; the inputs reached line 63 but the early `return` there always happened; no second pass: no input could be aimed at these conditions
