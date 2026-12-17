# Notes: the first regressions

## What we estimate

For each zone on its own, hour h of day d:

    price = beta * carbon_cost + phi * fuel_cost + hour of day effects + fixed effects + error

- `carbon_cost` = EUA price of the day before * `e_m` (EUR/MWh)
- `fuel_cost` = fuel cost of the marginal technology (EUR/MWh)
- `beta = 1`: one extra euro of carbon cost raises the price by one euro

Two versions of the fixed effects:

- **Day:** compares hours within the same day. Removes everything that is the same
  all day (gas price, EUA price, weather, demand level).
- **Week:** compares hours within the same calendar week. Keeps more price movement,
  but lets in daily demand and weather shocks. Adds weekday effects.

## Where the variation comes from

| Zone | Fixed effects | Carbon with fuel cost (correlation) | Share of carbon cost variance due to EUA |
|---|---|---|---|
| DE_LU | day | -0.56 | 0.0% |
| DE_LU | week | -0.54 | 0.3% |
| ES | day | 0.07 | 0.0% |
| ES | week | 0.08 | 0.4% |
| PL | day | -0.42 | 0.0% |
| PL | week | -0.32 | 0.8% |

Three things follow:

1. **Beta is identified by switches in technology**, not by moves in the EUA price.
   The EUA price only scales how much a switch matters.
2. **Fuel cost must be in the model.** Moving from gas to coal raises carbon cost
   and lowers fuel cost. Without fuel cost, beta would pick up cheap coal hours.
3. **These are not causal estimates.** Our label comes from actual output, which
   reacts to the price, and it is sometimes wrong. Wrong labels pull beta towards
   zero. The instrument in the next step is meant to deal with both.

## Choices

- **Residual load is not a control.** It is the basis of the instrument later. We
  say so here, so the first estimates are not read as holding demand fixed.
- **Sample:** every hour with a price, carbon cost and fuel cost. Inframarginal hours
  stay in with zero carbon and fuel cost. A second version keeps only hours with a
  fossil technology on the margin.
- **Label:** the cost-ordered one, which never uses the price. The price-checked label
  is reported next to it for comparison, mainly because of Spain. It is expected to
  give a higher beta by construction.
- **Standard errors:** clustered by day or week for now. Newey-West comes with the
  next step.
- **Extreme prices stay in.** The 2021 to 2022 crisis is part of the question and is
  split out later.

## First results

Beta with its standard error in brackets. Full tables: `output/tables/ols_day_fe.csv`
and `output/tables/ols_week_fe.csv`.

| Zone | Version | Day effects | Week effects |
|---|---|---|---|
| DE_LU | main | 0.51 (0.04) | 0.61 (0.06) |
| DE_LU | fossil hours only | 0.06 (0.06) | 0.16 (0.12) |
| DE_LU | price-checked label | 0.71 (0.02) | 0.82 (0.02) |
| PL | main | 0.44 (0.03) | 0.46 (0.04) |
| PL | fossil hours only | 0.38 (0.06) | 0.32 (0.11) |
| PL | price-checked label | 0.77 (0.02) | 0.78 (0.03) |
| ES | main | -0.06 (0.03) | -0.15 (0.05) |
| ES | fossil hours only | -0.53 (0.07) | -0.49 (0.19) |
| ES | price-checked label | 0.36 (0.02) | 0.43 (0.04) |

Extra checks on the main version, done after seeing these results:

| Zone | Fixed effects | Beta without fuel cost | Beta, no crisis | Fuel (phi), no crisis |
|---|---|---|---|---|
| DE_LU | day | -0.22 | 0.69 | 0.95 |
| DE_LU | week | -0.32 | 0.71 | 1.00 |
| PL | day | -0.03 | 0.65 | 1.04 |
| PL | week | 0.02 | 0.65 | 1.11 |
| ES | day | 0.00 | -0.14 | 0.52 |
| ES | week | -0.05 | -0.22 | 0.65 |

No crisis means leaving out 1 Aug 2021 to 31 Dec 2022, the dates fixed in the config.

What we take from this:

- **DE and PL:** beta is positive but below one in both versions. Without the crisis,
  fuel cost passes through almost fully and beta is 0.65 to 0.71.
- **DE leans on zero-carbon hours.** With fossil hours only, beta is close to zero.
  This is the weakest point of the DE estimate.
- **ES is not usable with OLS.** The label does not tell us when gas sets the price.
- **Fuel cost matters, as expected.** Without it, beta is near zero or negative.
- None of this is causal yet. The question for the instrument is whether beta moves
  towards one when the label error and the reaction of output to price are removed.
