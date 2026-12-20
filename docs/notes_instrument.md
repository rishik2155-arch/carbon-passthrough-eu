# Notes: the instrument

## The problem

The OLS estimates use our label of the price-setting technology. That label comes
from actual output, which itself reacts to the price, and it is sometimes wrong.
Both problems bias beta, most likely towards zero.

## The idea

The residual load forecast (load minus wind and solar forecasts) is published before
the auction, so it cannot react to the price. It decides how far up the supply stack
demand reaches, and so which technology is likely to set the price:

| Residual load decile (within year) | DE: share of hours with gas | PL: share with hard coal |
|---|---|---|
| lowest | 8% | 2% |
| middle (5th) | 23% | 51% |
| highest | 71% | 87% |

In ES gas sets the price in 55% to 98% of hours in every decile, so the instrument
will be weak there. We report that rather than hide it.

## The design (our own)

Two variables need instruments: `carbon_cost` and `fuel_cost`. Both are prices times
a technology label. So the instruments are residual load deciles times the prices
that are known the day before:

- decile x EUA price
- decile x coal price (EUR per MWh of fuel)
- decile x gas price (EUR per MWh of fuel)

That gives 30 instruments for 2 variables. Deciles are set within each year, because
the fleet and residual load both change over time.

**The key control.** Residual load can raise the price in other ways than through the
technology: scarcity in tight hours, imports, start-up costs. So the regression keeps
**decile x year effects** as controls. What is left to identify beta is how the price
gap between low and high deciles moves with the EUA price from day to day. A tight
hour should gain more from a rise in EUA when coal sets the price there than when
gas does.

Same fixed effects as OLS (day, then week), plus hour of day effects.

## What we check

- **First stage:** partial F per endogenous variable. Below 10 we call the
  instrument weak and say the estimate is not reliable.
- **Errors:** clustered by day or week, and Newey-West on the hourly series with a
  one-week window (168 hours), to allow for errors that carry over between hours.
- **Over-identification:** with 30 instruments and 2 variables, a test of whether the
  instruments agree with each other (Hansen J with clustered errors).

## Limits

- The exclusion restriction (residual load affects the price only through the
  technology, given the controls) cannot be tested directly. The decile x year
  controls make it weaker, not safe.
- Imports are not in the stack. In tight hours a neighbour may set the price.

## Results (Day 9)

Full tables: `output/tables/tsls.csv`, `first_stage.csv`, `tsls_newey_west.csv`.

**A property of the method, found while testing it.** In a made-up market where the
truth is known, 2SLS is exact when the labels are right. But a wrong yes/no label
does not just add noise: it inflates 2SLS by about 1 / (1 - 2 x error rate), while
it pulls OLS down.

| Wrong labels | OLS beta | 2SLS beta | Predicted 2SLS |
|---|---|---|---|
| 0% | 1.29 | 1.00 | 1.00 |
| 10% | 1.02 | 1.24 | 1.25 |
| 20% | 0.75 | 1.68 | 1.67 |
| 30% | 0.47 | 2.74 | 2.50 |

(OLS is above one at 0% because it has no control for scarcity.) The fuel coefficient
is inflated by the same factor, so beta / phi stays close to one. The table reports it.

**Main version, day fixed effects** (standard errors: clustered by day / Newey-West):

| Zone | beta | phi (fuel) | beta / phi | F carbon | F fuel |
|---|---|---|---|---|---|
| DE_LU | 1.48 (0.34 / 0.40) | 1.03 | 1.43 | 4.3 | 13.8 |
| PL | -1.25 (0.96 / 1.43) | 1.33 | -0.94 | 2.3 | 9.1 |
| ES | -2.45 (0.84 / 1.13) | 0.68 | -3.62 | 2.5 | 4.0 |

What we take from this:

- **Carbon cost is weakly instrumented everywhere** (F per instrument 1.7 to 6.7).
  Residual load says well which fuel burns, which is why fuel cost does better.
  But within a day or a week the EUA price hardly moves, so there is little left to
  separate the carbon part.
- **The over-identification test rejects in every zone.** In the made-up market with
  valid instruments it does not (p = 0.06). So residual load likely reaches the price
  by more routes than the label, even with decile x year controls.
- **DE fuel pass-through is 1.03**, close to full. It is the one result here that is
  both precise and well instrumented.
- **None of the 2SLS carbon estimates should be reported as a finding.**
- **Newey-West errors** are up to 1.5 times the day-clustered ones and close to the
  week-clustered ones: errors carry over across days, rarely past a week.

## Options for the buffer day (Day 10)

1. Inference that stays valid with weak instruments (Anderson-Rubin confidence sets).
2. Fewer, stronger instruments: residual load as one number times EUA, instead of
   30 interactions.
3. Use policy event days, when EUA jumps for reasons outside the power market.
