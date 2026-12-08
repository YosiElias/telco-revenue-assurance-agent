"""Geography: empirical coordinates, encoder vocabulary, region grouping,
the RNG-chosen outlier region and the tunable QoE-churn coupling
(datagen-ac-4, ac-5).
"""

from __future__ import annotations

import pandas as pd
from _sources import (
    ENCODER_SEASON_CLASSES,
    ENCODER_WEATHER_CLASSES,
    default_sources,
    make_settings,
)

from datagen import GeneratedStore, SourceFrames, generate_store
from datagen.geo import build_region_grid

#: A fixture big enough for the coupling assertions: ~10 customers per region,
#: latest-cycle churn split ~50/50 by fixture construction.
COUPLING_SOURCES = default_sources(customers=90, transactions=1800, locations=450)


def _latest_cycle(store: GeneratedStore) -> pd.DataFrame:
    return (
        store.customers.sort_values(["CustomerID", "BillingCycleStart"])
        .groupby("CustomerID")
        .tail(1)
    )


def _association(store: GeneratedStore) -> float:
    """Churn rate inside the outlier region minus churn rate outside it."""
    latest = _latest_cycle(store)
    inside = latest[latest["region"] == store.outlier_region]["Churn"]
    outside = latest[latest["region"] != store.outlier_region]["Churn"]
    return float(inside.mean() - outside.mean())


def _region_shares(store: GeneratedStore) -> pd.Series:
    per_customer = store.customers.drop_duplicates("CustomerID")
    return per_customer["region"].value_counts(normalize=True)


def _coordinate_pool(sources: SourceFrames) -> set[tuple[float, float]]:
    return {
        (round(float(row[0]), 9), round(float(row[1]), 9))
        for row in sources.starlink[["latitude", "longitude"]].to_numpy()
    }


def test_coordinates_come_from_the_empirical_pool() -> None:
    sources = default_sources(customers=60, transactions=900, locations=300)
    store = generate_store(sources, make_settings())
    pool = _coordinate_pool(sources)
    drawn = {
        (round(float(row[0]), 9), round(float(row[1]), 9))
        for row in store.customers[["latitude", "longitude"]].to_numpy()
    }
    assert drawn <= pool
    assert len(drawn) > 10


def test_season_weather_inside_the_encoder_vocabulary() -> None:
    store = generate_store(default_sources(), make_settings())
    assert set(store.customers["season"]) <= set(ENCODER_SEASON_CLASSES)
    assert set(store.customers["weather"]) <= set(ENCODER_WEATHER_CLASSES)


def test_same_region_shares_season_and_weather() -> None:
    store = generate_store(default_sources(), make_settings())
    grouped = store.customers.groupby("region")
    assert int(grouped["season"].nunique().max()) == 1
    assert int(grouped["weather"].nunique().max()) == 1


def test_region_grid_groups_neighbors_and_covers_the_pool() -> None:
    starlink = default_sources(locations=600).starlink
    pool = starlink[["latitude", "longitude"]].to_numpy(dtype=float)
    grid = build_region_grid(pool)
    names = set(grid.names)
    assert len(names) == 9

    for latitude, longitude in pool:
        assert grid.region_of(float(latitude), float(longitude)) in names

    # Two clearly-interior points of the middle band stay together.
    middle_lat = float((grid.lat_edges[0] + grid.lat_edges[1]) / 2)
    middle_lon = float((grid.lon_edges[0] + grid.lon_edges[1]) / 2)
    assert grid.region_of(middle_lat, middle_lon) == grid.region_of(
        middle_lat + 1.0, middle_lon + 1.0
    )
    # A far corner lands in a different region than the middle.
    assert grid.region_of(middle_lat, middle_lon) != grid.region_of(
        float(pool[:, 0].max()) + 5.0, float(pool[:, 1].max()) + 5.0
    )


def test_regions_populated_with_balanced_shares() -> None:
    sources = default_sources(customers=360, transactions=7200, locations=600)
    store = generate_store(sources, make_settings())
    shares = _region_shares(store)
    assert len(shares) == 9
    assert float(shares.max()) < 0.20
    assert float(shares.min()) > 0.05


def test_outlier_region_is_rng_chosen_not_hardcoded() -> None:
    sources = COUPLING_SOURCES
    pool = sources.starlink[["latitude", "longitude"]].to_numpy(dtype=float)
    region_names = set(build_region_grid(pool).names)
    outliers = set()
    for seed in (1, 2, 3, 4, 5, 6):
        store = generate_store(sources, make_settings(datagen_seed=seed))
        outliers.add(store.outlier_region)
    assert len(outliers) >= 2
    assert outliers <= region_names


def test_outlier_region_carries_the_worst_empirical_weather() -> None:
    sources = default_sources()
    store = generate_store(sources, make_settings())
    worst = str(sources.starlink.groupby("weather")["qoe_score"].mean().idxmin())
    outlier_weather = store.customers.loc[
        store.customers["region"] == store.outlier_region, "weather"
    ].unique()
    assert list(outlier_weather) == [worst]
    assert worst in ENCODER_WEATHER_CLASSES


def test_coupling_varies_churn_association_measurably() -> None:
    sources = COUPLING_SOURCES
    associations = {}
    outlier_rates = {}
    for coupling in (0.0, 0.5, 0.9):
        store = generate_store(sources, make_settings(qoe_churn_coupling=coupling))
        associations[coupling] = _association(store)
        latest = _latest_cycle(store)
        inside = latest[latest["region"] == store.outlier_region]["Churn"]
        outlier_rates[coupling] = float(inside.mean())

    # Tunable: the association grows monotonically with the coupling.
    assert associations[0.5] > associations[0.0]
    assert associations[0.9] > associations[0.5]
    # Measurable: high coupling moves the outlier region far from baseline.
    assert associations[0.9] - associations[0.0] > 0.2
    assert outlier_rates[0.9] - outlier_rates[0.0] > 0.15
    # The swap mechanism preserves region population shares.
    coupled = generate_store(sources, make_settings(qoe_churn_coupling=0.9))
    assert float(_region_shares(coupled).max()) < 0.25


def test_coupling_never_rewrites_churn_labels() -> None:
    sources = COUPLING_SOURCES
    neutral = generate_store(sources, make_settings(qoe_churn_coupling=0.0))
    coupled = generate_store(sources, make_settings(qoe_churn_coupling=0.9))
    label_columns = [
        "CustomerID",
        "BillingCycleStart",
        "Churn",
        "TotalBillAmount",
        "PaymentStatus",
    ]
    assert neutral.customers[label_columns].equals(coupled.customers[label_columns])
    # The coupling only moves customers between regions.
    neutral_regions = neutral.customers.drop_duplicates("CustomerID").set_index("CustomerID")[
        "region"
    ]
    coupled_regions = coupled.customers.drop_duplicates("CustomerID").set_index("CustomerID")[
        "region"
    ]
    moved = int((neutral_regions != coupled_regions).sum())
    assert moved > 0
