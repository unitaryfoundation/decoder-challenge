# Decoder Challenge

An open, automatically evaluated leaderboard for quantum error-correction decoders. A submission is a decoder, a `sinter.Decoder` in pure Python. The evaluator runs it in an isolated container on fresh shots of pinned memory experiments, and ranks it by block logical failure rate.

**Status: under construction.** Nothing here is open for submissions yet. The first step is the go/no-go check: the hardened container must block a suite of hostile decoders on GitHub Actions before anything else is built.

Licensed under the [Apache License 2.0](LICENSE).
