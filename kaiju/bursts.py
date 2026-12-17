"""Burst finder and rare-event ranker over the per-quarter code skeleton.

Snapshot plan v2 section 4.2. Tests each New York trading day and cell
(3-digit SIC x code for SEC 8-Ks; agency x type for Federal Register;
product-class x recall-class for openFDA; topic for DOJ; bank failures for
FDIC) on distinct entity counts over windows W in {1, 5, 10} trading days.

Statistical model (strictly past-only, published_at <= as_of):
- Active-filer rate normalization: distinct entities filing the code divided by
  active filers in that 3-digit SIC over the trailing 252 trading days (for
  non-SEC sources, trailing-252-day source volume).
- Expected count mu = max(exact same-season 5y mean, same-season neighborhood
  5y mean, trailing-60-trading-day mean, 0.5), scaled to current active filers.
- Overdispersed Negative Binomial with variance = max(sample_var, mu + 0.2*mu^2).
- Windows 1, 5, and 10 trading days are tested across all eligible cells,
  FDR-controlled with Benjamini-Hochberg at 10% (see bh_qvalues), and merged
  into one peak episode per cell. `candidates` also holds the strongest
  near-misses, marked not significant.
- Mechanical causes (pooled/GSE SICs 611/618/622/672, structured_pool codes,
  new codes in their first year except shock codes, and cells with a past
  day-of-week or monthly calendar cadence) are labelled and NEVER hidden.

Single rare events are ranked by logarithmic surprisal (-ln(trailing share))
within each code system, weighted by point-in-time XBRL Assets when locally
available via `kaiju.cohorts` (strictly read-only, filed < as_of NY day), and
diversity-capped per code so micro-cap bankruptcies cannot crowd out all other
rare shocks.

Pure ASCII by project convention.
"""

import bisect
import collections
import datetime as _dt
import functools
import math
import os

import duckdb
import numpy as np
from scipy import stats

from . import catalogue, cohorts, skeleton

WINDOWS = (1, 5, 10)
MU_FLOOR = 0.5
PHI_MIN = 0.20
PHI_PRIOR_WEIGHT = 5.0
# FROZEN 2026-11-24 02:58 UTC+3, before the blind events were written. Chosen on calm quarters only (2013 Q2,
# 2017 Q2, 2019 Q3: 0.47, 0.32 and 0.00 non-mechanical alarms a fortnight; the gate is 1) and on synthetic bursts
# added to random cells; 2023-03 and 2021-04/05 were development dates.
PHI_TRIM, PHI_TRIM_MIN, PHI_TRIM_MU = 0.10, 5, 4.0
PHI_FLOOR = 0.03
SEASONAL_PHI, SEASONAL_MIN_OBS = True, 8
DEFAULT_Q = 0.10
CANDIDATE_MAX_P, CANDIDATE_MAX = 0.01, 15
ACTIVE_LOOKBACK_TD = 252
TRAILING_SHORT_TD = 60
TRAILING_GUARD_TD = 10
SEASON_YEARS = 5
NEW_CODE_DAYS = 365
CADENCE_MIN_ACTIVE_DAYS = 8
CADENCE_MIN_ACTIVE_MONTHS = 6
CADENCE_SHARE_THRESHOLD = 0.70

# Pooled vehicles, asset-backed trusts, and federally-sponsored credit agencies
# whose routine structured filings produce non-economic mechanical clusters.
MECHANICAL_SICS = {
    "611": "gse_credit_agency",
    "618": "asset_backed_securities",
    "622": "commodity_pool",
    "672": "pooled_investment_office",
}

# Sources where entity_key == doc_id (unique per day), so multi-day distinct
# counts equal the exact sum of daily counts and need no entity-set unions.
_DOC_UNIQUE_SOURCES = frozenset({
    "fed_press", "fdic_press", "treasury_press",
    "federal_register", "doj_press", "fdic_failures", "fdic_failed_banks",
})

# Rare-event ranking defaults.
RARE_MAX_SHARE = 0.02
RARE_PER_CODE_CAP = 2
RARE_MAX_ITEMS = 10
_RARE_SKIP_CODES = frozenset({"9.01", "no_item", "other", "correction", "notice_meeting", "notice_comment"})
# Routine 8-K items that are rare but seldom news: blackout notices (5.04), ethics-code waivers (5.05), shell status
# (5.06), shareholder-nomination deadlines (5.08). They rank below every other rare filing, so they fill lines only
# when nothing else is there (event finding round 2: on 60 calm days they took 40 of the first 420 rare lines, and
# pushed two 4.02 restatements of the sealed list 5 from line 10 to 11).
RARE_ROUTINE_CODES = frozenset({"5.04", "5.05", "5.06", "5.08"})
RARE_ROUTINE_SOURCES = frozenset()
RARE_ROUTINE_MULT = 0.25


# ---- NYSE trading calendar (deterministic, zero lookahead) ------------------

def _easter_sunday(year):
    """Anonymous Gregorian Easter algorithm."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return _dt.date(year, month, day)


def _observed(d):
    if d.weekday() == 5:
        return d - _dt.timedelta(days=1)
    if d.weekday() == 6:
        return d + _dt.timedelta(days=1)
    return d


def _nth_weekday(year, month, weekday, n):
    first = _dt.date(year, month, 1)
    delta = (weekday - first.weekday()) % 7
    return first + _dt.timedelta(days=delta + 7 * (n - 1))


def _last_weekday(year, month, weekday):
    nxt = _dt.date(year + 1, 1, 1) if month == 12 else _dt.date(year, month + 1, 1)
    last = nxt - _dt.timedelta(days=1)
    delta = (last.weekday() - weekday) % 7
    return last - _dt.timedelta(days=delta)


_HOLIDAY_CACHE = {}


def _nyse_holidays(year):
    hol = _HOLIDAY_CACHE.get(year)
    if hol is not None:
        return hol
    s = {
        _observed(_dt.date(year, 1, 1)),
        _nth_weekday(year, 1, 0, 3),        # MLK Day
        _nth_weekday(year, 2, 0, 3),        # Presidents Day
        _easter_sunday(year) - _dt.timedelta(days=2),  # Good Friday
        _last_weekday(year, 5, 0),          # Memorial Day
        _observed(_dt.date(year, 7, 4)),    # Independence Day
        _nth_weekday(year, 9, 0, 1),        # Labor Day
        _nth_weekday(year, 11, 3, 4),       # Thanksgiving
        _observed(_dt.date(year, 12, 25)),  # Christmas
    }
    if year >= 2022:
        s.add(_observed(_dt.date(year, 6, 19)))  # Juneteenth
    # No Friday closure when 1 January falls on a Saturday: NYSE Rule 7.2 keeps the market open on the last day of
    # the year (it traded on 31 December 2021).
    _HOLIDAY_CACHE[year] = frozenset(s)
    return _HOLIDAY_CACHE[year]


def is_trading_day(day):
    """True if `day` is a Monday-Friday NYSE trading day."""
    if isinstance(day, str):
        day = _dt.date.fromisoformat(day[:10])
    return day.weekday() < 5 and day not in _nyse_holidays(day.year)


def trading_days_between(lo, hi):
    """Sorted list of NYSE trading days in [lo, hi] inclusive."""
    if isinstance(lo, str):
        lo = _dt.date.fromisoformat(lo[:10])
    if isinstance(hi, str):
        hi = _dt.date.fromisoformat(hi[:10])
    out = []
    cur = lo
    step = _dt.timedelta(days=1)
    while cur <= hi:
        if is_trading_day(cur):
            out.append(cur)
        cur += step
    return out


# ---- Statistical helpers ----------------------------------------------------

def nb_upper_tail(k, mu, var):
    """P(X >= k) under an overdispersed Negative Binomial (var >= mu + PHI_MIN * mu^2)."""
    if k <= 0:
        return 1.0
    mu = max(float(mu), MU_FLOOR)
    v = max(float(var), mu + PHI_MIN * mu * mu)
    r = (mu * mu) / (v - mu)
    p = r / (r + mu)
    val = float(stats.nbinom.sf(k - 1, r, p))
    if math.isnan(val) or val < 0.0:
        return 0.0
    return min(val, 1.0)


def _nb_upper_tail_vec(k_arr, mu_arr, phi_arr):
    """Vectorized P(X >= k) for Negative Binomial with variance = mu + phi * mu^2."""
    if len(k_arr) == 0:
        return np.zeros(0, dtype=float)
    mu = np.maximum(np.asarray(mu_arr, dtype=float), MU_FLOOR)
    phi = np.maximum(np.asarray(phi_arr, dtype=float), PHI_FLOOR)
    k = np.asarray(k_arr, dtype=float)
    r = 1.0 / phi
    p = r / (r + mu)
    vals = stats.nbinom.sf(k - 1.0, r, p)
    vals = np.where(np.isnan(vals) | (vals < 0.0), 0.0, vals)
    return np.minimum(vals, 1.0)


def _pooled_rate_and_phi(k_list, n_list, n_now):
    """Exposure-weighted pooled rate -> expected count at `n_now` plus
    empirical-Bayes shrunk overdispersion phi (prior weight PHI_PRIOR_WEIGHT
    toward PHI_MIN).

    Using pooled rate sum(k_i)/sum(N_i) avoids the scaling-variance artifact
    where a single historical filing in a tiny-denominator year blows up
    sample variance after scaling by N_now / N_past.
    """
    m = len(k_list)
    if m == 0:
        return 0.0, PHI_MIN
    tot_k = float(sum(k_list))
    tot_n = float(sum(n_list))
    if tot_n > 0.0:
        rho = tot_k / tot_n
        mu_now = n_now * rho
        terms = []
        for ki, ni in zip(k_list, n_list):
            mi = ni * rho
            if mi > 0.0:
                terms.append((max(0.0, (ki - mi) * (ki - mi) - mi), mi * mi))
        # One scheduled day (an industry's yearly conference) must not set the spread of every other day: the
        # largest excesses are left out. The mean keeps them, so the expected count stays on the careful side.
        terms.sort(key=lambda t: t[0] / t[1], reverse=True)
        drop = int(math.ceil(PHI_TRIM * len(terms))) if len(terms) >= PHI_TRIM_MIN and tot_k / m >= PHI_TRIM_MU else 0
        num = PHI_PRIOR_WEIGHT * PHI_MIN
        den = PHI_PRIOR_WEIGHT
        for e, m2 in terms[drop:]:
            num += e
            den += m2
        phi = max(PHI_FLOOR, num / den)
        return mu_now, phi
    mu_now = tot_k / float(m)
    return mu_now, PHI_MIN


def _phi_seasonal(k_list, n_list, seas_rates):
    """Spread of the trailing windows around what each one's OWN season led to expect. An industry's yearly
    conference in January is not a reason to expect random jumps in March (drug companies and item 7.01: one
    conference day made the spread 1.33; its own season explains it)."""
    tot_k, tot_n = float(sum(k_list)), float(sum(n_list))
    if tot_n <= 0.0 or not k_list:
        return PHI_MIN
    rho = tot_k / tot_n
    terms = []
    for ki, ni, sr in zip(k_list, n_list, seas_rates):
        mi = ni * max(rho, sr)
        if mi > 0.0:
            terms.append((max(0.0, (ki - mi) * (ki - mi) - mi) if ki > mi else 0.0, mi * mi))
    terms.sort(key=lambda t: t[0] / t[1], reverse=True)
    drop = int(math.ceil(PHI_TRIM * len(terms))) if len(terms) >= PHI_TRIM_MIN and tot_k / len(k_list) >= PHI_TRIM_MU else 0
    num, den = PHI_PRIOR_WEIGHT * PHI_MIN, PHI_PRIOR_WEIGHT
    for e, m2 in terms[drop:]:
        num += e
        den += m2
    return max(PHI_FLOOR, num / den)


def by_qvalues(pvals, total_tests=None):
    """Benjamini-Yekutieli FDR-adjusted q-values (valid under arbitrary dependence).

    When `total_tests > len(pvals)`, the omitted `total_tests - len(pvals)` tests
    are implicitly `p = 1.0` (obs == 0), which preserves every q-value exactly
    without allocating millions of 1.0 entries.
    """
    n_obs = len(pvals)
    m = int(total_tests) if total_tests is not None else n_obs
    if n_obs == 0 or m == 0:
        return np.zeros(0, dtype=float)
    arr = np.asarray(pvals, dtype=float)
    # Exact harmonic number H_m = sum_{j=1..m} 1/j.
    c_m = float(np.sum(1.0 / np.arange(1, m + 1, dtype=float)))
    order = np.argsort(arr, kind="mergesort")
    sp = arr[order]
    ranks = np.arange(1, n_obs + 1, dtype=float)
    raw = sp * (m * c_m / ranks)
    adj = np.minimum.accumulate(raw[::-1])[::-1]
    adj = np.clip(adj, 0.0, 1.0)
    out = np.empty(n_obs, dtype=float)
    out[order] = adj
    return out


def bh_qvalues(pvals, total_tests=None):
    """Benjamini-Hochberg q-values, the rule the anomaly scan uses. Overlapping windows and neighbouring cells are
    positively dependent, where BH holds; BY's harmonic factor (about 12 here) costs power without need. Measured
    2026-11-24 on calm quarters: BY at 10% gave 0.00, 0.16 and 0.00 non-mechanical alarms a fortnight (2013 Q2,
    2017 Q2, 2019 Q3), BH at 10% gave 0.31, 0.16 and 0.00, BH at 20% the same. The gate is 1."""
    m = int(total_tests) if total_tests is not None else len(pvals)
    n = len(pvals)
    if n == 0 or m == 0:
        return np.zeros(0, dtype=float)
    arr = np.asarray(pvals, dtype=float)
    order = np.argsort(arr, kind="mergesort")
    adj = np.minimum.accumulate((arr[order] * (m / np.arange(1, n + 1, dtype=float)))[::-1])[::-1]
    out = np.empty(n, dtype=float)
    out[order] = np.clip(adj, 0.0, 1.0)
    return out


# ---- Point-in-time XBRL Assets lookup (strictly read-only) ------------------

def _xbrl_assets_for_ciks(ciks, before_ny_day):
    """Latest XBRL Assets (USD) filed strictly before `before_ny_day` per CIK.

    Reads the compact `<KAIJU_DATA>/skeleton/xbrl_assets.parquet` cache (~8 ms)
    when built, falling back to `kaiju.cohorts` raw SEC `sub`/`num` parquet
    read-only when available. Returns `{}` when unavailable.
    """
    if not ciks:
        return {}
    int_ciks = sorted({int(c) for c in ciks if c and str(c).isdigit()})
    if not int_ciks:
        return {}
    cutoff_ymd = int(before_ny_day.strftime("%Y%m%d"))
    cache_path = skeleton.xbrl_assets_path()
    if os.path.exists(cache_path):
        con = duckdb.connect()
        con.execute("SET enable_progress_bar=false")
        try:
            rows = con.execute("""
                SELECT cik, assets, filed
                FROM read_parquet(?)
                WHERE cik IN (SELECT unnest(?::BIGINT[]))
                  AND filed < ?
                QUALIFY row_number() OVER (PARTITION BY cik ORDER BY filed DESC) = 1
            """, [cache_path, int_ciks, cutoff_ymd]).fetchall()
        except Exception:
            return {}
        finally:
            con.close()
        return {str(int(r[0])): (float(r[1]), int(r[2])) for r in rows}

    if not cohorts.available():
        return {}
    con = cohorts._con()
    con.execute("SET enable_progress_bar=false")
    try:
        rows = con.execute("""
            WITH latest AS (
                SELECT s.cik, n.value AS assets, s.filed,
                       row_number() OVER (
                           PARTITION BY s.cik ORDER BY s.filed DESC, n.ddate DESC
                       ) AS rn
                FROM read_parquet(?, hive_partitioning=true) s
                JOIN read_parquet(?, hive_partitioning=true) n USING (adsh)
                WHERE s.cik IN (SELECT unnest(?::BIGINT[]))
                  AND s.filed < ?
                  AND s.form IN ('10-K', '10-Q', '10-K/A', '10-Q/A')
                  AND n.tag = 'Assets'
                  AND n.qtrs = 0
                  AND n.coreg IS NULL
                  AND n.value > 0
            )
            SELECT cik, assets, filed FROM latest WHERE rn = 1
        """, [cohorts._glob("sub"), cohorts._glob("num"), int_ciks, cutoff_ymd]).fetchall()
    except Exception:
        return {}
    finally:
        con.close()
    return {str(int(r[0])): (float(r[1]), int(r[2])) for r in rows}


def _xbrl_assets_history_for_ciks(ciks, max_ny_day):
    """All (filed_ymd, assets) rows before `max_ny_day` for a batch of CIKs."""
    if not ciks:
        return {}
    int_ciks = sorted({int(c) for c in ciks if c and str(c).isdigit()})
    if not int_ciks:
        return {}
    cutoff_ymd = int(max_ny_day.strftime("%Y%m%d"))
    cache_path = skeleton.xbrl_assets_path()
    if os.path.exists(cache_path):
        con = duckdb.connect()
        con.execute("SET enable_progress_bar=false")
        try:
            rows = con.execute("""
                SELECT cik, filed, assets
                FROM read_parquet(?)
                WHERE cik IN (SELECT unnest(?::BIGINT[]))
                  AND filed < ?
                ORDER BY 1, 2
            """, [cache_path, int_ciks, cutoff_ymd]).fetchall()
        except Exception:
            return {}
        finally:
            con.close()
    else:
        if not cohorts.available():
            return {}
        con = cohorts._con()
        con.execute("SET enable_progress_bar=false")
        try:
            rows = con.execute("""
                SELECT s.cik, s.filed, max(n.value) AS assets
                FROM read_parquet(?, hive_partitioning=true) s
                JOIN read_parquet(?, hive_partitioning=true) n USING (adsh)
                WHERE s.cik IN (SELECT unnest(?::BIGINT[]))
                  AND s.filed < ?
                  AND s.form IN ('10-K', '10-Q', '10-K/A', '10-Q/A')
                  AND n.tag = 'Assets'
                  AND n.qtrs = 0
                  AND n.coreg IS NULL
                  AND n.value > 0
                GROUP BY 1, 2
                ORDER BY 1, 2
            """, [cohorts._glob("sub"), cohorts._glob("num"), int_ciks, cutoff_ymd]).fetchall()
        except Exception:
            return {}
        finally:
            con.close()
    hist = collections.defaultdict(list)
    for cik, filed, val in rows:
        hist[str(int(cik))].append((int(filed), float(val)))
    return hist


def _lookup_from_assets_hist(assets_hist, cik, before_ny_day):
    seq = assets_hist.get(str(cik)) if cik else None
    if not seq:
        return None
    cutoff = int(before_ny_day.strftime("%Y%m%d"))
    best = None
    for filed, val in seq:
        if filed < cutoff:
            best = (val, filed)
        else:
            break
    return best


# ---- Data loading & workspace for fast daily/range evaluation ---------------

def _group_label(source, cell_group):
    if source == "sec_8k":
        return catalogue.sic_label(cell_group)
    if source == "federal_register":
        return cell_group[7:] if cell_group.startswith("fedreg:") else cell_group
    if source == "openfda":
        part = cell_group[4:] if cell_group.startswith("fda:") else cell_group
        return "openFDA " + part.replace("_", " ")
    if source == "doj_press":
        return "Department of Justice"
    if source in ("fdic_failures", "fdic_failed_banks"):
        return "FDIC Failed Banks"
    return cell_group


def _hist_5y_lo(day):
    return _dt.date(day.year - SEASON_YEARS, day.month, min(day.day, 28)) - _dt.timedelta(days=20)


class _CubeWorkspace:
    """Bounded-memory indexed view of the burst cube for [lo_day, hi_day].

    Only loads detailed history for cells that actually have >= 1 observation
    in the query range's W=10 lookback window, while keeping exact eligible
    cell counts `n_eligible[day]` across the entire 5-year universe so BY
    q-values are bit-for-bit identical to loading every zero-count cell.
    """

    def __init__(self, query_days, max_as_of, include_non_sec=True):
        self.query_days = sorted(query_days)
        lo_day, hi_day = self.query_days[0], self.query_days[-1]
        self.hist_lo = _dt.date(lo_day.year - SEASON_YEARS - 1, lo_day.month, min(lo_day.day, 28)) - _dt.timedelta(days=45)
        self.hi_day = hi_day
        self.max_as_of = max_as_of
        self.include_non_sec = include_non_sec

        self.tdays = trading_days_between(self.hist_lo, hi_day)
        self.tday_idx = {d: i for i, d in enumerate(self.tdays)}

        # For entity-set sources (sec_8k, openfda): cell -> {ny_day: set(entity_key)}
        self.cell_day_entities = collections.defaultdict(lambda: collections.defaultdict(set))
        self.cell_sorted_days = {}
        # For doc-unique sources (federal_register, doj_press, fdic_*):
        # cell -> (sorted_days, daily_counts, prefix_sums)
        self.cell_count_series = {}
        self.cell_meta = {}          # cell -> (kind, family)

        # Denominator data:
        # - Entity-set sources: denom_key -> {ny_day: set(entity_key)} + lazy 2-pointer cache
        self.group_day_entities = collections.defaultdict(lambda: collections.defaultdict(set))
        self.group_sorted_days = {}
        self._active_td_cache = {}   # denom_key -> list[int] indexed by tday_idx
        # - Doc-unique sources: denom_key -> (sorted_days, prefix_sums)
        self.group_count_series = {}

        # Rare-event trailing counts (tiny aggregated daily counts).
        self.code_day_counts = collections.defaultdict(lambda: collections.defaultdict(int))
        self.cs_day_counts = collections.defaultdict(lambda: collections.defaultdict(int))
        self.code_first_day = {}
        self.store_min_day = None
        self.n_eligible_by_day = {d: 0 for d in self.query_days}
        self._load_cube()

    def _load_cube(self):
        avail = skeleton.available_quarters("cube")
        if not avail:
            return
        q_hi = skeleton.quarter_of(self.hi_day)
        all_paths = [skeleton.cube_path(q) for q in avail if q <= q_hi]
        if not all_paths:
            return

        q_lo = skeleton.quarter_of(self.hist_lo)
        win_paths = [skeleton.cube_path(q) for q in avail if q_lo <= q <= q_hi]
        sources = list(skeleton.BURST_SOURCES) if self.include_non_sec else ["sec_8k"]

        # Earliest calendar date that can enter W=10 on the earliest query day.
        _wf, _wl, active_lo_excl = self.window_bounds(self.query_days[0], max(WINDOWS))
        active_lo_incl = active_lo_excl + _dt.timedelta(days=1)

        con = duckdb.connect()
        con.execute("SET TimeZone='UTC'")
        con.execute("SET memory_limit='768MB'")
        con.execute("SET preserve_insertion_order=false")
        con.execute("SET enable_progress_bar=false")
        try:
            # Earliest day in the store (from the first quarter file alone, ~5 ms).
            r_min = con.execute("""
                SELECT min(ny_day) FROM read_parquet(?)
                WHERE min_published_at <= ?
                  AND source IN (SELECT unnest(?::VARCHAR[]))
            """, [all_paths[0], self.max_as_of, sources]).fetchone()
            if r_min and r_min[0] is not None:
                self.store_min_day = r_min[0]

            if not win_paths:
                return

            # 1. Identify cells that have >= 1 observation in [active_lo_incl, hi_day].
            con.execute("""
                CREATE TEMP TABLE _active_cells AS
                SELECT DISTINCT source, code_system, cell_group, code
                FROM read_parquet(?)
                WHERE ny_day >= ? AND ny_day <= ?
                  AND min_published_at <= ?
                  AND source IN (SELECT unnest(?::VARCHAR[]))
            """, [win_paths, active_lo_incl, self.hi_day, self.max_as_of, sources])

            # 2. Code first-seen dates inside the 6-year window; only touch older
            # quarters if a code's earliest sighting is within NEW_CODE_DAYS of hi_day.
            new_cutoff = self.hi_day - _dt.timedelta(days=NEW_CODE_DAYS)
            need_older = []
            for cs, code, fd in con.execute("""
                SELECT code_system, code, min(ny_day) AS first_day
                FROM read_parquet(?)
                WHERE ny_day >= ? AND ny_day <= ?
                  AND min_published_at <= ?
                  AND source IN (SELECT unnest(?::VARCHAR[]))
                GROUP BY 1, 2
            """, [win_paths, self.hist_lo, self.hi_day, self.max_as_of, sources]).fetchall():
                self.code_first_day[(cs, code)] = fd
                if self.store_min_day is None or fd < self.store_min_day:
                    self.store_min_day = fd
                if fd > new_cutoff:
                    need_older.append((cs, code))

            older_paths = [p for p in all_paths if p not in set(win_paths)]
            if need_older and older_paths:
                need_codes = sorted({c for _cs, c in need_older})
                for cs, code, fd in con.execute("""
                    SELECT code_system, code, min(ny_day)
                    FROM read_parquet(?)
                    WHERE min_published_at <= ?
                      AND code IN (SELECT unnest(?::VARCHAR[]))
                    GROUP BY 1, 2
                """, [older_paths, self.max_as_of, need_codes]).fetchall():
                    if (cs, code) in self.code_first_day and fd < self.code_first_day[(cs, code)]:
                        self.code_first_day[(cs, code)] = fd

            # 3. Exact eligible cell count per query day (all cells active in [d - 5y, d]).
            q_pairs = [(d, _hist_5y_lo(d)) for d in self.query_days]
            if len(q_pairs) == 1:
                qd, qlo = q_pairs[0]
                n_el = con.execute("""
                    SELECT count(DISTINCT (source, code_system, cell_group, code))
                    FROM read_parquet(?)
                    WHERE ny_day >= ? AND ny_day <= ?
                      AND min_published_at <= ?
                      AND source IN (SELECT unnest(?::VARCHAR[]))
                """, [win_paths, qlo, qd, self.max_as_of, sources]).fetchone()[0]
                self.n_eligible_by_day[qd] = int(n_el or 0)
            else:
                con.execute("CREATE TEMP TABLE _qdays (qd DATE, qlo DATE)")
                con.executemany("INSERT INTO _qdays VALUES (?, ?)", q_pairs)
                for qd, cnt in con.execute("""
                    WITH cd AS (
                        SELECT DISTINCT source, code_system, cell_group, code, ny_day
                        FROM read_parquet(?)
                        WHERE ny_day >= ? AND ny_day <= ?
                          AND min_published_at <= ?
                          AND source IN (SELECT unnest(?::VARCHAR[]))
                    )
                    SELECT q.qd, count(DISTINCT (c.source, c.code_system, c.cell_group, c.code))
                    FROM _qdays q
                    JOIN cd c ON c.ny_day >= q.qlo AND c.ny_day <= q.qd
                    GROUP BY 1
                """, [win_paths, _hist_5y_lo(self.query_days[0]), self.hi_day,
                      self.max_as_of, sources]).fetchall():
                    self.n_eligible_by_day[qd] = int(cnt or 0)

            # 4. Trailing daily code/code_system counts for rare-event ranking.
            rare_lo = self.tdays[max(0, bisect.bisect_left(self.tdays, self.query_days[0]) - ACTIVE_LOOKBACK_TD - 2)]
            for ny_d, cs, code, n in con.execute("""
                SELECT ny_day, code_system, code, count(*)
                FROM read_parquet(?)
                WHERE ny_day >= ? AND ny_day <= ?
                  AND min_published_at <= ?
                  AND source IN (SELECT unnest(?::VARCHAR[]))
                GROUP BY 1, 2, 3
            """, [win_paths, rare_lo, self.hi_day, self.max_as_of, sources]).fetchall():
                self.code_day_counts[(cs, code)][ny_d] = int(n)
                self.cs_day_counts[cs][ny_d] += int(n)

            # 5a. Load entity-set sources (sec_8k, openfda) ONLY for active cells
            # via direct Parquet SEMI JOIN (pushdown, zero full-table copy).
            # For single-day queries, restrict to the calendar intervals that
            # actually enter current, trailing-60d, or 5y seasonal baselines
            # (~6x fewer rows than scanning all 1,600 days); cadence checks for
            # the 0-5 significant episodes query the trailing year on demand.
            set_sources = [s for s in sources if s not in _DOC_UNIQUE_SOURCES]
            if set_sources:
                if len(self.query_days) == 1:
                    qd = self.query_days[0]
                    # Union of [day - 135 cal days, day] (covers W=10 + 10td guard + 60td trailing)
                    # and [anchor_y - 150d, anchor_y + 25d] for yr_back = 1..5 (the seasons of the trailing days too).
                    intervals = [(qd - _dt.timedelta(days=135), qd)]
                    for yb in range(1, SEASON_YEARS + 1):
                        anc = _dt.date(qd.year - yb, qd.month, min(qd.day, 28))
                        intervals.append((anc - _dt.timedelta(days=150), anc + _dt.timedelta(days=25)))
                    con.execute("CREATE TEMP TABLE _win_iv (lo DATE, hi DATE)")
                    con.executemany("INSERT INTO _win_iv VALUES (?, ?)", intervals)
                    r1_sql = """
                        SELECT c.ny_day, c.source, c.code_system, c.cell_group, c.code,
                               any_value(c.kind), any_value(c.family), list(c.entity_key)
                        FROM read_parquet(?) c
                        SEMI JOIN _active_cells a USING (source, code_system, cell_group, code)
                        WHERE c.ny_day >= ? AND c.ny_day <= ?
                          AND c.min_published_at <= ?
                          AND c.source IN (SELECT unnest(?::VARCHAR[]))
                          AND EXISTS (SELECT 1 FROM _win_iv iv WHERE c.ny_day BETWEEN iv.lo AND iv.hi)
                        GROUP BY 1, 2, 3, 4, 5
                    """
                else:
                    r1_sql = """
                        SELECT c.ny_day, c.source, c.code_system, c.cell_group, c.code,
                               any_value(c.kind), any_value(c.family), list(c.entity_key)
                        FROM read_parquet(?) c
                        SEMI JOIN _active_cells a USING (source, code_system, cell_group, code)
                        WHERE c.ny_day >= ? AND c.ny_day <= ?
                          AND c.min_published_at <= ?
                          AND c.source IN (SELECT unnest(?::VARCHAR[]))
                        GROUP BY 1, 2, 3, 4, 5
                    """
                for ny_d, src, cs, cg, code, k_name, fam, eks in con.execute(
                    r1_sql, [win_paths, self.hist_lo, self.hi_day, self.max_as_of, set_sources]
                ).fetchall():
                    cell = (src, cs, cg, code)
                    self.cell_day_entities[cell][ny_d] = set(eks)
                    if cell not in self.cell_meta:
                        self.cell_meta[cell] = (k_name, fam)

                active_sics = [r[0] for r in con.execute(
                    "SELECT DISTINCT cell_group FROM _active_cells WHERE source = 'sec_8k'"
                ).fetchall()]
                if active_sics:
                    for ny_d, cg, eks in con.execute("""
                        SELECT ny_day, cell_group, list(DISTINCT entity_key)
                        FROM read_parquet(?)
                        WHERE source = 'sec_8k'
                          AND cell_group IN (SELECT unnest(?::VARCHAR[]))
                          AND ny_day >= ? AND ny_day <= ?
                          AND min_published_at <= ?
                        GROUP BY 1, 2
                    """, [win_paths, active_sics, self.hist_lo, self.hi_day, self.max_as_of]).fetchall():
                        self.group_day_entities[("sec_8k", cg)][ny_d] = set(eks)

                has_fda = con.execute(
                    "SELECT count(*) FROM _active_cells WHERE source = 'openfda'"
                ).fetchone()[0]
                if has_fda:
                    for ny_d, eks in con.execute("""
                        SELECT ny_day, list(DISTINCT entity_key)
                        FROM read_parquet(?)
                        WHERE source = 'openfda'
                          AND ny_day >= ? AND ny_day <= ?
                          AND min_published_at <= ?
                        GROUP BY 1
                    """, [win_paths, self.hist_lo, self.hi_day, self.max_as_of]).fetchall():
                        self.group_day_entities[("openfda", "*")][ny_d] = set(eks)

            # 5b. Load doc-unique sources (federal_register, doj_press, fdic_*) as
            # compact daily integer counts (zero UUID sets!).
            cnt_sources = [s for s in sources if s in _DOC_UNIQUE_SOURCES]
            if cnt_sources:
                raw_cnt = collections.defaultdict(list)
                for ny_d, src, cs, cg, code, k_name, fam, n in con.execute("""
                    SELECT c.ny_day, c.source, c.code_system, c.cell_group, c.code,
                           any_value(c.kind), any_value(c.family), count(*)
                    FROM read_parquet(?) c
                    SEMI JOIN _active_cells a USING (source, code_system, cell_group, code)
                    WHERE c.ny_day >= ? AND c.ny_day <= ?
                      AND c.min_published_at <= ?
                      AND c.source IN (SELECT unnest(?::VARCHAR[]))
                    GROUP BY 1, 2, 3, 4, 5
                    ORDER BY 2, 3, 4, 5, 1
                """, [win_paths, self.hist_lo, self.hi_day, self.max_as_of, cnt_sources]).fetchall():
                    cell = (src, cs, cg, code)
                    raw_cnt[cell].append((ny_d, int(n)))
                    if cell not in self.cell_meta:
                        self.cell_meta[cell] = (k_name, fam)
                for cell, seq in raw_cnt.items():
                    days_l = [x[0] for x in seq]
                    cnts_l = [x[1] for x in seq]
                    ps = [0]
                    acc = 0
                    for v in cnts_l:
                        acc += v
                        ps.append(acc)
                    self.cell_count_series[cell] = (days_l, cnts_l, ps)

                raw_grp = collections.defaultdict(list)
                for src, ny_d, n in con.execute("""
                    SELECT source, ny_day, count(DISTINCT entity_key)
                    FROM read_parquet(?)
                    WHERE ny_day >= ? AND ny_day <= ?
                      AND min_published_at <= ?
                      AND source IN (SELECT unnest(?::VARCHAR[]))
                    GROUP BY 1, 2
                    ORDER BY 1, 2
                """, [win_paths, self.hist_lo, self.hi_day, self.max_as_of, cnt_sources]).fetchall():
                    raw_grp[(src, "*")].append((ny_d, int(n)))
                for dk, seq in raw_grp.items():
                    days_l = [x[0] for x in seq]
                    ps = [0]
                    acc = 0
                    for _d, v in seq:
                        acc += v
                        ps.append(acc)
                    self.group_count_series[dk] = (days_l, ps)
        finally:
            con.close()

        self.cell_sorted_days = {
            cell: sorted(dm.keys()) for cell, dm in self.cell_day_entities.items()
        }
        self.group_sorted_days = {
            g: sorted(dm.keys()) for g, dm in self.group_day_entities.items()
        }
        self.loaded_cells = sorted(set(self.cell_day_entities) | set(self.cell_count_series))

    def window_bounds(self, end_day, w):
        """Return (win_first_day, win_end_day, prev_td_exclusive) for window length W trading days."""
        pos = bisect.bisect_right(self.tdays, end_day) - 1
        if pos < 0:
            return end_day, end_day, end_day - _dt.timedelta(days=1)
        if w == 1:
            prev_td = self.tdays[pos - 1] if pos > 0 else end_day - _dt.timedelta(days=1)
            if end_day == self.tdays[pos]:
                first_d = prev_td + _dt.timedelta(days=1)
            else:
                first_d = self.tdays[pos] + _dt.timedelta(days=1)
                prev_td = self.tdays[pos]
            return first_d, end_day, prev_td
        start_pos = max(0, pos - w + 1)
        prev_td = self.tdays[start_pos - 1] if start_pos > 0 else self.tdays[0] - _dt.timedelta(days=1)
        return self.tdays[start_pos], end_day, prev_td

    def _distinct_entities(self, day_map, sorted_days, lo_excl, hi_incl):
        i0 = bisect.bisect_right(sorted_days, lo_excl)
        i1 = bisect.bisect_right(sorted_days, hi_incl)
        if i0 >= i1:
            return 0
        if i1 - i0 == 1:
            return len(day_map[sorted_days[i0]])
        acc = set()
        for i in range(i0, i1):
            acc |= day_map[sorted_days[i]]
        return len(acc)

    def cell_window_count(self, cell, lo_excl, hi_incl):
        """Distinct entities in `cell` over (lo_excl, hi_incl]."""
        cs = self.cell_count_series.get(cell)
        if cs is not None:
            days_l, _cnts, ps = cs
            i0 = bisect.bisect_right(days_l, lo_excl)
            i1 = bisect.bisect_right(days_l, hi_incl)
            return ps[i1] - ps[i0]
        return self._distinct_entities(self.cell_day_entities[cell], self.cell_sorted_days[cell], lo_excl, hi_incl)

    def _ensure_active_td_series(self, denom_key):
        """Exact 252-trading-day distinct active-filer count at every trading day
        via an O(N) 2-pointer sliding Counter (zero approximation)."""
        cached = self._active_td_cache.get(denom_key)
        if cached is not None:
            return cached
        dm = self.group_day_entities.get(denom_key)
        if not dm:
            arr = [0] * len(self.tdays)
            self._active_td_cache[denom_key] = arr
            return arr
        sd = self.group_sorted_days[denom_key]
        n_sd = len(sd)
        counts = collections.Counter()
        arr = [0] * len(self.tdays)
        left = 0
        right = 0
        sentinel = _dt.date(1900, 1, 1)
        for pos, td in enumerate(self.tdays):
            while right < n_sd and sd[right] <= td:
                for ek in dm[sd[right]]:
                    counts[ek] += 1
                right += 1
            lo_excl = self.tdays[pos - ACTIVE_LOOKBACK_TD] if pos >= ACTIVE_LOOKBACK_TD else sentinel
            while left < right and sd[left] <= lo_excl:
                for ek in dm[sd[left]]:
                    v = counts[ek] - 1
                    if v <= 0:
                        del counts[ek]
                    else:
                        counts[ek] = v
                left += 1
            arr[pos] = len(counts)
        self._active_td_cache[denom_key] = arr
        return arr

    def active_filers(self, denom_key, as_of_day):
        """Distinct active entities in trailing 252 trading days up to `as_of_day`."""
        gc = self.group_count_series.get(denom_key)
        if gc is not None:
            days_l, ps = gc
            pos = bisect.bisect_right(self.tdays, as_of_day) - 1
            if pos < 0:
                return 0
            lo_excl = self.tdays[pos - ACTIVE_LOOKBACK_TD] if pos >= ACTIVE_LOOKBACK_TD else _dt.date(1900, 1, 1)
            i0 = bisect.bisect_right(days_l, lo_excl)
            i1 = bisect.bisect_right(days_l, as_of_day)
            return ps[i1] - ps[i0]

        idx = self.tday_idx.get(as_of_day)
        if idx is not None:
            return self._ensure_active_td_series(denom_key)[idx]
        # Weekend/holiday query day: exact fallback.
        dm = self.group_day_entities.get(denom_key)
        if not dm:
            return 0
        pos = bisect.bisect_right(self.tdays, as_of_day) - 1
        if pos < 0:
            return 0
        lo_excl = self.tdays[pos - ACTIVE_LOOKBACK_TD] if pos >= ACTIVE_LOOKBACK_TD else _dt.date(1900, 1, 1)
        return self._distinct_entities(dm, self.group_sorted_days[denom_key], lo_excl, as_of_day)

    def season_rate(self, cell, denom_key, day, w):
        """Rate of the cell around the same time of year in the five years before `day` (a trailing window's own
        season). Past only: every window used ends before `day`."""
        tk = tn = 0
        step = max(w, 5)
        for yb in range(1, SEASON_YEARS + 1):
            anc = _dt.date(day.year - yb, day.month, min(day.day, 28))
            pa = bisect.bisect_right(self.tdays, anc) - 1
            for shift in (-step, 0, step):
                i = pa + shift
                if 0 <= i < len(self.tdays) and self.tdays[i] < day:
                    d = self.tdays[i]
                    _f, _l, lo = self.window_bounds(d, w)
                    tk += self.cell_window_count(cell, lo, d)
                    tn += self.active_filers(denom_key, d)
        return tk / float(tn) if tn else 0.0

    def mechanical_reason(self, cell, end_day, win_lo_excl):
        """Return a reason string if the cell is mechanical, else None (strictly past-only)."""
        src, cs, cg, code = cell
        _k_name, fam = self.cell_meta.get(cell, ("", ""))

        if src == "sec_8k" and cg in MECHANICAL_SICS:
            return MECHANICAL_SICS[cg]
        if fam == "structured_pool":
            return "structured_pool"

        # New code in its first year (except shock codes).
        first_d = self.code_first_day.get((cs, code))
        if (first_d is not None and self.store_min_day is not None
                and code not in catalogue.SHOCK_CODES
                and (first_d - self.store_min_day).days >= 30
                and (end_day - first_d).days < NEW_CODE_DAYS):
            return "new_code_first_year"

        # Cadence filter: strictly past trailing 252 trading days before `win_lo_excl`.
        pos = bisect.bisect_right(self.tdays, win_lo_excl) - 1
        if pos < 0:
            return None
        lo_excl = self.tdays[pos - ACTIVE_LOOKBACK_TD] if pos >= ACTIVE_LOOKBACK_TD else _dt.date(1900, 1, 1)

        cseries = self.cell_count_series.get(cell)
        if cseries is not None:
            sd, cnts, _ps = cseries
            i0 = bisect.bisect_right(sd, lo_excl)
            i1 = bisect.bisect_right(sd, win_lo_excl)
            if i1 - i0 < CADENCE_MIN_ACTIVE_DAYS:
                return None
            day_cnt_iter = [(sd[i], cnts[i]) for i in range(i0, i1)]
        elif len(self.query_days) == 1:
            # Single-day workspace trimmed cell_day_entities to baseline intervals,
            # so fetch the exact trailing-252-day daily counts for this one cell.
            day_cnt_iter = _cell_daily_counts_from_cube(src, cs, cg, code, lo_excl, win_lo_excl, self.max_as_of)
            if len(day_cnt_iter) < CADENCE_MIN_ACTIVE_DAYS:
                return None
        else:
            dm = self.cell_day_entities.get(cell)
            if not dm:
                return None
            sd = self.cell_sorted_days[cell]
            i0 = bisect.bisect_right(sd, lo_excl)
            i1 = bisect.bisect_right(sd, win_lo_excl)
            if i1 - i0 < CADENCE_MIN_ACTIVE_DAYS:
                return None
            day_cnt_iter = [(sd[i], len(dm[sd[i]])) for i in range(i0, i1)]

        dow_counts = collections.Counter()
        dom_counts = collections.Counter()
        months = set()
        total = 0
        for d, cnt in day_cnt_iter:
            dow_counts[d.weekday()] += cnt
            dom_counts[d.day] += cnt
            months.add((d.year, d.month))
            total += cnt

        if total <= 0:
            return None
        if dow_counts[end_day.weekday()] / float(total) >= CADENCE_SHARE_THRESHOLD:
            return "day_of_week_cadence"

        if len(months) >= CADENCE_MIN_ACTIVE_MONTHS:
            dom_near = sum(dom_counts.get(end_day.day + off, 0) for off in (-1, 0, 1))
            if dom_near / float(total) >= CADENCE_SHARE_THRESHOLD:
                return "monthly_cadence"
        return None


def _cell_daily_counts_from_cube(source, code_system, cell_group, code, lo_excl, hi_incl, as_of_ts):
    """[(ny_day, distinct entities)] of one cell in (lo_excl, hi_incl], public by `as_of_ts`, in day order."""
    paths = [skeleton.cube_path(q) for q in skeleton.available_quarters("cube")
             if skeleton.quarter_of(lo_excl) <= q <= skeleton.quarter_of(hi_incl)]
    if not paths:
        return []
    con = duckdb.connect()
    con.execute("SET TimeZone='UTC'")
    con.execute("SET enable_progress_bar=false")
    try:
        return con.execute("""
            SELECT ny_day, count(DISTINCT entity_key) FROM read_parquet(?)
            WHERE source = ? AND code_system = ? AND cell_group = ? AND code = ?
              AND ny_day > ? AND ny_day <= ? AND min_published_at <= ?
            GROUP BY 1 ORDER BY 1
        """, [paths, source, code_system, cell_group, code, lo_excl, hi_incl, as_of_ts]).fetchall()
    finally:
        con.close()


def _doc_ids_for_episode(source, code_system, cell_group, code, lo_excl, hi_incl, as_of_ts):
    """Fetch deterministic sorted doc_ids for one significant episode (strictly <= as_of)."""
    tbl = skeleton.read_codes(
        start_day=lo_excl + _dt.timedelta(days=1),
        end_day=hi_incl,
        as_of=as_of_ts,
        sources=[source],
        code_systems=[code_system],
    )
    if tbl.num_rows == 0:
        return []
    out = set()
    d_col = tbl.column("doc_id").to_pylist()
    c_col = tbl.column("code").to_pylist()
    k_col = tbl.column("kind").to_pylist()
    co_col = tbl.column("company").to_pylist()
    cik_col = tbl.column("cik").to_pylist()
    sic_col = tbl.column("sic").to_pylist()
    for i in range(tbl.num_rows):
        if c_col[i] != code:
            continue
        cg, _ek = skeleton._cell_group_and_entity(source, k_col[i], co_col[i], cik_col[i], sic_col[i], d_col[i])
        if cg == cell_group:
            out.add(d_col[i])
    return sorted(out)


def _rarity(cnt, tot, share):
    return "%s of the past year's %s notices of this source are of this kind (%s%%)" % (
        format(cnt, ","), format(tot, ","), "%.1f" % (100 * share) if share >= 0.001 else "%.2g" % (100 * share))


def _ymd(n):
    n = str(n)
    return "%s-%s-%s" % (n[:4], n[4:6], n[6:8])


@functools.lru_cache(maxsize=2)
def _name_partners(stamp):
    """{cik: [(other cik, since)]}: CIKs whose 8-Ks were filed under exactly the same company name, from the day both
    had used it. A joint 8-K of a parent and its utility or bank is stored under the subsidiary's CIK with the
    parent's name (PG&E Corp's Chapter 11 notice of 14 January 2019 under CIK 75488), and only the parent files XBRL
    assets, so the rarest filing of a $140 billion company was ranked as if its size were unknown."""
    con = duckdb.connect()
    try:
        rows = con.execute("""
            WITH n AS (SELECT cik, lower(trim(company)) AS nm, min(ny_day) AS first
                       FROM read_parquet(?) WHERE source = 'sec_8k' AND cik IS NOT NULL AND company IS NOT NULL GROUP BY 1, 2)
            SELECT a.cik, b.cik, greatest(a.first, b.first) FROM n a JOIN n b ON a.nm = b.nm AND a.cik <> b.cik
        """, [os.path.join(skeleton.codes_dir(), "*.parquet")]).fetchall()
    except Exception:
        return {}
    finally:
        con.close()
    out = collections.defaultdict(list)
    for a, b, since in rows:
        out[str(a)].append((str(b), since))
    return dict(out)


def _partner_assets(ciks, day, assets_hist=None):
    """Assets filed before `day` for CIKs that have none of their own, by a CIK sharing the filer name (see above)."""
    try:
        stamp = max((os.path.getmtime(p) for p in [skeleton.codes_dir()] if os.path.exists(p)), default=0)
    except OSError:
        stamp = 0
    partners = _name_partners(stamp)
    norm = lambda c: str(int(c)) if str(c).isdigit() else str(c)       # the skeleton may pad a CIK; the assets file does not
    want = {c: [norm(b) for b, since in partners.get(str(c), []) if since <= day] for c in ciks}   # the joint filing itself shows the name
    flat = {b for bs in want.values() for b in bs}
    if not flat:
        return {}
    if assets_hist is not None:
        got = {b: v for b in flat for v in [_lookup_from_assets_hist(assets_hist, b, day)] if v is not None}
    else:
        got = _xbrl_assets_for_ciks(flat, day)
    out = {}
    for c, bs in want.items():
        best = max((got[b] + (b,) for b in bs if b in got), default=None)
        if best:
            out[c] = best
    return out


def _rank_rare(day, as_of_ts, ws, assets_hist=None, skip_systems=()):
    """Rank single rare filings on `day` (published_at <= as_of_ts).

    Prevents the list from turning into a plain wall of micro-cap bankruptcies
    via three mechanisms:
      1. Logarithmic surprisal (-ln(share)) instead of explosive linear 1/rate.
      2. Point-in-time XBRL Assets size multiplier (filed < day) where present.
      3. Per-code diversity cap (at most RARE_PER_CODE_CAP entries per code), and one entry a company (its rarest
         filing), so one company's merger closing cannot take four of the ten.
    The day's filings are those after the last trading day, as the day reader reads them: a filing of a Saturday or
    a market holiday belongs to the next trading day (it was dropped before, December 2026).
    """
    pos = bisect.bisect_left(ws.tdays, day) - 1
    prev = ws.tdays[pos] if pos >= 0 else day - _dt.timedelta(days=1)
    tbl = skeleton.read_codes(start_day=prev + _dt.timedelta(days=1), end_day=day, as_of=as_of_ts)
    known = min(day, skeleton.ny_date(as_of_ts)) if as_of_ts is not None else day   # sizes filed by as_of (a rewound page)
    if tbl.num_rows == 0:
        return []

    lo_excl = ws.tdays[pos - ACTIVE_LOOKBACK_TD] if pos >= ACTIVE_LOOKBACK_TD else _dt.date(1900, 1, 1)
    hi_past = prev

    cs_totals = {}
    code_counts = {}
    for cs, dm in ws.cs_day_counts.items():
        cs_totals[cs] = sum(v for d, v in dm.items() if lo_excl < d <= hi_past)
    for key, dm in ws.code_day_counts.items():
        code_counts[key] = sum(v for d, v in dm.items() if lo_excl < d <= hi_past)

    d_col = tbl.column("doc_id").to_pylist()
    s_col = tbl.column("source").to_pylist()
    cs_col = tbl.column("code_system").to_pylist()
    c_col = tbl.column("code").to_pylist()
    k_col = tbl.column("kind").to_pylist()
    f_col = tbl.column("family").to_pylist()
    co_col = tbl.column("company").to_pylist()
    cik_col = tbl.column("cik").to_pylist()
    sic_col = tbl.column("sic").to_pylist()

    candidates = []
    need_ciks = set()
    for i in range(tbl.num_rows):
        src = s_col[i]
        if src not in skeleton.BURST_SOURCES:
            continue
        cs = cs_col[i]
        if cs in skip_systems:
            continue
        code = c_col[i]
        fam = f_col[i]
        sic = sic_col[i]
        if code in _RARE_SKIP_CODES or fam == "structured_pool":
            continue
        if src == "sec_8k" and sic and sic[:3] in MECHANICAL_SICS and code != "6.04":
            continue
        tot = cs_totals.get(cs, 0)
        cnt = code_counts.get((cs, code), 0)
        share = (cnt + 0.5) / (tot + 1.0) if tot > 0 else 0.01
        is_shock = code in catalogue.SHOCK_CODES
        if share > RARE_MAX_SHARE and not is_shock:
            continue
        candidates.append((i, src, cs, code, k_col[i], co_col[i], cik_col[i], cnt, tot, share))
        if src == "sec_8k" and cik_col[i]:
            need_ciks.add(cik_col[i])

    if not candidates:
        return []

    if assets_hist is not None:
        assets_map = {}
        for cik in need_ciks:
            got = _lookup_from_assets_hist(assets_hist, cik, known)
            if got is not None:
                assets_map[cik] = got
    else:
        assets_map = _xbrl_assets_for_ciks(need_ciks, known)
    assets_map.update(_partner_assets(need_ciks - set(assets_map), known, assets_hist))

    scored = []
    for _i, src, cs, code, k_name, comp, cik, cnt, tot, share in candidates:
        surprisal = -math.log(min(max(share, 1e-9), 1.0))
        asset_info = assets_map.get(cik) if cik else None
        if asset_info is not None:
            assets_usd, filed_ymd = asset_info[:2]
            log10_m = max(0.0, math.log10(max(assets_usd, 1.0) / 1e6))
            size_mult = 1.0 + 0.25 * log10_m
            why = "%s; assets $%s million (filed %s%s)" % (_rarity(cnt, tot, share), format(round(assets_usd / 1e6), ","), _ymd(filed_ymd),
                                                         ", by CIK %s, which files under the same name" % asset_info[2] if len(asset_info) > 2 else "")
        else:
            size_mult = 1.0
            why = "%s; the company's size was not on file by then" % _rarity(cnt, tot, share)
        score = surprisal * size_mult
        if code in RARE_ROUTINE_CODES or src in RARE_ROUTINE_SOURCES:
            score *= RARE_ROUTINE_MULT
            why += "; a routine item, ranked below the rest"
        score = round(score, 4)
        scored.append((-score, d_col[_i], {
            "doc_id": d_col[_i],
            "company": comp,
            "cik": cik,
            "code": code,
            "kind": k_name,
            "source": src,
            "code_system": cs,
            "rarity": score,
            "p": math.exp(-score),          # only to rank rare filings beside bursts; not a tested probability
            "ny_day": day.isoformat(),
            "why": why,
        }))

    scored.sort(key=lambda x: (x[0], x[1]))
    per_code = collections.Counter()
    out, seen = [], set()
    for _neg, _did, item in scored:
        key = (item["code_system"], item["code"])
        who = item.get("cik") or item["company"] or item["doc_id"]
        if per_code[key] >= RARE_PER_CODE_CAP or who in seen:
            continue
        per_code[key] += 1
        seen.add(who)
        out.append(item)
        if len(out) >= RARE_MAX_ITEMS:
            break
    return out


def tot_enough(k_list):
    """A seasonal spread is only estimable where the cell files regularly."""
    return bool(k_list) and sum(k_list) / float(len(k_list)) >= 1.0


COVER_MIN_DOCS, COVER_MIN_DAYS = 20, 5
COVER_MIN_SHARE = 0.20


def uncovered_systems(ws, day, pos_day):
    """Code systems whose recent past is missing from the store, so that every one of their cells would look like a
    burst: codes on at least 5 of the last 10 trading days, and on under a fifth as large a share of the 60 trading
    days before the guard gap. Days are compared, not counts, so a real surge is never read as a gap. Such a source
    is reported as not covered and raises nothing."""
    out = []
    i_now = max(0, pos_day - 9)
    hi = i_now - TRAILING_GUARD_TD
    lo = max(0, hi - TRAILING_SHORT_TD)
    if hi <= lo:
        return out
    d_now, d_lo, d_hi = ws.tdays[i_now], ws.tdays[lo], ws.tdays[hi]
    for cs, days in ws.cs_day_counts.items():
        now = {d: n for d, n in days.items() if d_now <= d <= day}
        past = sum(1 for d in days if d_lo <= d < d_hi)
        if len(now) >= COVER_MIN_DAYS and sum(now.values()) >= COVER_MIN_DOCS \
                and past / (hi - lo) < COVER_MIN_SHARE * len(now) / 10.0:
            out.append(cs)
    return sorted(out)


def _eval_day(day, as_of_ts, ws, q_threshold=DEFAULT_Q, assets_hist=None, return_pvals=False):
    """Evaluate one NY date using workspace `ws` (strictly <= day and <= as_of_ts)."""
    pos_day = bisect.bisect_right(ws.tdays, day) - 1
    n_eligible = ws.n_eligible_by_day.get(day, 0)
    if pos_day < 0 or n_eligible == 0:
        res = {
            "day": day.isoformat(),
            "as_of": as_of_ts.isoformat(),
            "tested": 0,
            "significant": 0,
            "episodes": [],
            "candidates": [],
            "rare": _rank_rare(day, as_of_ts, ws, assets_hist=assets_hist),
            "note": "nothing unusual (no documents by as_of)",
        }
        if return_pvals:
            res["_pvals"] = []
        return res

    total_tests = len(WINDOWS) * n_eligible

    # Precompute baseline window endpoints for each W in WINDOWS.
    win_specs = {}
    for w in WINDOWS:
        win_first, win_last, win_lo_excl = ws.window_bounds(day, w)
        exact_wins = []
        seas_wins = []
        step = max(w, 5)
        for yr_back in range(1, SEASON_YEARS + 1):
            anchor = _dt.date(day.year - yr_back, day.month, min(day.day, 28))
            p_anc = bisect.bisect_right(ws.tdays, anchor) - 1
            if p_anc < 0:
                continue
            c_day = ws.tdays[p_anc]
            if c_day <= win_lo_excl:
                _ef, _el, e_lo = ws.window_bounds(c_day, w)
                exact_wins.append((e_lo, c_day))
            for shift in (-step, 0, step):
                pi = p_anc + shift
                if 0 <= pi < len(ws.tdays):
                    s_day = ws.tdays[pi]
                    if s_day <= win_lo_excl:
                        _sf, _sl, s_lo = ws.window_bounds(s_day, w)
                        seas_wins.append((s_lo, s_day))

        # Trailing 60 trading days with a TRAILING_GUARD_TD (10-trading-day) gap
        # before win_lo_excl so an unfolding multi-week shock does not contaminate
        # its own recent baseline mean or dispersion.
        trail_wins = []
        p_end = bisect.bisect_right(ws.tdays, win_lo_excl) - 1 - TRAILING_GUARD_TD
        n_blocks = TRAILING_SHORT_TD // w
        for b in range(n_blocks):
            bi = p_end - b * w
            if bi < 0:
                break
            b_day = ws.tdays[bi]
            _bf, _bl, b_lo = ws.window_bounds(b_day, w)
            trail_wins.append((b_lo, b_day))

        win_specs[w] = (win_first, win_last, win_lo_excl, exact_wins, seas_wins, trail_wins)

    # Evaluate only cells with obs >= 1 in the largest window (W=10), then
    # supply `total_tests = 3 * n_eligible` to BY so omitted obs=0 cells (p=1.0)
    # contribute their exact multiple-testing penalty.
    _wf10, wl10, lo10 = win_specs[max(WINDOWS)][:3]
    uncovered = uncovered_systems(ws, day, pos_day)
    day_active = [c for c in ws.loaded_cells if c[1] not in uncovered and ws.cell_window_count(c, lo10, wl10) > 0]

    obs_list = []
    mu_list = []
    phi_list = []
    records = []

    for w in WINDOWS:
        win_first, win_last, win_lo_excl, exact_wins, seas_wins, trail_wins = win_specs[w]
        for cell in day_active:
            obs = ws.cell_window_count(cell, win_lo_excl, win_last)
            if obs == 0:
                continue

            src, _cs, cg, _code = cell
            denom_key = ("sec_8k", cg) if src == "sec_8k" else (src, "*")
            n_now = max(ws.active_filers(denom_key, win_last), obs, 1)

            def window_kn(wins):
                ks, ns = [], []
                for lo_e, hi_i in wins:
                    ks.append(ws.cell_window_count(cell, lo_e, hi_i))
                    ns.append(ws.active_filers(denom_key, hi_i))
                return ks, ns

            k_ex, n_ex = window_kn(exact_wins)
            k_se, n_se = window_kn(seas_wins)
            k_tr, n_tr = window_kn(trail_wins)

            mu_ex, _phi_ex = _pooled_rate_and_phi(k_ex, n_ex, n_now)
            mu_se, phi_se = _pooled_rate_and_phi(k_se, n_se, n_now)
            mu_tr, phi_tr = _pooled_rate_and_phi(k_tr, n_tr, n_now)

            mu = max(MU_FLOOR, mu_ex, mu_se, mu_tr)
            if SEASONAL_PHI and obs >= SEASONAL_MIN_OBS and obs >= 2.0 * mu and tot_enough(k_tr):
                rates = [ws.season_rate(cell, denom_key, hi_i, w) for _lo, hi_i in trail_wins]
                phi_tr = min(phi_tr, _phi_seasonal(k_tr, n_tr, rates))
            phi = max(PHI_FLOOR, phi_se, phi_tr)
            obs_list.append(obs)
            mu_list.append(mu)
            phi_list.append(phi)
            records.append((w, cell, obs, mu, n_now, win_first, win_last, win_lo_excl))

    pvals = _nb_upper_tail_vec(obs_list, mu_list, phi_list)
    qvals = bh_qvalues(pvals, total_tests=total_tests)
    best_by_cell = {}
    for i, qv in enumerate(qvals):
        if pvals[i] > CANDIDATE_MAX_P:
            continue
        w, cell, obs, mu, n_now, win_first, win_last, win_lo_excl = records[i]
        pv = float(pvals[i])
        prev = best_by_cell.get(cell)
        if prev is None or (pv, w) < (prev[0], prev[1]):
            best_by_cell[cell] = (pv, w, float(qv), obs, mu, n_now, win_first, win_last, win_lo_excl)

    # Every significant cell, and the strongest near-misses so that a quiet day still shows what came closest
    # (always marked not significant).
    ranked = sorted(best_by_cell.items(), key=lambda kv: (kv[1][0], kv[0]))
    keep = [kv for i, kv in enumerate(ranked) if kv[1][2] <= q_threshold or i < CANDIDATE_MAX]
    candidates = []
    for cell, (pv, w, qv, obs, mu, n_now, win_first, win_last, win_lo_excl) in keep:
        src, cs, cg, code = cell
        k_name, _fam = ws.cell_meta.get(cell, ("", ""))
        mech = ws.mechanical_reason(cell, day, win_lo_excl)
        doc_ids = _doc_ids_for_episode(src, cs, cg, code, win_lo_excl, win_last, as_of_ts)
        candidates.append({
            "cell": "%s|%s|%s" % (src, cg, code),
            "significant": bool(qv <= q_threshold),
            "sic3": cg,
            "sic_label": _group_label(src, cg),
            "code": code,
            "kind": k_name,
            "source": src,
            "code_system": cs,
            "window": [win_first.isoformat(), win_last.isoformat()],
            "window_days": w,
            "companies": int(obs),
            "expected": round(float(mu), 3),
            "rate": round(float(obs) / float(max(n_now, 1)), 6),
            "active_filers": int(n_now),
            "p": pv,
            "q": qv,
            "mechanical": mech,
            "doc_ids": doc_ids,
        })

    candidates.sort(key=lambda e: (e["mechanical"] is not None, e["p"], e["source"], e["sic3"], e["code"]))
    episodes = [e for e in candidates if e["significant"]]

    rare = _rank_rare(day, as_of_ts, ws, assets_hist=assets_hist, skip_systems=uncovered)
    n_nonmech = sum(1 for e in episodes if e["mechanical"] is None)
    n_mech = len(episodes) - n_nonmech
    if n_nonmech == 0:
        if n_mech == 0:
            note = "nothing unusual"
        else:
            note = "nothing unusual (%d mechanical episode(s) labelled)" % n_mech
    else:
        note = "%d significant non-mechanical episode(s) (%d mechanical)" % (n_nonmech, n_mech)

    out = {
        "day": day.isoformat(),
        "as_of": as_of_ts.isoformat(),
        "tested": total_tests,
        "significant": n_nonmech,            # a mechanical burst (a form's deadline, a mass filing) is not a finding
        "episodes": episodes,
        "candidates": candidates,
        "rare": rare,
        "note": note,
        "not_covered": uncovered,
    }
    if return_pvals:
        out["_pvals"] = list(pvals)
        out["_fits"] = [(r[0], r[1], o, m, f) for r, o, m, f in zip(records, obs_list, mu_list, phi_list)]
    return out


def find(day, as_of=None, q_threshold=DEFAULT_Q, include_non_sec=True):
    """Find industry/code bursts and rare single events for one New York date.

    Nothing published after `as_of` (default: end of `day` in America/New_York)
    influences counts, active-filer denominators, baselines, mechanical checks,
    or rare-event rankings.
    """
    if isinstance(day, _dt.datetime):
        d = skeleton.ny_date(day)
    elif isinstance(day, str):
        d = _dt.date.fromisoformat(day[:10])
    else:
        d = day
    as_of_ts = skeleton._as_of_utc(as_of) if as_of is not None else skeleton.end_of_ny_day(d)
    as_of_ny = skeleton.ny_date(as_of_ts)
    if as_of_ny < d:
        d = as_of_ny

    ws = _CubeWorkspace([d], as_of_ts, include_non_sec=include_non_sec)
    return _eval_day(d, as_of_ts, ws, q_threshold=q_threshold)


def find_range(lo, hi, q_threshold=DEFAULT_Q, include_non_sec=True, collect_pvals=False):
    """Evaluate every NYSE trading day in [lo, hi] inclusive for calibration.

    Loads the cube and point-in-time XBRL assets once across the range while
    evaluating each day strictly as of end-of-NY-day `d`, matching `find(d)`.
    """
    lo_d = _dt.date.fromisoformat(lo[:10]) if isinstance(lo, str) else lo
    hi_d = _dt.date.fromisoformat(hi[:10]) if isinstance(hi, str) else hi
    tdays = trading_days_between(lo_d, hi_d)
    if not tdays:
        return []

    max_as_of = skeleton.end_of_ny_day(hi_d)
    ws = _CubeWorkspace(tdays, max_as_of, include_non_sec=include_non_sec)

    assets_hist = None
    if os.path.exists(skeleton.xbrl_assets_path()) or cohorts.available():
        tbl = skeleton.read_codes(start_day=lo_d, end_day=hi_d, as_of=max_as_of, sources=["sec_8k"])
        if tbl.num_rows > 0:
            ciks = {c for c in tbl.column("cik").to_pylist() if c}
            assets_hist = _xbrl_assets_history_for_ciks(ciks, hi_d + _dt.timedelta(days=1))
        else:
            assets_hist = {}

    results = []
    for d in tdays:
        as_of_d = skeleton.end_of_ny_day(d)
        results.append(_eval_day(d, as_of_d, ws, q_threshold=q_threshold,
                                 assets_hist=assets_hist, return_pvals=collect_pvals))
    return results


def merge_episodes(daily_results, max_gap_days=10):
    """Collapse consecutive daily alarms for the same (source, sic3, code) into
    multi-day episodes (peak day, min p, min q, union of doc_ids).
    """
    by_key = collections.defaultdict(list)
    for res in daily_results:
        d = _dt.date.fromisoformat(res["day"])
        for ep in res["episodes"]:
            key = (ep["source"], ep["sic3"], ep["code"])
            by_key[key].append((d, ep))

    merged = []
    for key in sorted(by_key):
        items = sorted(by_key[key], key=lambda x: x[0])
        cur = None
        for d, ep in items:
            if cur is None or (d - cur["_last_d"]).days > max_gap_days:
                if cur is not None:
                    merged.append(_finish_merged(cur))
                cur = {
                    "source": ep["source"],
                    "code_system": ep["code_system"],
                    "sic3": ep["sic3"],
                    "sic_label": ep["sic_label"],
                    "code": ep["code"],
                    "kind": ep["kind"],
                    "first_day": d.isoformat(),
                    "last_day": d.isoformat(),
                    "peak_day": d.isoformat(),
                    "peak_window": list(ep["window"]),
                    "companies": ep["companies"],
                    "expected": ep["expected"],
                    "rate": ep["rate"],
                    "p": ep["p"],
                    "q": ep["q"],
                    "mechanical": ep["mechanical"],
                    "days_fired": 1,
                    "_doc_ids": set(ep["doc_ids"]),
                    "_last_d": d,
                }
            else:
                cur["last_day"] = d.isoformat()
                cur["_last_d"] = d
                cur["days_fired"] += 1
                cur["_doc_ids"].update(ep["doc_ids"])
                if ep["p"] < cur["p"]:
                    cur["peak_day"] = d.isoformat()
                    cur["peak_window"] = list(ep["window"])
                    cur["companies"] = ep["companies"]
                    cur["expected"] = ep["expected"]
                    cur["rate"] = ep["rate"]
                    cur["p"] = ep["p"]
                    cur["q"] = ep["q"]
                if ep["mechanical"] is None:
                    cur["mechanical"] = None
        if cur is not None:
            merged.append(_finish_merged(cur))

    merged.sort(key=lambda e: (e["mechanical"] is not None, e["p"], e["first_day"], e["sic3"], e["code"]))
    return merged


def _finish_merged(cur):
    out = dict(cur)
    out["doc_ids"] = sorted(out.pop("_doc_ids"))
    out.pop("_last_d", None)
    return out
