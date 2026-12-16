"""Early Polish prices are in PLN and must become EUR."""

import pandas as pd
import pytest

from carbon.stages.clean import pln_to_eur


def test_only_hours_up_to_the_switch_are_converted():
    frame = pd.DataFrame({
        "delivery_date": pd.to_datetime(["2019-11-18", "2019-11-19", "2019-11-20"]),
        "value": [200.0, 210.0, 50.0],
    })
    rate = pd.Series([4.0, 4.2, 4.3], index=pd.to_datetime(["2019-11-15", "2019-11-18", "2019-11-19"]))
    out = pln_to_eur(frame, rate, "2019-11-19")
    # Monday the 18th uses Friday's rate, the 19th uses Monday's.
    assert out["value"].tolist() == pytest.approx([50.0, 50.0, 50.0])
    assert out["converted_from_pln"].tolist() == [True, True, False]
