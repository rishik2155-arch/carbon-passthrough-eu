# Carbon cost pass-through in European power prices (DE, ES, PL, 2019-2026)

## Question

When the EU carbon price (EUA) rises by 1 EUR/t, how much do hourly day-ahead
power prices rise in Germany, Spain and Poland? Does the answer depend on which
technology sets the price (lignite, hard coal, gas, or zero-carbon)?

Baseline model, for zone c, hour h, day d:

```
P_chd = a_c + beta_c * (EUA_{d-1} * e_m_chd) + phi_c * FuelCost_chd + theta' X_chd + FE + u_chd
```

`e_m` is the emission intensity of the marginal technology (tCO2/MWh). `beta = 1`
means full cost pass-through. `e_m` is instrumented with day-ahead residual-load
forecast bins. Standard errors are Newey-West.

Anchor papers:

- Fabra and Reguant (2014), AER 104(9): about 86% pass-through in Spain, 2004-2006
- Hintermann (2016), JAERE 3(4): 84% or more in Germany, 2010-2013
- Abrell and Zaklan (2026), WWZ WP 2026/04: full in Iberia, about 150% in Germany, 2018-2023

## Data sources and licences

| Data | Source | Licence note |
|---|---|---|
| Day-ahead prices, load and wind/solar forecasts, generation per type | ENTSO-E Transparency Platform (free API token) | Exchange price data is not freely redistributable. Raw files stay out of git. |
| EUA auction prices and volumes | EEX primary auction reports (public, 2020 onward) | Public download, cached locally |
| TTF gas, API2 coal | Manual CSV in `data/manual/` | Check the terms of your source |
| Carbon policy event days | Manual CSV in `data/manual/` | Based on Kaenzig (2023) and Bauer, Kaenzig and Rudebusch (2026) |

All timestamps are stored in UTC. EUA and fuel prices are lagged one day to
match day-ahead bidding.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env      # then add your ENTSO-E token
```

## How the CLI works

The `carbon` CLI moves through the project one stage at a time:

```
init -> download -> clean -> build -> replicate -> extend -> finalize
```

- `carbon <stage>` runs only the next unfinished sub-step of that stage, then stops.
- Stages cannot be skipped. There is no run-all command.
- After each sub-step the CLI prints what was produced and a suggested commit
  message. It will not start the next sub-step until a git commit exists that
  was made after the previous one finished. The CLI never makes, edits or
  backdates commits. You commit yourself.
- `.carbon_progress.json` records the real start date and the real date each
  sub-step finished.
- `carbon status` shows the project day, finished stages and remaining plan.
- `carbon today` shows today's tasks from the 14-day plan in `configs/config.yaml`.

The point is a clean, reviewable history: each commit is one small, real piece
of work, made on the day it was done.

## Reproduce

Data lives in DVC, not git. To rebuild everything from scratch:

```bash
dvc repro
```

This runs the same stages as the CLI, in order. Each stage is added to
`dvc.yaml` on the day its code is written.

## Layout

```
src/carbon/cli.py            CLI commands
src/carbon/utils.py          config, progress file, git checks
src/carbon/stages/           one module per stage, added as each stage is written
configs/config.yaml          countries, dates, break dates, heat rates, 14-day plan
data/raw, interim, processed tracked by DVC
output/tables, output/figures
paper/
tests/
```
