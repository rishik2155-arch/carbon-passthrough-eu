# Notes: which technology sets the price?

The pass-through regression needs e_m, the emission rate of the price-setting
(marginal) technology in each hour. Bid data would show the marginal unit directly,
but we only have public ENTSO-E quantities for DE, ES and PL, so we infer it.

Background reading: the general idea that the marginal technology can be inferred
from load and generation data goes back to merit-order reasoning used in, among
others, Germerhausen and Wölfing (2020). Our method below is our own design for
hourly data across three zones, and it uses no fixed outside numbers.

## Idea 1: where does fossil demand land in the stack?

Think of the dispatchable fossil fleet (lignite, hard coal, gas, oil) as a stack
of blocks in merit order. Each block has two parts:

- **Floor:** output the technology keeps up whatever the price (CHP, minimum load,
  ramping limits). We measure it from the data: the low end of its recent output
  (5th percentile over the last 30 days).
- **Flexible part:** the room above the floor up to its recent top output (maximum
  over the last 30 days).

In each hour, fossil demand above the floors is `D_h = fossil output - sum of
floors`. We fill the flexible parts in merit order, and the block where `D_h` runs
out is the marginal technology. If `D_h` is zero or below, no fossil plant is
flexing, and the hour is `inframarginal` (renewables, nuclear or hydro set the
price, e_m = 0).

Why our own floors and capacities: fixed must-run studies exist for Germany only,
and availability reports are patchy. Rolling data-based values work the same way
in all three zones and follow plant closures over time.

## Idea 2: which technology follows the load? (our check)

The marginal technology is the one that moves when demand moves. Within each day,
when residual load rises from one hour to the next, some technology picks up the
extra demand. For each hour we look at the change in each fossil technology's
output against the change in residual load, over a short window (three hours
either side). The technology carrying most of the change is the load follower.

Idea 2 does not depend on capacities or a merit order at all, so it is a fair
check on Idea 1. Where the two agree, we trust the label more. It runs in the
`build.mef_check` step (Day 7), which reports the agreement rate per zone. We
use it later as a robustness filter.

## Known limits

- **Fixed merit order:** lignite, hard coal, gas, oil for now. Day 7 adds fuel
  costs, so the coal and gas order can switch when gas gets cheaper than coal (as
  in 2020 and parts of 2023 to 2024).
- **Hydro and storage:** these price at a water value, not at fuel cost, so they are
  left out of the stack. In Spain they often set the price, so ES `inframarginal`
  hours will partly be hydro.
- **Imports and exports:** these are not modelled directly. Using actual fossil
  output captures them in part.

## Checks

- Share of hours by marginal technology, per zone and year. Prior expectation:
  - PL: coal most of the time.
  - DE: gas and hard coal, with lignite less often.
  - ES: gas, plus many inframarginal hours from 2023.
- Average price by label: `inframarginal` should be the cheapest and gas the
  dearest.
- Agreement between Idea 1 and Idea 2.

## The instrument

The residual load forecast (load forecast minus wind and solar forecasts) is known
before the auction and does not depend on the price. Bins of it instrument e_m in
the 2SLS step.
