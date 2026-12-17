"""Paths inside the check's own folders (2026-12-16): the old and the new tree, and each run's throwaway working folder,
have different paths, so a function that returns one must not read as changed. A real path change must still show."""
from runner import diff, lg_codec
from guardlib import pytestgen
from test_carving import _setup
from test_nondeterminism import _run

HEAD = "import os\nfrom pathlib import Path\n\n\n"
CASES = {
    "cwd": "os.getcwd()",
    "cwd_path": "Path.cwd() / 'a.txt'",
    "cwd_bytes": "os.getcwdb()",
    "tree": "str(Path(__file__).resolve().parent / 'templates')",
    "tree_path": "Path(__file__).parent",
    "uri": "Path(__file__).resolve().as_uri()",
    "search_path": "os.pathsep.join(['/usr/lib', os.getcwd(), '/opt'])",
    "in_text": "'cannot open ' + os.path.abspath('x.txt') + '; stop'",
    "in_dict": "{os.getcwd(): [Path.cwd()]}",
}


def _src(body: str) -> str:
    return HEAD + f"def f(n: int):\n    k = n\n    return k, {body}\n"


def _edited(src: str) -> str:
    return src.replace("k = n\n", "k = n + 0\n")


def test_paths_inside_the_check_are_not_a_change(tmp_path, make_cfg):
    for name, body in CASES.items():
        src = _src(body)
        r = _run(tmp_path / name, make_cfg, src, _edited(src))["f"]
        assert r.status == diff.DONE, (name, r.status, r.reason, r.differences)


def test_a_real_path_change_is_found(tmp_path, make_cfg):
    for name, old, new in [("leaf", "str(Path(__file__).parent / 'a')", "str(Path(__file__).parent / 'b')"),
                           ("parent", "str(Path(__file__).parent)", "str(Path(__file__).parent / 'sub')"),
                           ("folder", "os.getcwd()", "str(Path(__file__).parent)")]:
        r = _run(tmp_path / name, make_cfg, _src(old), _src(new))["f"]
        assert r.status == diff.DIFFERENT, (name, r.status, r.reason)


def test_recorded_argument_holding_the_old_runs_folder(tmp_path, make_cfg):
    """A caller passes an object made from the cwd; carving records it in the old run and gives it to both trees."""
    src = ("import os\n\n\nclass Config:\n    def __init__(self):\n        self.home = os.getcwd()\n\n\n"
           "def show(config, n):\n    k = n\n    return config.home, k\n")
    ui = "from pkg.fmt import Config, show\n\n\ndef main(n: int):\n    return show(Config(), n)\n"
    cfg, base, root, changed, deps = _setup(tmp_path, make_cfg, src, _edited(src), {"pkg/ui.py": ui})
    got = {r.qualname: r for r in diff.run(cfg, str(base), str(root), changed + deps, harvest={})}
    assert got["show"].status == diff.DONE, (got["show"].reason, got["show"].differences)
    assert got["show"].carved_replayed > 0, "the recorded argument was not used"


def test_folder_masking_in_canon():
    v = lambda x: lg_codec.canon(x)["v"]  # noqa: E731
    try:
        lg_codec.set_folders(["/app/.legacyguard/baseline", "/app"], ["/tmpx/lg-cwd-1"])
        assert v("/app/.legacyguard/baseline/a.py") == v("/app/a.py") == "<project>/a.py"
        assert v("/app/.legacyguard/baseline") == v("/app") == "<project>"
        assert v("/tmpx/lg-cwd-1/a") == "<working folder>/a"
        for text in ("/apple", "/app-2", "/srv/app", "http://host/app", "./app", "~/app"):
            assert v(text) == text
        assert v("file:///app/x") == "file://<project>/x"
        assert v("a:/app:b") == "a:<project>:b"
        # Another run's folder, in a value recorded there, reads the same; other temp files do not.
        lg_codec.set_folders(["/app"], ["/tmpx/lg-cwd-9z-ab_c1"], "/tmpx/")
        assert v("/tmpx/lg-cwd-9z-ab_c1/a") == v("/tmpx/lg-cwd-base-q8_x/a") == v("/tmpx/lg-cwd-7-zz/a") == "<working folder>/a"
        assert v(b"/tmpx/lg-cwd-7-zz/a") == v(b"/tmpx/lg-cwd-9z-ab_c1/a")
        assert v("/tmpx/other/a") == "/tmpx/other/a"
        lg_codec.set_folders(["/app"], ["/app"])
        assert v("/app") == "<project>"
        lg_codec.set_folders(["/"], [""])
        assert v("/app") == "/app"
    finally:
        lg_codec.set_folders([])
    assert v("/app") == "/app"
    raised = {"k": "raise", "message": "no config in /w/1/x", "n": [1, {"a": "/app"}]}
    assert lg_codec.mask_folders(raised, ["/app"], ["/w/1"]) == {
        "k": "raise", "message": "no config in <working folder>/x", "n": [1, {"a": "<project>"}]}


def test_masked_path_is_never_written_into_a_test():
    assert pytestgen.text_problem("<project>/a", []) and pytestgen.text_problem("in <working folder>", [])
