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
check on Idea 1. Where the two agree, we trust the label more. Agreement must be
compared with chance: if gas is nearly the only fossil plant, any method agrees. It runs in the
`build.mef_check` step (Day 7), which reports the agreement rate per zone. We
use it later as a robustness filter.

## Known limits

- **Merit order:** the first version is fixed (lignite, hard coal, gas, oil). The
  final label orders technologies by running cost each day, so coal and gas can
  swap when gas gets cheaper than coal (87% of hours in 2020).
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

## First results (Day 6)

Share of hours by label, 2019 to 2026, with the mean price in those hours:

| Zone | inframarginal | lignite | hard coal | gas |
|---|---|---|---|---|
| DE_LU | 5% (16 EUR) | 35% (56 EUR) | 34% (112 EUR) | 26% (152 EUR) |
| ES | 5% (33 EUR) | 0% | 10% (43 EUR) | 85% (91 EUR) |
| PL | 4% (41 EUR) | 36% (69 EUR) | 58% (118 EUR) | 2% (228 EUR) |

The PL prices were corrected on 16 Dec: ENTSO-E reports them in PLN until
19 Nov 2019, and the first version of this table read them as EUR.

In every zone, the mean price rises in merit order, which is a good sign. The DE
lignite share looked too high, so we checked it three ways:

- **Settings.** Across 7, 30 and 90 day windows and floor quantiles of 0.05 and
  0.20, DE lignite stays between 26% and 39%. It is not an artefact of the settings.
- **Load following.** In hours labelled lignite, lignite runs at about half its
  capacity and moves the most when residual load moves (slope 0.14, against 0.09
  for gas). Lignite really is ramping in these hours.
- **Price against lignite cost** (0.98 tCO2/MWh times EUA, plus about 5 EUR):
  - In 2019, 2021 and 2022, the price in lignite hours matches lignite cost (for
    example 29 against 29 EUR in 2019).
  - In 2020 and 2023 to 2026, the price is 8 to 15 EUR below it (for example 54
    against 68 EUR in 2024). In those hours lignite is being pushed down, but
    something cheaper (imports, renewables) sets the price.

So the quantity view cannot tell "ramping down below cost" from "setting the
price". The cost view below helps to tell them apart.

## Final label and checks (Day 7)

**Main label (`marginal_tech_cost`, used for `e_m` and `fuel_cost`).** Same stack,
but ordered by running cost. It uses quantities and costs only, never the price.

**Why the price does not enter the main label.** We first planned to move a label
down whenever the price was below that technology's cost. But the price is the
outcome of the regression. Choosing `e_m` by looking at the price would build part
of the answer into the data. So that version (`marginal_tech_price_checked`) is kept
for robustness checks only.

| Zone | Labels changed by cost order | Price more than 10 EUR below cost | Agrees with load follower | Expected by chance |
|---|---|---|---|---|
| DE_LU | 19% | 19% | 54% | 34% |
| ES | 5% | 42% | 88% | 87% |
| PL | 5% | 11% | 59% | 46% |

- **DE and PL:** agreement beats chance in every year. The load follower puts DE
  lignite at 34% of hours, close to our 35%, without using any merit order.
- **ES:** the load follower cannot confirm the label, because gas is almost the only
  fossil plant. From 2022 on, the price is below gas cost in 53% to 73% of hours,
  and since 2024 in about 80% of midday hours. Gas plants then run for reasons other
  than the day-ahead price (likely grid security), or have cheaper gas than TTF
  suggests (the 2022 to 2023 price cap). **ES results need this caveat, and should
  also be shown with the price-checked label.**
- **Tolerance:** with 5 or 20 EUR instead of 10, the share of hours below cost is 26%
  or 12% in DE, 47% or 36% in ES, and 14% or 8% in PL.

## The instrument

The residual load forecast (load forecast minus wind and solar forecasts) is known
before the auction and does not depend on the price. Bins of it instrument e_m in
the 2SLS step.
