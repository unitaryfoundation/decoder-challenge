# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: tests/test_envelope_schema.py
#   commit: 07896f457333dfe81903334aed01090c5ecc182a
#   adapted: a decoder envelope as the fixture, and the decoder rule of the schema itself; the verifier case dropped
"""The vendored envelope schema: pinned, byte-for-byte the common one, and fully understood by the validator."""

import copy
import json

import pytest

import envelope_schema as E

ENV = {"schema_version": "0.1.0", "challenge_id": "qec.decoder", "challenge_version": "0.1.0-draft",
       "track_id": "qldpc-memory", "task_ids": ["qldpc-memory.72-12-6@0.1.0-draft"], "submission_id": "s",
       "authors": ["@a"], "training_regime": "general",
       "artifact": {"kind": "sinter-decoder", "path": "decoder.py", "sha256": "a" * 64},
       "provenance": {"source_repository": "r", "source_revision": "v"}}


def test_the_vendored_schema_matches_its_pin_and_uses_only_known_keywords():
    assert E.load()["title"] == "Common Challenge Submission Envelope"


def test_a_drifted_schema_is_refused(tmp_path, monkeypatch):
    (tmp_path / "PINS.json").write_text(json.dumps({"submission.schema.json": "0" * 64}))
    (tmp_path / "submission.schema.json").write_text((E.SCHEMAS / "submission.schema.json").read_text())
    monkeypatch.setattr(E, "SCHEMAS", tmp_path)
    with pytest.raises(E.SchemaError, match="does not match its pin"):
        E.load()


def test_an_unsupported_keyword_is_refused():
    with pytest.raises(E.SchemaError, match="unsupported"):
        E._check_keywords({"type": "object", "properties": {"a": {"oneOf": []}}})


@pytest.mark.parametrize("mutate, needle", [
    (lambda e: e.pop("provenance"), "$.provenance is required"),
    (lambda e: e.update(task_ids=["no-version"]), "$.task_ids[0] does not match"),
    (lambda e: e.update(authors=[]), "$.authors needs at least 1"),
    (lambda e: e["artifact"].update(sha256="xyz"), "$.artifact.sha256 does not match"),
    (lambda e: e["provenance"].update(agent_model=5), "$.provenance.agent_model must be of type string"),
    (lambda e: e.update(schema_version=1), "$.schema_version must be of type string"),
    (lambda e: e.pop("training_regime"), "$.training_regime is required"),
    (lambda e: e["artifact"].update(oci_image="ghcr.io/x"), "$.artifact.oci_image is not allowed"),
])
def test_schema_errors_are_specific(mutate, needle):
    assert E.errors(ENV, E.load()) == []
    bad = copy.deepcopy(ENV)
    mutate(bad)
    assert any(needle in m for m in E.errors(bad, E.load()))
