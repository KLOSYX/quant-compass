from agent.asset_inspection import INSPECT_TOOL
from agent.portfolio_diagnostics_tool import DIAGNOSTICS_TOOL
from agent.python_analysis import PYTHON_ANALYSIS_TOOL
from agent.read_tools import HISTORY_TOOL, RECONCILIATION_TOOL, SNAPSHOT_TOOL
from agent.simulation import SIMULATION_TOOL

WORKBENCH_TOOLS = (
    SNAPSHOT_TOOL,
    RECONCILIATION_TOOL,
    SIMULATION_TOOL,
    INSPECT_TOOL,
    HISTORY_TOOL,
    DIAGNOSTICS_TOOL,
    PYTHON_ANALYSIS_TOOL,
)
