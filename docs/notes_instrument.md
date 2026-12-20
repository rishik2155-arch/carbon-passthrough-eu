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
