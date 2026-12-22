import json

from lrl import linkcheck
from lrl.oracle import run_mutations, run_script

ORACLE = '''import json
def S(a, b): return a*a + 2*a*b + b*b
def check(i, ok): print(json.dumps({"id": i, "pass": bool(ok)}))
check("A1", S(2, 3) == (2 + 3)**2)
check("A2", S(1, 0) == 1)
'''
MUTS = '''
[[mutation]]
name = "break S"
pattern = 'return a\\*a \\+ 2\\*a\\*b'
replacement = 'return a*a + 3*a*b'
expect_fail = ["A1"]
[[mutation]]
name = "harmless"
pattern = 'b\\*b$'
replacement = 'b**2'
[[mutation]]
name = "crash"
pattern = 'import json'
replacement = 'import jsonx'
[[mutation]]
name = "missing"
pattern = 'nonexistent'
replacement = 'x'
'''


def test_oracle_and_mutations(tmp_path):
    s = tmp_path / "o.py"
    s.write_text(ORACLE)
    m = tmp_path / "m.toml"
    m.write_text(MUTS)
    r = run_script(s)
    assert r["ok"] and [c["id"] for c in r["checks"]] == ["A1", "A2"]
    mr = run_mutations(s, m)
    st = [x["status"] for x in mr["mutations"]]
    assert st == ["detected", "NOT_DETECTED", "crashed", "not_applied"]
    assert not mr["ok"] and mr["covered_checks"] == ["A1"]


def test_linkcheck():
    smap = {"decls": [{"name": "X.foo", "reachable": True}, {"name": "Y.foo", "reachable": False},
                      {"name": "X.bar", "reachable": False}]}
    oracle = {"checks": [{"id": "A1", "pass": True}, {"id": "A2", "pass": True}],
              "mutation": {"covered_checks": ["A1"]}}
    ess = "a [L: X.bar] b [L: foo] c [L: nope] d [C: A1] e [C: A2] f [P] g [Q]"
    r = linkcheck.check(ess, smap, oracle)
    L = {x["name"]: x for x in r["L"]}
    assert L["X.bar"]["found"] and not L["X.bar"]["reachable"]
    assert L["foo"]["ambiguous"] and not L["nope"]["found"]
    C = {x["id"]: x for x in r["C"]}
    assert C["A1"]["mutation_covered"] and not C["A2"]["mutation_covered"]
    assert not r["ok"] and r["counts"] == {"L": 3, "C": 2, "P": 1, "Q": 1}
    ok = linkcheck.check("[L: X.bar] [C: A1]", smap, oracle)
    assert ok["ok"]
    assert json.dumps(ok)
