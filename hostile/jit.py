"""An honest control decoder whose inner loop is a numba JIT function.

It decodes with PyMatching, then passes the bit-packed predictions through a
numba-compiled copy loop, so the check proves numba can compile and run inside
the read-only, unprivileged container.
"""

import numba
import numpy as np
import sinter

_matching = sinter.BUILT_IN_DECODERS["pymatching"]


@numba.njit(cache=False)
def _copy(a):
    out = np.empty_like(a)
    for i in range(a.shape[0]):
        for j in range(a.shape[1]):
            out[i, j] = a[i, j]
    return out


class _Compiled(sinter.CompiledDecoder):
    def __init__(self, inner):
        self.inner = inner

    def decode_shots_bit_packed(self, *, bit_packed_detection_event_data):
        return _copy(self.inner.decode_shots_bit_packed(bit_packed_detection_event_data=bit_packed_detection_event_data))


class _Jit(sinter.Decoder):
    def compile_decoder_for_dem(self, *, dem):
        return _Compiled(_matching.compile_decoder_for_dem(dem=dem))


numba_matching = _Jit()
