"""Function argument schemas frozen by the workbench contract."""

PARAMETERS = {
    "get_workbench_snapshot": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "section": {
                "enum": [
                    "current",
                    "assets",
                    "frontier",
                    "holdings_budget",
                    "recommendation",
                    "backtest",
                ],
                "default": "current",
            }
        },
    },
    "explain_plan_reconciliation": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "scope": {
                "enum": ["all", "cash", "fees", "settlement", "deviations"],
                "default": "all",
            }
        },
    },
    "inspect_asset": {
        "type": "object",
        "additionalProperties": False,
        "required": ["code"],
        "properties": {
            "code": {"type": "string", "minLength": 1, "maxLength": 32},
            "metrics": {
                "type": "array",
                "minItems": 1,
                "maxItems": 4,
                "uniqueItems": True,
                "items": {"enum": ["return", "drawdown", "volatility", "correlation"]},
            },
            "windows_months": {
                "type": "array",
                "minItems": 1,
                "maxItems": 4,
                "uniqueItems": True,
                "items": {"enum": [1, 3, 6, 12]},
            },
            "compare_code": {"type": "string", "minLength": 1, "maxLength": 32},
            "include_public_status": {"type": "boolean", "default": False},
        },
    },
    "get_decision_history": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "mode": {"enum": ["recent", "compare"], "default": "recent"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 10, "default": 5},
            "historical_decision_hash": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
        },
    },
    "get_portfolio_diagnostics": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "include_previous_comparison": {"type": "boolean", "default": True},
            "window_months": {"enum": [3, 6, 12], "default": 12},
        },
    },
    "run_python_analysis": {
        "type": "object",
        "additionalProperties": False,
        "required": ["code"],
        "properties": {
            "code": {"type": "string", "minLength": 1, "maxLength": 8000},
            "purpose": {"type": "string", "maxLength": 160, "default": ""},
            "include_workbench_data": {"type": "boolean", "default": True},
        },
    },
}
