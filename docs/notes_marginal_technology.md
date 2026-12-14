# Notes: which technology sets the price?

The pass-through regression needs e_m, the emission rate of the price-setting
(marginal) technology in each hour. Fabra and Reguant (2014) read the marginal
unit straight from Spanish bid data. We do not have bids for DE, ES and PL, so we
infer the marginal technology from public quantities.

## What we follow

Germerhausen and Wölfing (2020, "How marginal is lignite?", ZEW DP 19-031,
Energy Policy) give two simple, data-only approaches:

1. **Residual load.** Subtract output from cheaper (inframarginal) technologies from
   load. A technology is marginal when that residual falls inside its available
   capacity: cheaper ones are not enough, dearer ones are not needed.
2. **Marginal cost.** A technology is marginal on days when the daily average price
   lies between its marginal cost and that of the next dearer technology.

Their German results (Jul 2015 to Jul 2017): lignite is marginal in 3.1% of hours
(7.7% once must-run capacity is taken into account), and on 5.9% of days with the
cost approach. So lignite is rarely price-setting, even though it is a large share
of output.

Points we take from them:

- Must-run matters. Part of each fleet (CHP, ramping limits, block bids) runs
  regardless of price and cannot set it. Leaving it out roughly halves the share of
  hours where lignite looks marginal.
- Running both approaches side by side is a useful check, since each has its own
  weak spots.

## Our version (residual load approach, hourly)

For each zone, day d and dispatchable technology k (lignite, hard coal, gas, oil):

- **Available capacity** `cap_k`: the highest hourly output of k over the last 30
  days. ENTSO-E availability data is patchy, so like the paper's fallback we use
  observed output as a proxy.
- **Must-run** `mr_k`: the 5th percentile of k's hourly output over the last 30
  days. This replaces the Consentec (2016) constants, which exist for Germany only.
- **Flexible block** `flex_k = cap_k - mr_k`.
- **Fossil demand** in hour h: `D_h = sum_k gen_k,h - sum_k mr_k`. Using actual
  fossil output handles imports and exports implicitly. The paper adds scheduled
  net flows, which we did not download.
- **Marginal technology:** walk the merit order. The first k where the cumulative
  flexible capacity reaches `D_h` is marginal.
  - If `D_h <= 0`, no fossil plant is flexing and the hour is labelled
    `inframarginal` (renewables, nuclear or hydro set the price, e_m = 0).
  - If `D_h` is above the whole stack, the last technology is marginal.

The merit order is fixed for now (lignite, hard coal, gas, oil). Day 7 adds fuel
costs, and the coal and gas order can then switch with fuel prices, which happened
in 2020 and again in 2023 to 2024.

Hydro reservoirs and pumped storage price at a water value, not at fuel cost. We
leave them out of the stack. In Spain they often set the price, so ES hours
labelled `inframarginal` will partly be hydro.

## Checks we will run

- Share of hours by marginal technology, per zone and year. We expect:
  - PL: coal (hard coal or lignite) most of the time.
  - DE: gas and hard coal, with lignite rare.
  - ES: gas, plus many inframarginal hours from 2023.
- Average price by marginal label: `inframarginal` hours should be cheap or
  negative, and gas hours the most expensive.
- On Day 7, the cost approach as a cross-check: daily price against the marginal
  cost band of the labelled technology.

## The instrument

The residual load forecast (load forecast minus wind and solar forecasts) is known
before the auction and does not depend on the price. Bins of it serve as
instruments for e_m in the 2SLS step.
