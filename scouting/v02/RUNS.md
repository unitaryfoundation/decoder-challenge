# The long run before v0.2: tuning, confirming and timing the baselines

**Status, 25 December 2026:** the four codes are tuned ([51689233132](https://github.com/unitaryfoundation/decoder-challenge/actions/runs/51689233132)) and today's baselines are timed on them ([51689243096](https://github.com/unitaryfoundation/decoder-challenge/actions/runs/51689243096)). No job failed. The results and picks are in [RANKED.md](RANKED.md). The confirm run of the four codes is skipped, by a maintainer's decision: their picks are used as they are. The color code's runs are not started. Each further step needs a maintainer's approval.

These runs decide two things for each new ranked task of v0.2: which decoder holds the first record, and how many shots an official run decodes. The numbers in `suite/next.json` are estimates until then. This plan joins the runs of [RANKED.md](RANKED.md) (four codes, [#215](https://github.com/unitaryfoundation/decoder-challenge/issues/215)) and [COLOR.md](COLOR.md) (the color code, [#181](https://github.com/unitaryfoundation/decoder-challenge/issues/181)), and where the order differs, this file holds. The two sets share no code, so joining them saves no decoding. It gives one place to approve them, and each chosen decoder is timed once.

| Step | What runs | Jobs | Core-hours | Status |
| --- | --- | ---: | ---: | --- |
| 1. Tune (`scout`) | 10 to 18 decoders per code, on 1,000 shots per basis | 100 | 94, up to about 140 | four codes done (75 core-hours), color code not started |
| 2. Confirm (`confirm`) | the picks of step 1, on 2,000 fresh shots per basis | 100 | 46, up to about 65 | four codes skipped (80 jobs, about 35 core-hours saved), color code needs its picks |
| 3. Time (`timing`) | the reference and the confirmed picks in the worker container, and the v0.1 tasks for the 1x category ([#240](https://github.com/unitaryfoundation/decoder-challenge/issues/240)) | 25, and the v0.1 tasks | about 30, up to 45 | four codes done with today's baselines; the rest needs the confirmed picks |

About 170 core-hours in all, and up to 250. The figures come from the two reports, except the v0.1 part of step 3, a rough guess of 5 to 10 core-hours. At most 20 jobs of a run go at once, so step 1 takes at least five hours. Pull-request checks and official runs may have to wait for a runner meanwhile, so do not start a step while an official run is waiting.

## Step 1: tune

```sh
gh workflow run scout.yml --ref claude/v02-long-run -f stage=scout -f config=scout_color   # not started
gh workflow run scout.yml --ref main -f stage=scout -f config=scout_ranked   # done
```

Runs on one branch go one at a time. Do not start another on a branch where one is already waiting: GitHub would cancel the waiting one.

## Step 2: confirm

This step is skipped for the four codes, whose picks are under `confirm` in `freeze/scout_ranked.json`. Those of the color code go in `freeze/scout_color.json` after its tuning. Start each with `-f stage=confirm`, from this branch until it is merged. The shots are fresh, because the counts of step 1 favor what it picks.

## Step 3: time

The finished timing covers the four codes with the reference, `relay_nconv1` and `relaybp` (not on `[[104,30,8]]`), so only other picks need timing there.

1. Put the confirmed picks under `timing.decoders` in both files.
2. Add the four v0.1 tasks with `relay_nconv5`, and `ebp_pymatching` on the surface task. No config holds them yet.
3. Start the runs with `-f stage=timing`.

## Afterwards

- Record the results here and in the two reports.
- Replace the budgets, caps and `baselines` of `suite/next.json`.
- Add the baseline entries that the picks need ([#241](https://github.com/unitaryfoundation/decoder-challenge/issues/241)).
