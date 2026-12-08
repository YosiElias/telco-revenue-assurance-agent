"""Geography: the region grid, coordinates, season/weather and the QoE-churn coupling.

Regions quantile-bucket the empirical Starlink coordinate space into a 3x3
grid (latitude bands S/C/N x longitude bands W/C/E), so every region carries a
roughly equal share of the empirical coordinate mass and nearby locations
stay together (only grid-boundary neighbors can split).

Season and weather are a per-region snapshot — one season and one weather
value per region, drawn from the Starlink empirical classes — because the
store models each area at one time: customers in the same area therefore
share exactly the same season and weather. The values stay inside the QoE
label encoders' training vocabulary by construction: the Starlink dataset IS
the QoE model's training data, so its empirical classes are the encoders'
``classes_`` (asserted against a pinned vocabulary fixture in the geo tests).

The QoE-churn coupling is intentional, documented and tunable through
``QOE_CHURN_COUPLING`` (0 = no association, 1 = maximal). It is planted purely
through location assignment — churn labels and RAFM features are never
rewritten:

* the outlier region is chosen by the seeded RNG (never hardcoded; "West" in
  the original walkthrough is illustrative only);
* the outlier region carries the empirically worst weather class (lowest mean
  ``qoe_score`` in the source data), making it the poor-QoE region;
* customers whose latest billing cycle says churned are swapped into the
  outlier region in exchange for non-churned customers, in numbers scaled by
  the coupling. Swaps preserve every region's population share, so a coupling
  misconfiguration can never empty or flood a region.

Note on the source churn dataset: its per-customer latest-cycle label is
nearly constant (every customer's final cycle is the churned one), so on that
data the swap count degenerates gracefully toward zero — region populations
and the planted poor-QoE weather stay intact. On data where the latest-cycle
label varies (as in the reduced-scale fixtures, and any future dataset), the
association is planted and measurable.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from common.errors import ValidationError
from datagen.settings import DatagenSettings
from datagen.sources import EmpiricalClasses

#: Latitude band names, southernmost to northernmost.
LATITUDE_BAND_NAMES: tuple[str, ...] = ("S", "C", "N")
#: Longitude band names, westernmost to easternmost.
LONGITUDE_BAND_NAMES: tuple[str, ...] = ("W", "C", "E")


@dataclass(frozen=True)
class RegionGrid:
    """A quantile grid over the empirical coordinate space.

    Band edges are the 1/3 and 2/3 quantiles of the empirical latitude and
    longitude pools, so each of the nine cells holds about a ninth of the
    empirical coordinate mass. A coordinate exactly on an edge falls in the
    upper band (``searchsorted`` right side) — deterministic either way.
    """

    lat_edges: np.ndarray
    lon_edges: np.ndarray
    names: tuple[str, ...]

    def region_of(self, latitude: float, longitude: float) -> str:
        """Return the region name containing one coordinate."""
        lat_band = int(np.searchsorted(self.lat_edges, latitude, side="right"))
        lon_band = int(np.searchsorted(self.lon_edges, longitude, side="right"))
        return str(self._name_matrix()[lat_band, lon_band])

    def _name_matrix(self) -> np.ndarray:
        """Build the 3x3 band-name matrix (built per call; nine strings)."""
        return np.array(
            [[lat + lon for lon in LONGITUDE_BAND_NAMES] for lat in LATITUDE_BAND_NAMES],
            dtype=object,
        )

    def regions_of(self, latitudes: np.ndarray, longitudes: np.ndarray) -> np.ndarray:
        """Region names for coordinate arrays (vectorized, same length)."""
        lat_bands = np.searchsorted(self.lat_edges, latitudes, side="right")
        lon_bands = np.searchsorted(self.lon_edges, longitudes, side="right")
        return self._name_matrix()[lat_bands, lon_bands]


def build_region_grid(coordinates: np.ndarray) -> RegionGrid:
    """Bucket the empirical coordinate pool into the 3x3 region grid."""
    if len(coordinates) < 3:
        message = "the Starlink coordinate pool is too small to bucket into regions"
        raise ValidationError(message)
    lat_edges = np.quantile(coordinates[:, 0], [1 / 3, 2 / 3])
    lon_edges = np.quantile(coordinates[:, 1], [1 / 3, 2 / 3])
    names = tuple(lat + lon for lat in LATITUDE_BAND_NAMES for lon in LONGITUDE_BAND_NAMES)
    return RegionGrid(lat_edges=lat_edges, lon_edges=lon_edges, names=names)


@dataclass(frozen=True)
class GeoAssignment:
    """Per-customer geography (one row per customer, CustomerID sorted)."""

    customers: pd.DataFrame
    grid: RegionGrid
    outlier_region: str


def latest_cycle_churn(churn: pd.DataFrame) -> dict[str, bool]:
    """Return the latest-cycle churn label per customer (the PRD's scoring rule).

    Latest ``BillingCycleStart`` per ``CustomerID``; ties break to the later
    source row. Read generation-side for the coupling placement decision
    only — the stored per-cycle labels are never touched.
    """
    ordered = churn.assign(_position=np.arange(len(churn)))
    ordered = ordered.sort_values(
        ["CustomerID", "BillingCycleStart", "_position"], kind="mergesort"
    )
    latest = ordered.groupby("CustomerID", sort=True).tail(1)
    return {
        str(customer_id): bool(churned)
        for customer_id, churned in zip(latest["CustomerID"], latest["HasChurned"], strict=True)
    }


def assign_geography(
    churn: pd.DataFrame,
    empirical: EmpiricalClasses,
    settings: DatagenSettings,
    rng: np.random.Generator,
) -> GeoAssignment:
    """Assign coordinates, region and the season/weather snapshot per customer.

    Coordinates are drawn from the original Starlink empirical pool — every
    generated coordinate is an original Starlink coordinate. The RNG-chosen
    outlier region gets the empirically worst weather class; the QoE-churn
    coupling swaps latest-cycle-churned customers into it (see module doc).
    """
    customer_ids = np.sort(churn["CustomerID"].astype(str).unique())
    if len(customer_ids) == 0:
        message = "the churn source carries no customers"
        raise ValidationError(message)

    pool = empirical.coordinates
    pool_indices = rng.integers(0, len(pool), size=len(customer_ids))
    coordinates = pool[pool_indices]

    grid = build_region_grid(pool)
    regions = grid.regions_of(coordinates[:, 0], coordinates[:, 1])

    outlier_region = str(rng.choice(np.array(grid.names, dtype=object)))

    churn_by_customer = latest_cycle_churn(churn)
    churned = np.array(
        [churn_by_customer[str(customer_id)] for customer_id in customer_ids],
        dtype=bool,
    )
    coordinates, regions = _plant_coupling(
        coordinates=coordinates,
        regions=regions,
        churned=churned,
        outlier_region=outlier_region,
        grid=grid,
        coupling=settings.qoe_churn_coupling,
        rng=rng,
    )

    snapshot = _regional_snapshot(empirical, grid, outlier_region, rng)
    seasons = np.array([snapshot[name][0] for name in regions], dtype=object)
    weathers = np.array([snapshot[name][1] for name in regions], dtype=object)

    customers = pd.DataFrame(
        {
            "CustomerID": customer_ids.astype(object),
            "latitude": coordinates[:, 0],
            "longitude": coordinates[:, 1],
            "region": regions.astype(object),
            "season": seasons,
            "weather": weathers,
        }
    )
    return GeoAssignment(customers=customers, grid=grid, outlier_region=outlier_region)


def _plant_coupling(
    *,
    coordinates: np.ndarray,
    regions: np.ndarray,
    churned: np.ndarray,
    outlier_region: str,
    grid: RegionGrid,
    coupling: float,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray]:
    """Swap churned customers into the outlier region, scaled by the coupling.

    Donors are latest-cycle-churned customers outside the outlier region;
    acceptors are non-churned customers inside it. The swap count is
    ``coupling * min(donors, acceptors)`` rounded, so coupling 0 changes
    nothing and coupling 1 makes the outlier region maximally churn-heavy
    given the available pairs. Region population shares are preserved by
    construction (a swap exchanges two customers' coordinates).
    """
    if coupling <= 0.0:
        return coordinates, regions
    in_outlier = regions == outlier_region
    donors = np.flatnonzero(~in_outlier & churned)
    acceptors = np.flatnonzero(in_outlier & ~churned)
    swap_count = round(coupling * min(len(donors), len(acceptors)))
    if swap_count == 0:
        return coordinates, regions
    donor_picks = rng.choice(donors, size=swap_count, replace=False)
    acceptor_picks = rng.choice(acceptors, size=swap_count, replace=False)
    swapped = coordinates.copy()
    swapped[donor_picks] = coordinates[acceptor_picks]
    swapped[acceptor_picks] = coordinates[donor_picks]
    return swapped, grid.regions_of(swapped[:, 0], swapped[:, 1])


def _regional_snapshot(
    empirical: EmpiricalClasses,
    grid: RegionGrid,
    outlier_region: str,
    rng: np.random.Generator,
) -> dict[str, tuple[str, str]]:
    """Draw one (season, weather) pair per region, in sorted region order.

    Normal regions draw both from the empirical class distributions. The
    outlier region draws its season empirically but carries the empirically
    worst weather class (lowest mean QoE score in the source data), so the
    poor-QoE region is stable across seeds while the region itself is not.
    """
    seasons = np.array(empirical.seasons, dtype=object)
    weathers = np.array(empirical.weathers, dtype=object)
    snapshot: dict[str, tuple[str, str]] = {}
    for name in sorted(grid.names):
        season = str(rng.choice(seasons, p=empirical.season_probabilities))
        if name == outlier_region:
            weather = empirical.worst_weather
        else:
            weather = str(rng.choice(weathers, p=empirical.weather_probabilities))
        snapshot[name] = (season, weather)
    return snapshot
