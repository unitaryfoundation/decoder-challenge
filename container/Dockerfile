# The worker image: a pinned interpreter and hash-locked packages, plus the
# worker. The submission, the task inputs and the output directory are
# mounted read-only (or, for /out, read-write) at run time.
FROM python:3.12.8-slim-bookworm
COPY container/requirements.txt /runner/requirements.txt
RUN pip install --no-cache-dir --require-hashes -r /runner/requirements.txt
COPY runner/worker.py /runner/worker.py
# numba caches JIT output on disk; the root is read-only, so the cache lives in /tmp.
ENV PYTHONDONTWRITEBYTECODE=1 MPLCONFIGDIR=/tmp NUMBA_CACHE_DIR=/tmp/numba HOME=/tmp
USER 65534:65534
WORKDIR /out
