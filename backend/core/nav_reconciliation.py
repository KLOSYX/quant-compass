"""Corporate-action parsing and cumulative-NAV total-return reconciliation."""

from datetime import datetime, timezone
import time
from typing import Any

import pandas as pd

from core.domain import CorporateAction, ReturnQuality

EMPTY_ACTION_RETRY_DELAYS = (0.6, 1.2)


def _fetch_and_parse_actions(
    *,
    code: str,
    em_fetcher,
    fetch_with_retry,
    parse_optional_date,
    parse_distribution_with_precision,
    observed_at: datetime,
):
    actions: list[CorporateAction] = []
    distribution_precisions: list[tuple[CorporateAction, float, str]] = []
    raw_action_responses: dict[str, list[dict[str, Any]]] = {}
    total_return_coverage_complete = True
    distribution_dates_complete = True
    quality_warnings: list[str] = []

    for indicator, kind in (
        ("分红送配详情", "cash_distribution"),
        ("拆分详情", "split"),
    ):
        try:
            frame = fetch_with_retry(
                lambda indicator=indicator: em_fetcher(
                    symbol=code, indicator=indicator
                ),
                code,
                max_retries=2,
            )
            raw_action_responses[indicator] = frame.to_dict(orient="records")
        except Exception as exc:
            total_return_coverage_complete = False
            quality_warnings.append(f"{indicator} fetch: {type(exc).__name__}: {exc}")
            continue

        for row_idx, (_, row) in enumerate(frame.iterrows()):
            try:
                if kind == "cash_distribution":
                    ex_date, ex_invalid = parse_optional_date(row, "除息日")
                    record_date, rec_invalid = parse_optional_date(row, "权益登记日")
                    payment_date, pay_invalid = parse_optional_date(
                        row, "分红发放日", "红利发放日"
                    )
                    if ex_date is None:
                        total_return_coverage_complete = False
                        reason = "invalid ex_date" if ex_invalid else "missing ex_date"
                        quality_warnings.append(f"{indicator} row {row_idx}: {reason}")
                        continue
                    if record_date is None:
                        distribution_dates_complete = False
                        reason = (
                            "invalid record_date"
                            if rec_invalid
                            else "missing record_date"
                        )
                        quality_warnings.append(f"{indicator} row {row_idx}: {reason}")
                    if payment_date is None:
                        distribution_dates_complete = False
                        reason = (
                            "invalid payment_date"
                            if pay_invalid
                            else "missing payment_date"
                        )
                        quality_warnings.append(f"{indicator} row {row_idx}: {reason}")
                    amount, dist_precision, dist_basis = (
                        parse_distribution_with_precision(row)
                    )
                    action = CorporateAction(
                        asset_code=code,
                        kind="cash_distribution",
                        record_date=record_date,
                        ex_date=ex_date,
                        payment_date=payment_date,
                        cash_per_share=float(amount),
                        source="akshare:eastmoney",
                        observed_at=observed_at,
                    )
                    actions.append(action)
                    distribution_precisions.append((action, dist_precision, dist_basis))
                else:
                    split_date, split_invalid = parse_optional_date(
                        row, "拆分折算日", "除息日"
                    )
                    if split_date is None:
                        total_return_coverage_complete = False
                        reason = (
                            "invalid split_date"
                            if split_invalid
                            else "missing split_date"
                        )
                        quality_warnings.append(f"{indicator} row {row_idx}: {reason}")
                        continue
                    ratio = pd.to_numeric(
                        row.get("拆分比例", row.get("折算比例")), errors="coerce"
                    )
                    if pd.isna(ratio) or float(ratio) <= 0:
                        total_return_coverage_complete = False
                        quality_warnings.append(
                            f"{indicator} row {row_idx}: invalid split_ratio"
                        )
                        continue
                    actions.append(
                        CorporateAction(
                            asset_code=code,
                            kind="split",
                            ex_date=split_date,
                            split_ratio=float(ratio),
                            source="akshare:eastmoney",
                            observed_at=observed_at,
                        )
                    )
            except Exception as exc:
                total_return_coverage_complete = False
                quality_warnings.append(
                    f"{indicator} row {row_idx}: {type(exc).__name__}: {exc}"
                )

    return (
        actions,
        distribution_precisions,
        raw_action_responses,
        total_return_coverage_complete,
        distribution_dates_complete,
        quality_warnings,
    )


def _compare_with_cumulative(
    *,
    nav: pd.Series,
    unit_nav_precisions: pd.Series,
    cumulative: pd.Series,
    cumulative_precisions: pd.Series,
    actions: list[CorporateAction],
    distribution_precisions: list[tuple[CorporateAction, float, str]],
):
    reconstructed = nav.copy()
    for action in actions:
        if action.kind == "cash_distribution" and action.ex_date is not None:
            reconstructed.loc[reconstructed.index >= action.ex_date] += (
                action.cash_per_share
            )
    aligned = pd.concat(
        [reconstructed.rename("rebuilt"), cumulative.rename("vendor")],
        axis=1,
        join="inner",
    ).dropna()
    if len(aligned) < 2 or not (aligned["vendor"] > 0).all():
        return None, None, False, []

    first_aligned_date = aligned.index[0]
    aligned["rebuilt"] += aligned["vendor"].iloc[0] - aligned["rebuilt"].iloc[0]
    abs_error = (aligned["rebuilt"] - aligned["vendor"]).abs()
    unit_p = unit_nav_precisions.reindex(aligned.index)
    cum_p = cumulative_precisions.reindex(aligned.index)
    abs_bound = (
        0.5 * float(unit_p.iloc[0])
        + 0.5 * unit_p
        + 0.5 * float(cum_p.iloc[0])
        + 0.5 * cum_p
        + 1e-12
    )
    seen_dist_bases: set[str] = set()
    for action, dist_precision, dist_basis in distribution_precisions:
        if (
            action.ex_date is not None
            and not pd.isna(action.ex_date)
            and action.ex_date > first_aligned_date
        ):
            abs_bound.loc[abs_bound.index >= action.ex_date] += 0.5 * dist_precision
            seen_dist_bases.add(dist_basis)

    utilization = abs_error / abs_bound
    worst_date = utilization.idxmax()
    return (
        float(abs_error.loc[worst_date]),
        float(abs_bound.loc[worst_date]),
        bool((abs_error <= abs_bound).all()),
        sorted(seen_dist_bases),
    )


def reconcile_open_fund_actions(
    *,
    code: str,
    nav: pd.Series,
    unit_nav_precisions: pd.Series,
    unit_nav_precision_basis: str,
    em_fetcher,
    fetch_with_retry,
    infer_series_precisions,
    parse_optional_date,
    parse_distribution_with_precision,
    retry_delays: tuple[float, ...] = EMPTY_ACTION_RETRY_DELAYS,
) -> pd.Series:
    """Attach audited corporate actions and ReturnQuality, retrying silent empty dividend drops."""
    observed_at = datetime.now(timezone.utc)
    (
        actions,
        distribution_precisions,
        raw_action_responses,
        total_return_coverage_complete,
        distribution_dates_complete,
        quality_warnings,
    ) = _fetch_and_parse_actions(
        code=code,
        em_fetcher=em_fetcher,
        fetch_with_retry=fetch_with_retry,
        parse_optional_date=parse_optional_date,
        parse_distribution_with_precision=parse_distribution_with_precision,
        observed_at=observed_at,
    )

    reconciliation_error = None
    reconciliation_tolerance = None
    reconciliation_error_unit = "per_share_nav_absolute"
    precision_basis_items: list[str] = [unit_nav_precision_basis]
    all_dates_within_bound = False
    cumulative = None
    cumulative_precisions = None

    try:
        cumulative_frame = fetch_with_retry(
            lambda: em_fetcher(symbol=code, indicator="累计净值走势"),
            code,
            max_retries=2,
        )
        raw_action_responses["累计净值走势"] = cumulative_frame.to_dict(
            orient="records"
        )
        if {"净值日期", "累计净值"}.issubset(cumulative_frame.columns):
            cumulative_precisions, cumulative_precision_basis = infer_series_precisions(
                cumulative_frame["累计净值"],
                cumulative_frame["净值日期"],
                "cumulative_nav",
            )
            precision_basis_items.append(cumulative_precision_basis)
            cum_dates = pd.to_datetime(cumulative_frame["净值日期"], errors="coerce")
            cum_vals = pd.to_numeric(cumulative_frame["累计净值"], errors="coerce")
            valid_cum = cum_dates.notna() & cum_vals.notna()
            cum_df = pd.DataFrame(
                {
                    "date": cum_dates.loc[valid_cum].values,
                    "val": cum_vals.loc[valid_cum].to_numpy(dtype=float),
                }
            )
            cum_conflicts = [
                dt
                for dt, grp in cum_df.groupby("date", sort=True)["val"]
                if len(grp) >= 2 and float(grp.max() - grp.min()) > 1e-12
            ]
            if cum_conflicts:
                conflict_dates = ", ".join(
                    pd.Timestamp(dt).strftime("%Y-%m-%d") for dt in cum_conflicts[:5]
                )
                quality_warnings.append(f"累计净值存在同日冲突记录: {conflict_dates}")
                raise ValueError("累计净值存在同日冲突记录")
            cum_deduped = cum_df.sort_values("date", kind="mergesort").drop_duplicates(
                subset=["date"], keep="first"
            )
            cumulative = pd.Series(
                cum_deduped["val"].to_numpy(dtype=float),
                index=pd.DatetimeIndex(cum_deduped["date"]),
                dtype=float,
            )
            if any(action.kind == "split" for action in actions):
                total_return_coverage_complete = False
            (
                reconciliation_error,
                reconciliation_tolerance,
                all_dates_within_bound,
                dist_bases,
            ) = _compare_with_cumulative(
                nav=nav,
                unit_nav_precisions=unit_nav_precisions,
                cumulative=cumulative,
                cumulative_precisions=cumulative_precisions,
                actions=actions,
                distribution_precisions=distribution_precisions,
            )

            # Eastmoney's dividend endpoint intermittently returns an empty DataFrame
            # without raising an error under rate limiting. When cumulative NAV clearly
            # diverges from unit NAV yet zero corporate actions arrived, retry fetching
            # corporate actions and re-run the exact same strict reconciliation check.
            for delay in retry_delays:
                if (
                    all_dates_within_bound
                    or actions
                    or reconciliation_error is None
                    or reconciliation_tolerance is None
                ):
                    break
                if delay > 0:
                    time.sleep(delay)
                (
                    retry_actions,
                    retry_dist_precisions,
                    retry_raw,
                    retry_cov_ok,
                    retry_dates_ok,
                    retry_warnings,
                ) = _fetch_and_parse_actions(
                    code=code,
                    em_fetcher=em_fetcher,
                    fetch_with_retry=fetch_with_retry,
                    parse_optional_date=parse_optional_date,
                    parse_distribution_with_precision=parse_distribution_with_precision,
                    observed_at=datetime.now(timezone.utc),
                )
                if retry_actions:
                    actions = retry_actions
                    distribution_precisions = retry_dist_precisions
                    raw_action_responses.update(retry_raw)
                    total_return_coverage_complete = retry_cov_ok and not any(
                        a.kind == "split" for a in actions
                    )
                    distribution_dates_complete = retry_dates_ok
                    quality_warnings = retry_warnings
                    (
                        reconciliation_error,
                        reconciliation_tolerance,
                        all_dates_within_bound,
                        dist_bases,
                    ) = _compare_with_cumulative(
                        nav=nav,
                        unit_nav_precisions=unit_nav_precisions,
                        cumulative=cumulative,
                        cumulative_precisions=cumulative_precisions,
                        actions=actions,
                        distribution_precisions=distribution_precisions,
                    )
                    break

            precision_basis_items.extend(dist_bases)
        else:
            total_return_coverage_complete = False
    except Exception:
        total_return_coverage_complete = False

    total_return_reconciled = bool(
        total_return_coverage_complete
        and all_dates_within_bound
        and reconciliation_error is not None
        and reconciliation_tolerance is not None
        and reconciliation_error <= reconciliation_tolerance
    )
    coverage_complete = total_return_coverage_complete and distribution_dates_complete
    reconciled = bool(coverage_complete and total_return_reconciled)
    nav.attrs["total_return_coverage_complete"] = total_return_coverage_complete
    nav.attrs["total_return_reconciled"] = total_return_reconciled
    nav.attrs["corporate_actions"] = tuple(actions)
    nav.attrs["corporate_action_source_responses"] = raw_action_responses
    nav.attrs["return_quality"] = ReturnQuality(
        status="reconciled" if reconciled else "partial",
        corporate_action_coverage_complete=coverage_complete,
        reconciliation_error=reconciliation_error,
        reconciliation_tolerance=reconciliation_tolerance,
        availability_quality="observed",
        warnings=tuple(quality_warnings),
        reconciliation_error_unit=reconciliation_error_unit,
        reconciliation_precision_basis=tuple(precision_basis_items),
    )
    return nav
