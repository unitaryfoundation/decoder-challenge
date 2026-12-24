"""Tests of the non-CSS candidates (issue #198). python -m pytest -q scouting/noncss (needs python-sat, stim, emlint)"""
import itertools
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import build_candidate  # noqa: E402
import chamon_memory  # noqa: E402
import memory  # noqa: E402
from codes import CODES, chamon, cyclic, y_fixed_subsystem  # noqa: E402
from distance import upper  # noqa: E402
from noncss_proof import witness  # noqa: E402
from screen import d_ends, reduce_rows, search  # noqa: E402


@pytest.mark.parametrize("code", [cyclic((5,), [(0,), (3,)], [(1,), (2,)]), cyclic((7,), [(0,), (3,)], [(1,), (2,)])])
def test_search_agrees_with_every_basis(code):
    best = max(code.flips(P, 6)[0] for P in itertools.product(range(3), repeat=code.n))
    assert search(code, best, 30)[0] is not None
    assert search(code, best + 1, 30)[1].startswith("none exists")


@pytest.mark.parametrize("name, nkd", [("mirror [[36,6,6]] fig. 1", (36, 6, 6)), ("twisted toric [[13,1,5]]", (13, 1, 5)), ("Chamon 2,2,2", (32, 8, 4))])
def test_published_parameters(name, nkd):
    code = CODES[name]()
    assert (code.n, code.k, code.distance(7)) == nkd


def test_candidates_pass_the_screen_and_are_not_css():
    for code, d in ((chamon(2, 2, 2), 4), (chamon(3, 3, 3), 6), (y_fixed_subsystem(5)[0], 5)):
        for b in "XZ":  # no flip set below d; the subsystem code's own flips go up to exactly d
            assert d_ends(code, b * code.n, d - 1) == d
        assert witness(code)
        # between them, the two experiments test every logical operator
        ops = [code.cls(code.prod(v, P)) for b in "XZ" for P in [["XZY".index(b)] * code.n] for v in code.fixed(P)[0]]
        assert len(reduce_rows(ops)) == 2 * code.k


def test_a_css_code_has_no_witness():
    assert witness(cyclic((4, 4), [(0, 0), (1, 1)], [(0, 1), (1, 0)])) is None  # XZZX on an even torus is CSS


def test_only_the_symmetric_orders_measure_the_checks():
    good = [o for o in itertools.permutations(chamon_memory.DIRS) if chamon_memory.valid(o)]
    assert len(good) == 48 and chamon_memory.ORDER in good


@pytest.mark.parametrize("basis", "XZ")
def test_circuit_distance(basis):
    c = memory.memory(3, 3, basis, 1e-3)
    assert memory.distance_bound(memory.memory(3, 3, basis, 1e-3, pure_only=True)) == (3, True)
    assert upper(c, y_fixed_subsystem(3)[0], 3)[0] == 3
    assert upper(chamon_memory.memory((2, 2, 2), 4, basis, 1e-3), chamon(2, 2, 2), 4)[0] == 4


@pytest.mark.parametrize("name, size", [("chamon", (612, 12)), ("subsystem", (350, 2))])
def test_the_builder_and_emlint_accept_the_candidate(name, size, tmp_path):
    built = build_candidate.run(tmp_path, name)["tasks"]
    assert len(built) == 2
    for entry in built.values():
        assert (entry["detectors"], entry["observables"]) == size
        assert set({**entry["emlint"]["circuit"], **entry["emlint"]["dem"], **entry["emlint_provisional"]}.values()) == {"pass"}
