"""Panel helpers: one-day lag of daily prices and the coal bridge."""

import pandas as pd

from carbon.stages.clean import daily_coal_usd, lagged_daily, snake


def test_snake_names():
    assert snake("Fossil Brown coal/Lignite") == "fossil_brown_coal_lignite"
    assert snake("Hydro Pumped Storage (consumption)") == "hydro_pumped_storage_consumption"


def test_price_is_lagged_one_day():
    daily = pd.Series([10.0, 11.0, 12.0], index=pd.to_datetime(["2024-06-03", "2024-06-04", "2024-06-05"]))
    delivery = pd.Series(pd.to_datetime(["2024-06-04", "2024-06-05", "2024-06-06"]))
    assert lagged_daily(daily, delivery, 1).tolist() == [10.0, 11.0, 12.0]


def test_weekend_uses_last_trading_day():
    # Friday 2024-06-07 is the last price before the weekend.
    daily = pd.Series([20.0, 30.0], index=pd.to_datetime(["2024-06-07", "2024-06-10"]))
    delivery = pd.Series(pd.to_datetime(["2024-06-08", "2024-06-09", "2024-06-10", "2024-06-11"]))
    assert lagged_daily(daily, delivery, 1).tolist() == [20.0, 20.0, 20.0, 30.0]


def test_same_day_price_is_never_used():
    daily = pd.Series([99.0], index=pd.to_datetime(["2024-06-04"]))
    delivery = pd.Series(pd.to_datetime(["2024-06-04"]))
    assert lagged_daily(daily, delivery, 1).isna().all()


def test_coal_bridge_continues_after_api2_ends():
    days = pd.date_range("2022-01-01", "2025-12-31", freq="D")
    api2 = pd.Series(110.0, index=days)
    months = pd.date_range("2022-01-01", "2026-03-01", freq="MS")
    monthly = pd.DataFrame({"coal_south_africa": 100.0}, index=months)
    price, source, ratio = daily_coal_usd(api2, monthly)
    assert abs(ratio - 1.1) < 1e-9
    assert abs(price.loc["2026-02-15"] - 110.0) < 1e-9
    assert source.loc["2025-12-31"] == "api2" and source.loc["2026-01-01"] == "worldbank_bridge"
    assert price.index.max() == pd.Timestamp("2026-03-31")


def test_mixed_date_precision_is_accepted():
    daily = pd.Series([5.0], index=pd.DatetimeIndex(["2024-06-03"]).astype("datetime64[ms]"))
    delivery = pd.Series(pd.DatetimeIndex(["2024-06-04"]).astype("datetime64[us]"))
    assert lagged_daily(daily, delivery, 1).tolist() == [5.0]
