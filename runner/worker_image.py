"""The worker image: which one a run uses, and what it was built from.

    python3 runner/worker_image.py prepare [--or-build] [--tag TAG]   # pull the pinned image, or build it
    python3 runner/worker_image.py build --tag TAG [--revision SHA]   # build it from this tree
    python3 runner/worker_image.py source                             # the digest of this tree's image sources
    python3 runner/worker_image.py summary --image TAG                # after a push: its digest and the pin

`worker_image` in suite/suite.json is null, or names a published image by registry digest together with
the digest of the sources it was built from:

    {"reference": "ghcr.io/unitaryfoundation/decoder-challenge/worker@sha256:...", "source_sha256": "..."}

`prepare` is what official.yml, preflight.yml, measure.yml and the contributor CLI run. While the field is
null it builds container/Dockerfile. Once the field is set it pulls exactly that digest, and fails if the
image cannot be pulled, was built from other sources than this tree's, or is not labelled with them. It
builds instead only with --or-build, which is for a contributor's own machine and never for a workflow.

tests.yml and gonogo.yml never call this: they build the pull request's own tree, to test changes to it.
Standard library only, so it runs before any environment is installed.
"""

import argparse
import hashlib
import json
import pathlib
import platform
import re
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
IMAGE = "decoder-challenge-worker:local"  # runner/sandbox.py IMAGE, which this cannot import: it needs numpy
REPOSITORY = "ghcr.io/unitaryfoundation/decoder-challenge/worker"
SOURCE_LABEL = "io.github.unitaryfoundation.decoder-challenge.source-sha256"
# What the image is built from: the Dockerfile, and every file it copies. Named one by one, so that nothing else
# under container/ (a stray local file, or requirements.in, which is not copied) makes a pinned image stale.
# tests/test_worker_image.py fails if the Dockerfile copies a file that is not here.
SOURCES = ("container/Dockerfile", "container/requirements.txt", "runner/worker.py")
PULL_TRIES = 3
PULL_WAIT_S = 10


def source_digest(root=ROOT):
    """SHA-256 over the path and SHA-256 of each file of SOURCES, in that order."""
    h = hashlib.sha256()
    for rel in SOURCES:
        h.update(f"{rel}\0{hashlib.sha256((pathlib.Path(root) / rel).read_bytes()).hexdigest()}\n".encode())
    return h.hexdigest()


def pinned(root=ROOT):
    """The `worker_image` of suite/suite.json, or None while no image is pinned. Malformed is an error."""
    pin = json.loads((pathlib.Path(root) / "suite" / "suite.json").read_text()).get("worker_image")
    if pin is None:
        return None
    if not isinstance(pin, dict) or set(pin) != {"reference", "source_sha256"}:
        raise SystemExit("suite/suite.json: worker_image must be null, or hold reference and source_sha256 only")
    if not re.fullmatch(re.escape(REPOSITORY) + r"@sha256:[0-9a-f]{64}", str(pin["reference"])):
        raise SystemExit(f"suite/suite.json: worker_image.reference must be {REPOSITORY}@sha256:<64 hex digits>")
    if not re.fullmatch(r"[0-9a-f]{64}", str(pin["source_sha256"])):
        raise SystemExit("suite/suite.json: worker_image.source_sha256 must be 64 hex digits")
    return pin


def stale(root=ROOT):
    """Why the pinned image is not this tree's, or None if it is, or if none is pinned."""
    pin = pinned(root)
    if pin is None or pin["source_sha256"] == source_digest(root):
        return None
    return ("the worker image pinned in suite/suite.json was built from other sources: one of "
            f"{', '.join(SOURCES)} has changed since (pinned {pin['source_sha256']}, now {source_digest(root)}). "
            "Set worker_image to null in the change that edits them; once it is merged, publish a new image "
            "with .github/workflows/publish-image.yml and pin that one (CONTRIBUTING.md, \"The worker image\").")


def _inspect(image, template):
    p = subprocess.run(["docker", "image", "inspect", "-f", template, image], capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else ""


def registry_references(image):
    """The digests under which Docker knows ``image`` in the published repository. Docker may also list
    a digest under the local name, for an image built here, which no registry holds."""
    known = json.loads(_inspect(image, "{{json .RepoDigests}}") or "null") or []
    return [r for r in known if r.startswith(REPOSITORY + "@sha256:")]


def registry_digest(image):
    """The pinned reference if ``image`` is that very image, else None: it was built locally."""
    pin = pinned()
    return pin["reference"] if pin and pin["reference"] in registry_references(image) else None


def build(tag, revision=None):
    labels = [f"{SOURCE_LABEL}={source_digest()}"]
    if revision:
        labels += [f"org.opencontainers.image.revision={revision}",
                   "org.opencontainers.image.source=https://github.com/unitaryfoundation/decoder-challenge"]
    flags = [a for label in labels for a in ("--label", label)]
    if subprocess.run(["docker", "build", "-t", tag, *flags, "-f", "container/Dockerfile", "."], cwd=ROOT).returncode != 0:
        raise SystemExit("docker build of the worker image failed")


def pull(pin, tag):
    """Pull the pinned image and tag it. Returns why it could not be used, or None."""
    problem = stale()
    if problem:
        return problem
    ref = pin["reference"]
    for left in reversed(range(PULL_TRIES)):
        if subprocess.run(["docker", "pull", "--platform", "linux/amd64", ref]).returncode == 0:
            break
        if not left:
            return f"cannot pull the pinned worker image {ref}"
        time.sleep(PULL_WAIT_S)
    label = _inspect(ref, f'{{{{index .Config.Labels "{SOURCE_LABEL}"}}}}')
    if label != pin["source_sha256"]:
        return f"{ref} is labelled with sources {label or 'unknown'}, not the pinned {pin['source_sha256']}"
    if subprocess.run(["docker", "tag", ref, tag]).returncode != 0 or registry_digest(tag) != ref:
        return f"could not tag {ref} as {tag}"
    return None


def prepare(tag, or_build=False):
    pin = pinned()
    if pin is None:
        print("no worker image is pinned in suite/suite.json: building it from this tree", flush=True)
        return build(tag)
    if or_build and platform.machine().lower() not in ("x86_64", "amd64"):
        problem = f"the pinned worker image is linux/amd64 and this machine is {platform.machine()}"
    else:
        problem = pull(pin, tag)
    if problem is None:
        print(f"{tag} is the pinned {pin['reference']}", flush=True)
        return None
    if not or_build:
        raise SystemExit(f"{problem}\nThe run stops here: it never builds an image in place of the pinned one.")
    print(f"warning: {problem}\nBuilding it from this tree instead, unlike an official run.", flush=True)
    return build(tag)


def suite_entry(reference, source):
    """The `worker_image` lines of suite/suite.json, in the file's own format."""
    entry = json.dumps({"worker_image": {"reference": reference, "source_sha256": source}}, indent=1)
    return entry[2:-2] + ","


def summary(image):
    """The published image's digest and the edit that pins it. Run it only after `docker push` succeeded: with
    Docker's containerd store, a tag in the published repository lists its digest before it is pushed."""
    refs = registry_references(image)
    if len(refs) != 1:
        raise SystemExit(f"{image}: expected one digest in {REPOSITORY}, found {refs}; was it pushed?")
    source = _inspect(image, f'{{{{index .Config.Labels "{SOURCE_LABEL}"}}}}')
    if source != source_digest():
        raise SystemExit(f"{image} is labelled with sources {source or 'unknown'}, not this tree's {source_digest()}")
    return (f"## Worker image published\n\n`{refs[0]}`\n\n"
            "To pin it, open a pull request that replaces the `worker_image` entry of `suite/suite.json` with:\n\n"
            f"```json\n{suite_entry(refs[0], source)}\n```\n\n"
            "and re-pins the manifest: `python verify/check_validator_integrity.py --update`. "
            "See `CONTRIBUTING.md`, \"The worker image\".\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare", help="pull the pinned image, or build it while none is pinned")
    p.add_argument("--tag", default=IMAGE)
    p.add_argument("--or-build", action="store_true",
                   help="build locally if the pinned image cannot be used; for a contributor's machine only")
    p = sub.add_parser("build", help="build the image from this tree")
    p.add_argument("--tag", default=IMAGE)
    p.add_argument("--revision", help="the commit to label the image with")
    sub.add_parser("source", help="print the digest of the image's sources in this tree")
    p = sub.add_parser("summary", help="print a pushed image's digest and the suite/suite.json edit that pins it")
    p.add_argument("--image", required=True)
    args = ap.parse_args(argv)
    if args.cmd == "prepare":
        prepare(args.tag, args.or_build)
    elif args.cmd == "build":
        build(args.tag, args.revision)
    elif args.cmd == "source":
        print(source_digest())
    else:
        print(summary(args.image))
    return 0


if __name__ == "__main__":
    sys.exit(main())
