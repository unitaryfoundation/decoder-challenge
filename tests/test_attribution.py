# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: tests/test_attribution.py
#   commit: 07896f457333dfe81903334aed01090c5ecc182a
#   adapted: header only
"""Attribution rules: authors are people's @handles, agent_model is the assisting model."""

import json

import attribution
import check_authorship


def test_model_aliases_are_canonicalised_by_case_and_separator():
    assert attribution.canonical_model("Mimo-V2.6-Flash") == "MiMo-V2.6-Flash"
    assert attribution.canonical_model("MiMo v2.6 flash") == "MiMo-V2.6-Flash"
    assert attribution.canonical_model("GLM 5.3 Flash") == "GLM-5.3-Flash"
    assert attribution.canonical_model("Deepseek V4 Flash 0731") == "DeepSeek V4 Flash 0731"
    assert attribution.canonical_model("OpenAI 5.6 Sol") == "GPT-5.6 Sol"
    assert attribution.canonical_model("Xiaomi Mimo-V2.5") == "Xiaomi MiMo-V2.5"
    assert attribution.canonical_model("human") == "human"


def test_ensemble_is_normalised_and_deduplicated():
    assert attribution.canonical_model("Claude Sonnet 5.5, Claude Opus 5.5") == "Claude Opus 5.5, Claude Sonnet 5.5"
    assert attribution.canonical_model(["Mimo-V2.6-Flash", "Claude Opus 5.5"]) == [
        "Claude Opus 5.5",
        "MiMo-V2.6-Flash",
    ]
    assert attribution.canonical_model("Beam 1.0 + Beam 1.0") == "Beam 1.0"


def test_harness_suffix_moves_to_a_hint_not_the_model():
    assert attribution.canonical_model("Claude Fable 5.2 (Claude Code)") == "Claude Fable 5.2"
    assert attribution.model_harness_hint("Claude Fable 5.2 (Claude Code)") == "Claude Code"
    assert attribution.model_harness_hint("MiMo-V2.6-Flash (OpenCode agent harness)") == "OpenCode agent harness"
    assert attribution.model_harness_hint("Claude Fable 5.2") is None
    assert attribution.canonical_model("Claude Fable 5.1 (Claude Code) working for @vprusso") == "Claude Fable 5.1"


def test_model_canonicality_and_version_checks():
    assert attribution.model_is_canonical("Claude Opus 4.8")
    assert attribution.model_is_canonical(["Claude Opus 5.5", "GPT-6"])
    assert not attribution.model_is_canonical("Claude Opus 4.8 (Claude Code)")
    assert attribution.model_suggestion("Mimo-V2.6-Flash") == "MiMo-V2.6-Flash"
    assert attribution.model_versioned("Claude Opus 4.8")
    assert not attribution.model_versioned("Claude")
    assert attribution.model_versioned("human")


def test_author_problem_rejects_model_and_tool_names():
    assert attribution.author_problem("@vprusso") is None
    assert attribution.author_problem("Kasai, Kenta") is None
    assert attribution.author_problem("Claude Opus 5") is not None
    assert attribution.author_problem("GPT-6 Astra") is not None
    assert attribution.author_problem("autoresearch") is not None
    assert attribution.author_problem("Antigravity CLI") is not None
    assert attribution.author_problem("Beam 1.0") is not None


def test_author_problem_rejects_handles_that_name_a_model_or_tool():
    for handle in ("@claude", "@Claude-Code", "@GPT-6", "@Claude-Opus-5", "@chatgpt", "@codex"):
        assert attribution.author_problem(handle) is not None, handle
    for handle in ("@vprusso", "@farlab", "@mathysrennela", "@zed", "@agent-smith"):
        assert attribution.author_problem(handle) is None, handle


def test_handle_follows_github_login_rules():
    for ok in ("@a", "@alice", "@Alice-B", "@a1-b2-c3", "@" + "a" * 39):
        assert attribution.HANDLE.fullmatch(ok), ok
    for bad in ("alice", "@", "@-alice", "@alice-", "@al--ice", "@al ice", "@al_ice", "@al.ice", "@" + "a" * 40):
        assert not attribution.HANDLE.fullmatch(bad), bad


def _envelope(authors, **prov):
    return {
        "submission_id": "x",
        "authors": authors,
        "provenance": {"source_repository": "https://example.org/r", "source_revision": "0" * 40, **prov},
    }


def test_check_authorship_main_refuses_bad_model_and_model_author(tmp_path):
    sub = tmp_path / "submissions" / "alice-bp"
    sub.mkdir(parents=True)
    path = sub / "submission.json"
    path.write_text(json.dumps(_envelope(["@alice", "Claude Opus 5"], agent_model="Mimo-V2.6-Flash")))
    assert check_authorship.main(["--author", "alice", str(sub)]) == 1
    path.write_text(json.dumps(_envelope(["@alice", "Claude Opus 5"], agent_model="MiMo-V2.6-Flash")))
    assert check_authorship.main(["--author", "alice", str(sub)]) == 1
    path.write_text(json.dumps(_envelope(["@alice"], agent_model="MiMo-V2.6-Flash")))
    assert check_authorship.main(["--author", "alice", str(sub)]) == 0
    assert check_authorship.main(["--author", "alice", str(path)]) == 0


def test_attribution_violation_checks_envelope_fields():
    assert check_authorship.attribution_violation(_envelope(["@alice"])) is None
    assert check_authorship.attribution_violation(_envelope(["@alice"], agent_model="Claude Opus 4.8")) is None
    bad_model = _envelope(["@alice"], agent_model="Mimo-V2.6-Flash")
    assert "not canonical" in check_authorship.attribution_violation(bad_model)
    suffixed = _envelope(["@alice"], agent_model="Claude Opus 4.8 (Claude Code)")
    assert "provenance.agent_harness" in check_authorship.attribution_violation(suffixed)
    unversioned = _envelope(["@alice"], agent_model="Claude")
    assert "names no version" in check_authorship.attribution_violation(unversioned)
    bad_author = _envelope(["@alice", "Claude Opus 5"], agent_model="Claude Opus 5")
    assert check_authorship.attribution_violation(bad_author).startswith("authors:")
    legacy = _envelope(["@alice"], model="Claude Opus 4.8")
    assert "provenance.agent_model" in check_authorship.attribution_violation(legacy)
    legacy_harness = _envelope(["@alice"], harness="Claude Code")
    assert "provenance.agent_harness" in check_authorship.attribution_violation(legacy_harness)
