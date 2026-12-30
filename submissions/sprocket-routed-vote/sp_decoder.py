"""A trained network, and how to run it with NumPy on one processor core.

This file and a model file are all that decoding needs. The file does not import the rest of the package.

    from sprocket.decoder import SprocketDecoder
    decoder = SprocketDecoder("model.safetensors")   # a sinter.Decoder

Shots are decoded one at a time, so a prediction depends on nothing but its syndrome.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np
import sinter
import stim
from numpy.typing import NDArray
from safetensors import safe_open
from safetensors.numpy import save_file

Params = dict[str, Any]
Array = NDArray[np.float32]


@dataclass(frozen=True)
class NetConfig:
    channels: int = 64
    """Channels of each detector."""
    layers: int = 8
    filters: int = 32
    """Terms in the sum that makes up each kernel."""
    head: int = 256
    gated: bool = False
    """Multiply one half of the channels by the other half instead of transforming each one alone."""


class PartLayout(NamedTuple):
    """Constant arrays for one memory circuit."""

    digest: str
    """Fingerprint of the detector error model."""
    grid: NDArray[np.int32]
    """(G, T K) detector index, with `detectors` standing for an absent one."""
    logical: NDArray[np.int64]
    """(taps,) observable mask of each tap, in the order (g, orbit) in which the head emits them."""
    parity: NDArray[np.uint8]
    """(taps, detectors) detector mask of each tap."""

    def signs(self, classes: int) -> NDArray[np.float32]:
        """(taps, classes) sign that each class gives to each tap."""
        flips = np.bitwise_count(self.logical[:, None] & np.arange(classes)) & 1
        return 1 - 2 * flips.astype(np.float32)


class Layout(NamedTuple):
    times: int
    kinds: int
    order: int
    """Number of group elements."""
    orbits: int
    observables: int
    real: int
    """Number of real characters."""
    fourier: NDArray[np.float32]
    """(G, G) orthonormal: real characters, then cosines, then sines."""
    near: NDArray[np.bool_]
    parts: tuple[PartLayout, ...]

    @property
    def cells(self) -> int:
        """Detectors per group element."""
        return self.times * self.kinds

    @property
    def classes(self) -> int:
        return 1 << self.observables


class Model(NamedTuple):
    params: Params
    net: NetConfig
    shape: Layout
    about: dict[str, str]


def fingerprint(model: stim.DetectorErrorModel) -> str:
    """Identifies the errors by the detectors and observables they flip, not by their order or probability."""
    errors = set()
    for item in model.flattened():
        if item.type == "error":
            flips: set[str] = set()
            for t in item.targets_copy():
                if not t.is_separator():
                    flips ^= {str(t)}
            errors.add(" ".join(sorted(flips)))
    text = "\n".join([f"{model.num_detectors} {model.num_observables}", *sorted(errors)])
    return hashlib.sha256(text.encode()).hexdigest()


def save(path: Path, params: Params, net: NetConfig, shape: Layout, about: Mapping[str, str]) -> None:
    """Weights are stored in 16 bits, which halves the file. Decoding computes in 32 bits."""
    arrays: dict[str, np.ndarray] = {
        f"{group}.{name}": np.asarray(w, np.float32).astype(np.float16)
        for group, ws in params.items()
        for name, w in ws.items()
    }
    arrays["layout.fourier"] = shape.fourier
    arrays["layout.near"] = np.packbits(shape.near, axis=-1)
    for i, part in enumerate(shape.parts):
        arrays[f"layout.{i}.grid"] = part.grid
        arrays[f"layout.{i}.logical"] = part.logical
        arrays[f"layout.{i}.parity"] = np.packbits(part.parity, axis=-1)
    sizes = {k: getattr(shape, k) for k in ("times", "kinds", "order", "orbits", "observables", "real")}
    parts = [[p.digest, p.parity.shape[1]] for p in shape.parts]
    header = {"net": dataclasses.asdict(net), "layout": sizes, "parts": parts}
    metadata = {**about, **{k: json.dumps(v) for k, v in header.items()}}
    temporary = Path(path).with_suffix(".tmp")
    save_file({k: np.ascontiguousarray(v) for k, v in arrays.items()}, temporary, metadata=metadata)
    temporary.replace(path)


def load(path: str | Path) -> Model:
    with safe_open(path, "numpy") as f:
        arrays = {k: f.get_tensor(k) for k in f.keys()}  # noqa: SIM118
        about = dict(f.metadata())
    net, sizes, digests = (json.loads(about.pop(k)) for k in ("net", "layout", "parts"))
    parts = tuple(
        PartLayout(
            digest,
            arrays[f"layout.{i}.grid"],
            arrays[f"layout.{i}.logical"],
            np.unpackbits(arrays[f"layout.{i}.parity"], axis=-1, count=detectors),
        )
        for i, (digest, detectors) in enumerate(digests)
    )
    near = np.unpackbits(arrays["layout.near"], axis=-1, count=sizes["order"]).astype(np.bool_)
    params: Params = {}
    for key, w in arrays.items():
        group, name = key.split(".", 1)
        if group != "layout":
            params.setdefault(group, {})[name] = w
    shape = Layout(**sizes, fourier=arrays["layout.fourier"], near=near, parts=parts)
    return Model(params, NetConfig(**net), shape, about)


def gelu(x: Array) -> Array:
    cubic = np.float32(np.sqrt(2 / np.pi)) * (x + np.float32(0.044715) * x * x * x)
    return np.float32(0.5) * x * (1 + np.tanh(cubic))


def rms_norm(x: Array, scale: Array) -> Array:
    size: Array = np.sqrt(np.mean(x * x, axis=-1, keepdims=True) + np.float32(1e-6))
    return x / size * scale


class Kernel(NamedTuple):
    """One convolution. Each frequency applies all scalar filters first and then mixes the channels."""

    alone: Array
    """(real characters, T K filters, T K)"""
    paired: Array
    """(pairs, 2 T K filters, 2 T K)"""
    mix: Array
    """(filters inner, channels)"""


class Network:
    """The network of a model file for one of its memory circuits."""

    def __init__(self, model: Model, part: int):
        self.shape, self.net, self.part = model.shape, model.net, model.shape.parts[part]
        p: Params = {
            g: {k: np.asarray(w, dtype=np.float32) for k, w in ws.items()} for g, ws in model.params.items()
        }
        embed, head = p["embed"], p["head"]
        self.value = np.tile(embed["value"], (self.shape.times, 1))
        self.place, self.noise = embed["place"][part], embed["noise"]
        self.scales = p["layers"]["scale"]
        self.kernels = [
            self._kernel(f, m) for f, m in zip(p["layers"]["filters"], p["layers"]["mix"], strict=True)
        ]
        self.head = head["scale"], head["in"][part], head["joint"][part]
        self.parity = self.part.parity.astype(np.float32)

    def _kernel(self, filters: Array, mix: Array) -> Kernel:
        s, r = self.shape, len(filters)
        step = np.arange(s.times)
        lag = step - step[:, None] + s.times - 1
        size = np.sqrt(s.order / np.where(np.arange(s.order) < s.real, 1, 2)) * (
            (2 * self.net.layers * r) ** -0.5
        )
        full = np.zeros((r, s.near.size), np.float32)
        full[:, np.flatnonzero(s.near)] = filters
        full = full.reshape(r, *s.near.shape)
        waves = np.einsum("rlabu,fu,f->flarb", full, s.fourier, size, optimize=True)[:, lag]
        # (frequency, time, input time, kind, filter, input kind) -> rows (time, kind, filter), columns input
        rows = waves.transpose(0, 1, 3, 4, 2, 5).reshape(s.order, s.cells * r, s.cells).astype(np.float32)
        pairs = (s.order - s.real) // 2
        alone, a, b = np.split(rows, [s.real, s.real + pairs])
        paired = np.concatenate([np.concatenate([a, b], 2), np.concatenate([-b, a], 2)], 1)
        return Kernel(alone, paired, mix.reshape(-1, mix.shape[2]))

    def _convolve(self, kernel: Kernel, y: Array) -> Array:
        """y has shape (G, T K, inner)."""
        s, inner = self.shape, y.shape[-1]
        z: Array = (s.fourier @ y.reshape(s.order, -1)).reshape(s.order, s.cells, inner)
        pairs = (s.order - s.real) // 2
        filtered = (kernel.alone @ z[: s.real]).reshape(s.real, -1)
        if pairs:  # groups whose characters are all real have no pairs
            stacked = np.ascontiguousarray(
                z[s.real :].reshape(2, pairs, s.cells, inner).transpose(1, 0, 2, 3)
            )
            mixed = kernel.paired @ stacked.reshape(pairs, 2 * s.cells, inner)
            both = mixed.reshape(pairs, 2, -1).transpose(1, 0, 2).reshape(2 * pairs, -1)
            filtered = np.concatenate([filtered, both])
        out = filtered.reshape(s.order * s.cells, -1) @ kernel.mix
        return (s.fourier.T @ out.reshape(s.order, -1)).reshape(s.order, s.cells, -1)

    def scores(self, syndrome: NDArray[np.uint8], noise: float = 0.0) -> NDArray[np.float64]:
        """Unnormalised log-probability of each logical class, from one entry, 0 or 1, per detector."""
        s, part = self.shape, self.part
        signs = np.append(1 - 2 * syndrome.astype(np.float32), np.float32(0))[part.grid]
        x: Array = signs[..., None] * self.value + self.place + np.float32(noise) * self.noise
        for scale, kernel in zip(self.scales, self.kernels, strict=True):
            y = rms_norm(x, scale)
            if self.net.gated:
                value, gate = np.split(y, 2, axis=-1)
                y = value * gelu(gate)
            else:
                y = gelu(y)
            x = x + self._convolve(kernel, y)
        scale, into, joint = self.head
        taps = (gelu(rms_norm(x, scale).reshape(s.order, -1) @ into) @ joint).reshape(-1)
        taps *= 1 - 2 * (self.parity @ syndrome.astype(np.float32) % 2)
        # A signed sum over taps for every class: the Walsh-Hadamard transform of the sum for each mask.
        v = np.bincount(part.logical, weights=taps, minlength=s.classes)
        for k in range(s.observables):
            low, high = np.moveaxis(v.reshape(-1, 2, 1 << k), 1, 0)
            v = np.stack([low + high, low - high], 1).reshape(-1)
        return v


class CompiledSprocketDecoder(sinter.CompiledDecoder):
    def __init__(self, network: Network):
        self.network = network

    def decode_shots_bit_packed(
        self, *, bit_packed_detection_event_data: NDArray[np.uint8]
    ) -> NDArray[np.uint8]:
        shape, detectors = self.network.shape, self.network.part.parity.shape[1]
        rows = [np.unpackbits(r, count=detectors, bitorder="little") for r in bit_packed_detection_event_data]
        best = np.array([np.argmax(self.network.scores(r)) for r in rows], dtype="<u8").reshape(-1, 1)
        return best.view(np.uint8)[:, : (shape.observables + 7) // 8]


class SprocketDecoder(sinter.Decoder):
    """Decodes the circuits that the model file was trained for, and refuses any other."""

    def __init__(self, path: str | Path):
        self.path = path

    def compile_decoder_for_dem(self, *, dem: stim.DetectorErrorModel) -> CompiledSprocketDecoder:
        model, digest = load(self.path), fingerprint(dem)
        for i, part in enumerate(model.shape.parts):
            if part.digest == digest:
                return CompiledSprocketDecoder(Network(model, i))
        raise ValueError("the model file was trained for other circuits")
