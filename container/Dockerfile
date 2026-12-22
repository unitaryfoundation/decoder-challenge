# The worker image: a pinned interpreter and hash-locked packages, plus the
# worker. The submission, the task inputs and the output directory are
# mounted read-only (or, for /out, read-write) at run time.
# The digest is the multi-platform index the tag named when it was pinned.
FROM python:3.12.8-slim-bookworm@sha256:2199a62885a12290dc9c5be3ca0681d367576ab7bf037da120e564723292a2f0
COPY container/requirements.txt /runner/requirements.txt
RUN pip install --no-cache-dir --require-hashes -r /runner/requirements.txt
COPY runner/worker.py /runner/worker.py
# numba caches JIT output on disk; the root is read-only, so the cache lives in /tmp.
ENV PYTHONDONTWRITEBYTECODE=1 MPLCONFIGDIR=/tmp NUMBA_CACHE_DIR=/tmp/numba HOME=/tmp
USER 65534:65534
WORKDIR /out
