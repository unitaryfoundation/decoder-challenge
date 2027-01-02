"""The onnxruntime example (examples/onnxruntime/): it trains, decodes, and keeps to the rules it is there to show."""

import importlib
import os
import pathlib
import sys

import numpy as np
import pytest
import stim

ROOT = pathlib.Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples" / "onnxruntime"
MODULES = ("decoder", "onnx_graph", "train")
sys.path.insert(0, str(ROOT / "verify"))
import weights_format  # noqa: E402


@pytest.fixture(scope="module")
def example(tmp_path_factory):
    """(train, decoder) as modules, with freshly trained weights in a temporary directory."""
    # Their names are common ones, so they leave sys.modules again.
    kept = {n: sys.modules.pop(n) for n in MODULES if n in sys.modules}
    sys.path.insert(0, str(EXAMPLE))
    try:
        train, decoder = importlib.import_module("train"), importlib.import_module("decoder")
    finally:
        sys.path.remove(str(EXAMPLE))
        for n in MODULES:
            sys.modules.pop(n, None)
        sys.modules.update(kept)
    decoder.WEIGHTS = tmp_path_factory.mktemp("weights") / "weights.npz"
    train.STEPS = 600
    with pytest.MonkeyPatch.context() as m:
        m.setattr(sys, "argv", ["train.py", "--out", str(decoder.WEIGHTS)])
        train.main()
    return train, decoder


def compiled(example, basis, shots=4000):
    train, decoder = example
    circ = train.circuit(basis)
    dets, obs = circ.compile_detector_sampler(seed=7).sample(shots, separate_observables=True, bit_packed=True)
    d = decoder.decoder.compile_decoder_for_dem(dem=circ.detector_error_model(decompose_errors=True))
    return (lambda a: d.decode_shots_bit_packed(bit_packed_detection_event_data=a)), dets, obs


@pytest.mark.parametrize("basis", ["x", "z"])
def test_it_decodes_each_shot_on_its_own(example, basis):
    decode, dets, obs = compiled(example, basis)
    pred = decode(dets)
    assert pred.dtype == np.uint8 and pred.shape == obs.shape
    assert (pred != obs).mean() < 0.75 * (obs != 0).mean()  # the all-zeros decoder's failures
    order = np.random.default_rng(1).permutation(len(dets))
    assert (decode(dets[order]) == pred[order]).all()
    for size in (1, 7, 350):
        assert (np.vstack([decode(dets[i:i + size]) for i in range(0, 700, size)]) == pred[:700]).all()
    assert decode(dets[:0]).shape == (0, 1)


@pytest.mark.skipif(not os.path.isdir("/proc/self/task"), reason="counts threads in /proc")
def test_onnxruntime_starts_no_thread(example):
    decode, dets, _ = compiled(example, "x")
    before = len(os.listdir("/proc/self/task"))
    decode, _, _ = compiled(example, "x")
    decode(dets)
    assert len(os.listdir("/proc/self/task")) == before


def test_the_weights_are_a_submittable_file_of_integers(example):
    _, decoder = example
    assert weights_format.problem("weights.npz", decoder.WEIGHTS.read_bytes()) is None
    with np.load(decoder.WEIGHTS, allow_pickle=False) as f:
        assert len(f.files) == 8 and all(f[n].dtype == np.int32 for n in f.files)


def test_it_refuses_what_it_cannot_decode_exactly(example):
    _, decoder = example
    with pytest.raises(ValueError, match="no network for this"):
        decoder.decoder.compile_decoder_for_dem(dem=stim.DetectorErrorModel("error(0.1) D0 L0"))
    w = {"w0": np.ones((3, 2)), "b0": np.zeros(2), "w1": np.ones((2, 1)), "b1": np.zeros(1)}
    decoder.session(w)
    for bad in ({"w0": np.full((3, 2), 0.5)}, {"w1": np.full((2, 1), 2.0**22)}):
        with pytest.raises(ValueError, match="exact"):
            decoder.session(w | bad)


def test_it_builds_an_attention_and_a_convolution_network_with_float_weights(example):
    """Every kind of attribute and weight, in a network whose results do not depend on the batch."""
    _, decoder = example
    rng = np.random.default_rng(3)
    w = {"embed": rng.normal(0, 0.3, (24, 4 * 16)), "tokens": np.array([0, 4, 16]), "key": rng.normal(0, 0.3, (16, 16)),
         "scale": np.ones(16), "kernel": rng.normal(0, 0.3, (2, 4, 3)), "flat": np.array([0, -1]),
         "out": rng.normal(0, 0.3, (2 * 16, 3))}
    network = decoder.model(
        nodes=[("MatMul", ["dets", "embed"], "e"), ("Reshape", ["e", "tokens"], "x"),
               ("LayerNormalization", ["x", "scale"], "n", {"axis": -1, "epsilon": 1e-5}),
               ("MatMul", ["n", "key"], "k"), ("Transpose", ["n"], "nt", {"perm": [0, 2, 1]}),
               ("MatMul", ["k", "nt"], "a"), ("Softmax", ["a"], "p", {"axis": -1}), ("MatMul", ["p", "n"], "y"),
               ("Conv", ["y", "kernel"], "c", {"pads": [1, 1], "auto_pad": "NOTSET"}),
               ("LeakyRelu", ["c"], "r", {"alpha": 0.1}), ("Reshape", ["r", "flat"], "f"), ("MatMul", ["f", "out"], "logits")],
        weights=w, inputs={"dets": ["shots", 24]}, outputs={"logits": ["shots", 3]})
    options = decoder.onnxruntime.SessionOptions()
    options.intra_op_num_threads = options.inter_op_num_threads = 1
    session = decoder.onnxruntime.InferenceSession(network, options, providers=["CPUExecutionProvider"])
    dets = (rng.random((300, 24)) < 0.2).astype(np.float32)

    def run(a):
        return session.run(["logits"], {"dets": a})[0]
    whole = run(dets)
    assert whole.shape == (300, 3) and np.unique(whole > 0).size == 2
    order = rng.permutation(300)
    # Predictions, not logits: a CPU on which the last bit of a sum moves is not a fault of the builder.
    assert ((run(dets[order]) > 0) == (whole[order] > 0)).all()
    for size in (1, 7, 64):
        assert ((np.vstack([run(dets[i:i + size]) for i in range(0, 300, size)]) > 0) == (whole > 0)).all()


def float_networks(rng, n=120):
    """{name: (nodes, weights)} of four kinds of network with ordinary float weights, for n detectors and one observable."""
    def g(*shape):
        return rng.normal(0, 0.1, shape)
    plain = [("MatMul", ["dets", "w0"], "a0"), ("Add", ["a0", "b0"], "c0"), ("Relu", ["c0"], "h0"),
             ("MatMul", ["h0", "w1"], "a1"), ("Add", ["a1", "b1"], "c1"), ("Relu", ["c1"], "h1"), ("MatMul", ["h1", "out"], "logits")]
    same = {"pads": [1, 1, 1, 1]}
    convolution = [("Reshape", ["dets", "grid"], "x"), ("Conv", ["x", "k0"], "c0", same), ("Relu", ["c0"], "h0"),
                   ("Conv", ["h0", "k1"], "c1", same), ("Relu", ["c1"], "h1"), ("Flatten", ["h1"], "f"), ("MatMul", ["f", "out"], "logits")]
    attention = [("Reshape", ["dets", "tokens"], "x"), ("MatMul", ["x", "embed"], "e"), ("Add", ["e", "place"], "t"),
                 ("MatMul", ["t", "query"], "q"), ("MatMul", ["t", "key"], "k"), ("Transpose", ["k"], "kt", {"perm": [0, 2, 1]}),
                 ("MatMul", ["q", "kt"], "s"), ("Softmax", ["s"], "p", {"axis": -1}), ("MatMul", ["p", "t"], "y"),
                 ("LayerNormalization", ["y", "scale"], "l", {"axis": -1}), ("Flatten", ["l"], "f"), ("MatMul", ["f", "out"], "logits")]
    recurrent = [("Reshape", ["dets", "rounds"], "x"), ("Transpose", ["x"], "xt", {"perm": [1, 0, 2]}),
                 ("GRU", ["xt", "w", "r", "b"], "y", {"hidden_size": 64}), ("Transpose", ["y"], "yt", {"perm": [2, 0, 1, 3]}),
                 ("Flatten", ["yt"], "f"), ("MatMul", ["f", "out"], "logits")]
    return {
        "plain layers": (plain, {"w0": g(n, 256), "b0": g(256), "w1": g(256, 128), "b1": g(128), "out": g(128, 1)}),
        "convolution": (convolution, {"grid": np.array([-1, 1, 10, 12]), "k0": g(32, 1, 3, 3), "k1": g(32, 32, 3, 3),
                                      "out": g(32 * 120, 1)}),
        "attention": (attention, {"tokens": np.array([-1, 24, 5]), "embed": g(5, 64), "place": g(24, 64), "query": g(64, 64),
                                  "key": g(64, 64), "scale": np.ones(64), "out": g(24 * 64, 1)}),
        "recurrent": (recurrent, {"rounds": np.array([-1, 6, 20]), "w": g(1, 192, 20), "r": g(1, 192, 64), "b": g(1, 384),
                                  "out": g(6 * 64, 1)}),
    }


def processor():
    """This machine's processor, and whether it has AVX-512: onnxruntime picks its code by that."""
    try:
        info = pathlib.Path("/proc/cpuinfo").read_text()
    except OSError:
        return "unknown processor"
    name = next((line.split(":", 1)[1].strip() for line in info.splitlines() if line.startswith("model name")), "unknown processor")
    return f"{name}, {'with' if 'avx512f' in info else 'without'} AVX-512"


@pytest.mark.parametrize("kind", ["plain layers", "convolution", "attention", "recurrent"])
def test_onnxruntime_gives_the_same_bits_in_any_batch(example, kind, capsys):
    """The advice in examples/onnxruntime/decoder.py, to run float sums in onnxruntime, rests on this (issue #396). If it fails,
    the advice does not hold on that processor: change the advice, not the evaluator's second decode."""
    _, decoder = example
    rng = np.random.default_rng(396)
    nodes, weights = float_networks(rng)[kind]
    options = decoder.onnxruntime.SessionOptions()
    options.intra_op_num_threads = options.inter_op_num_threads = 1
    network = decoder.model(nodes, weights, inputs={"dets": ["shots", 120]}, outputs={"logits": ["shots", 1]})
    session = decoder.onnxruntime.InferenceSession(network, options, providers=["CPUExecutionProvider"])
    dets = (rng.random((3000, 120)) < 0.1).astype(np.float32)

    def run(a):
        return session.run(["logits"], {"dets": a})[0].view(np.int32)
    with capsys.disabled():
        print(f"\n{kind} on {processor()}")
    whole = run(dets)
    assert np.unique(whole).size > 2000  # the outputs are ordinary floats that could round differently
    for _ in range(5):
        pick = rng.choice(3000, 300, replace=False)  # what the evaluator decodes again
        assert np.array_equal(run(dets[pick]), whole[pick]), processor()
    for size in (1, 2, 3, 7, 64, 256):
        m = min(3000, 200 * size)
        assert np.array_equal(np.vstack([run(dets[i:min(m, i + size)]) for i in range(0, m, size)]), whole[:m]), (size, processor())
