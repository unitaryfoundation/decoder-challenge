"""baselines/vibelsd.py: its BP against the ldpc package's, and the ensemble around it (issue #181)."""

import pathlib
import subprocess
import sys

import numpy as np
import pytest
from ldpc import BpDecoder

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "suite"), str(ROOT / "baselines")]
import baselines  # noqa: E402
import color_code  # noqa: E402
import vibelsd  # noqa: E402
from test_suite_build import build  # noqa: E402  (by path: site/build.py is also imported as "build")


@pytest.fixture(scope="module")
def model():
    circuit = build.rescale(color_code.superdense("Z", 0.001, distance=3, rounds=3), 0.01)
    dets, obs = circuit.compile_detector_sampler(seed=1).sample(400, separate_observables=True)
    return circuit.detector_error_model(), dets.astype(np.uint8), obs


@pytest.mark.parametrize("scale", [1.0, 0.625])
def test_the_serial_bp_is_that_of_ldpc(model, scale):
    dem, dets, _ = model
    H, _, p = baselines.dem_matrices(dem)
    ours = vibelsd.VibeLSD(H, p, size=1, scale=scale)
    known = BpDecoder(H, error_channel=list(p), bp_method="minimum_sum", ms_scaling_factor=scale, max_iter=20,
                      schedule="serial", serial_schedule_order=ours.orders[0].tolist())
    outcomes = set()
    for s in dets[dets.any(axis=1)]:
        want = known.decode(s)
        llr, hard = np.empty(len(p)), np.empty(len(p), np.uint8)
        converged = vibelsd._bp(s, ours.orders[0], *ours.graph, scale, 20, llr, hard)
        assert converged == known.converge and np.array_equal(hard, want)
        np.testing.assert_allclose(llr, known.log_prob_ratios, rtol=1e-12, atol=1e-12)
        outcomes.add(bool(converged))
    assert outcomes == {True, False}


def test_every_correction_gives_the_syndrome_also_through_the_fallback(model):
    dem, dets, _ = model
    H, _, p = baselines.dem_matrices(dem)
    usual, fallback = vibelsd.VibeLSD(H, p), vibelsd.VibeLSD(H, p, size=2, iterations=0)  # no member can converge
    for s in dets[:100]:
        for d in (usual, fallback):
            assert np.array_equal(H @ d.decode(s) % 2, s)


def test_the_sinter_decoder_is_deterministic_and_does_not_depend_on_shot_order(model):
    dem, dets, obs = model
    packed = np.packbits(dets, axis=1, bitorder="little")
    first, second = (baselines.vibelsd.compile_decoder_for_dem(dem=dem) for _ in range(2))
    pred = first.decode_shots_bit_packed(bit_packed_detection_event_data=packed)
    back = second.decode_shots_bit_packed(bit_packed_detection_event_data=packed[::-1])
    assert np.array_equal(pred, back[::-1])
    assert (pred != obs).sum() < obs.sum()  # better than predicting no flip


def test_the_pinned_baselines_do_not_load_numba():
    code = "import sys, baselines; sys.exit('numba' in sys.modules or 'vibelsd' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], cwd=ROOT / "baselines").returncode == 0


def test_it_starts_on_a_model_where_no_fault_flips_a_lone_detector():
    """ldpc's LSD never returns on a syndrome that no set of faults produces. In a subprocess, so a hang fails the test."""
    code = ("import numpy as np, scipy.sparse as sp, vibelsd\n"
            "H = sp.csc_matrix(np.array([[1, 0, 0, 1], [1, 1, 0, 0], [0, 1, 1, 0], [0, 0, 1, 1]], np.uint8))\n"
            "d = vibelsd.VibeLSD(H, np.full(4, 0.01))\n"
            "s = np.array([1, 1, 0, 0], np.uint8)\n"
            "assert np.array_equal(H @ d.decode(s) % 2, s)")
    subprocess.run([sys.executable, "-c", code], cwd=ROOT / "baselines", check=True, timeout=120)
