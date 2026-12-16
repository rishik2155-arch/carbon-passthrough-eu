"""Congestion flag from price differences with neighbours."""

import numpy as np
import pandas as pd

from carbon.stages.build import congestion


def test_share_and_flag():
    frame = pd.DataFrame({
        "price": [50.0, 50.0, 50.0, 50.0],
        "price_A": [50.0, 60.0, 60.0, 50.5],
        "price_B": [50.0, 50.0, 40.0, 49.5],
    })
    out = congestion(frame, ["A", "B"], tolerance=1, min_share=0.5)
    # Same price everywhere, one border split, both split, differences inside the tolerance.
    assert out["congestion_share"].tolist() == [0.0, 0.5, 1.0, 0.0]
    assert out["congested"].tolist() == [0.0, 1.0, 1.0, 0.0]


def test_missing_prices():
    frame = pd.DataFrame({"price": [50.0, np.nan], "price_A": [60.0, 60.0], "price_B": [np.nan, 50.0]})
    out = congestion(frame, ["A", "B"], tolerance=1, min_share=0.5)
    # Only border A counts in the first hour; without an own price nothing is known.
    assert out["congestion_share"].iloc[0] == 1.0
    assert out.iloc[1].isna().all()
