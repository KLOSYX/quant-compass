"""Build a compact, sanitized workbench orientation header for cloud model turns."""

from collections import Counter

from agent.workbench_context import WorkbenchContext


def format_context_header(context: WorkbenchContext) -> str:
    """Summarize non-sensitive workbench state without leaking raw holdings or amounts."""
    lines = [
        (
            f"Workbench language: {context.language}; stage: {context.stage}; "
            f"plan: {context.plan.status}."
        )
    ]
    categories = Counter(asset.category or "other" for asset in context.assets)
    cat_summary = ", ".join(
        f"{cat}:{count}" for cat, count in sorted(categories.items())
    )
    pool_desc = f"{len(context.assets)} assets" + (
        f" ({cat_summary})" if cat_summary else ""
    )
    confirmed = "yes" if context.confirmed_target_weights is not None else "no"
    candidates = context.analysis.candidate_count if context.analysis else 0
    backtest_state = context.backtest.status if context.backtest else "none"
    lines.append(
        f"Pool: {pool_desc}; confirmed_target: {confirmed}; "
        f"frontier_candidates: {candidates}; backtest: {backtest_state}."
    )
    if context.status_signals:
        signals = ", ".join(context.status_signals)
        lines.append(
            f"Active workbench signals: {signals}. Use local tools for exact numbers."
        )
    return "\n".join(lines)
