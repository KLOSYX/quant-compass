"""Small versioned SQLite audit store for local household use."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.domain import _canonicalize, canonical_hash
from core.portfolio_diagnostics import extract_recorded_drift


SCHEMA_VERSION = 2
_AMBIGUOUS_REPLAY = '{"status": "ambiguous"}'


class AuditUnavailable(RuntimeError):
    """The existing ledger could not be read."""


@dataclass(frozen=True)
class ReplayMetadata:
    market_asset_order: tuple[str, ...]
    holding_order: tuple[str, ...]
    unique_fund_codes: tuple[str, ...]
    project_risk_free: bool
    version: int = 1


@dataclass(frozen=True)
class AuditDecision:
    decision_hash: str
    strategy_policy_id: str
    input_json: str
    result_json: str
    created_at: str
    replay_json: str | None
    snapshot_json: str | None


def migrate(connection: sqlite3.Connection) -> None:
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS schema_meta (version INTEGER NOT NULL)"
        )
        row = connection.execute("SELECT version FROM schema_meta LIMIT 1").fetchone()
        current = int(row[0]) if row else 0
        if current < 1:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS market_snapshots (
                    data_hash TEXT PRIMARY KEY, payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )"""
            )
            connection.execute(
                """CREATE TABLE IF NOT EXISTS decisions (
                    decision_hash TEXT PRIMARY KEY, strategy_policy_id TEXT NOT NULL,
                    input_json TEXT NOT NULL, result_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )"""
            )
            connection.execute(
                """CREATE TABLE IF NOT EXISTS actual_fills (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, decision_hash TEXT NOT NULL,
                    payload_json TEXT NOT NULL, created_at TEXT NOT NULL,
                    FOREIGN KEY(decision_hash) REFERENCES decisions(decision_hash)
                )"""
            )
        if current < 2:
            connection.execute("ALTER TABLE decisions ADD COLUMN replay_json TEXT")
            if row:
                connection.execute(
                    "UPDATE schema_meta SET version = ?", (SCHEMA_VERSION,)
                )
            else:
                connection.execute(
                    "INSERT INTO schema_meta(version) VALUES (?)", (SCHEMA_VERSION,)
                )


class AuditStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.execute("PRAGMA foreign_keys = ON")
        migrate(self.connection)

    @staticmethod
    def _json(value: Any) -> str:
        return json.dumps(_canonicalize(value), ensure_ascii=False, sort_keys=True)

    def save_snapshot(self, snapshot: Any, created_at: Any) -> str:
        snapshot_hash = getattr(snapshot, "data_hash", canonical_hash(snapshot))
        self.connection.execute(
            "INSERT OR IGNORE INTO market_snapshots VALUES (?, ?, ?)",
            (snapshot_hash, self._json(snapshot), str(created_at)),
        )
        self.connection.commit()
        return snapshot_hash

    def save_decision(
        self,
        decision_input: Any,
        decision_result: Any,
        created_at: Any,
        *,
        unique_fund_codes: list[str] | tuple[str, ...] | None = None,
        project_risk_free: bool = False,
    ) -> str:
        decision_hash = canonical_hash(
            {"input": decision_input, "result": decision_result}
        )
        metadata = (
            self._json(
                ReplayMetadata(
                    tuple(decision_input.market_snapshot.price_series),
                    tuple(decision_input.portfolio_state.holdings),
                    tuple(unique_fund_codes),
                    project_risk_free,
                )
            )
            if unique_fund_codes is not None
            else None
        )
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO decisions
                    (decision_hash, strategy_policy_id, input_json, result_json,
                     created_at, replay_json)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(decision_hash) DO UPDATE SET
                    created_at = excluded.created_at,
                    replay_json = CASE
                        WHEN decisions.replay_json IS excluded.replay_json
                            THEN decisions.replay_json
                        ELSE ?
                    END
                """,
                (
                    decision_hash,
                    decision_result.strategy_policy_id,
                    self._json(decision_input),
                    self._json(decision_result),
                    str(created_at),
                    metadata,
                    _AMBIGUOUS_REPLAY,
                ),
            )
        return decision_hash

    def save_actual_fill(self, decision_hash: str, fill: Any, created_at: Any) -> None:
        self.connection.execute(
            "INSERT INTO actual_fills(decision_hash, payload_json, created_at) VALUES (?, ?, ?)",
            (decision_hash, self._json(fill), str(created_at)),
        )
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()


def audit_path() -> Path:
    configured = os.environ.get("QUANT_COMPASS_AUDIT_DB")
    return (
        Path(configured)
        if configured
        else Path(__file__).resolve().parents[1] / "data" / "audit.sqlite3"
    )


def default_audit_store() -> AuditStore:
    return AuditStore(audit_path())


@contextmanager
def _reader(path=None):
    try:
        ledger = (path if path is not None else audit_path()).resolve()
        try:
            ledger.stat()
        except FileNotFoundError:
            yield None
            return
        with closing(sqlite3.connect(f"{ledger.as_uri()}?mode=ro", uri=True)) as conn:
            conn.execute("BEGIN")
            yield conn
    except (OSError, sqlite3.Error) as exc:
        raise AuditUnavailable("Could not read the audit ledger") from exc


def read_audit_decision(
    decision_hash: str, *, path: Path | None = None
) -> AuditDecision | None:
    with _reader(path) as conn:
        if conn is not None:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(decisions)")}
            metadata = "d.replay_json" if "replay_json" in columns else "NULL"
            row = conn.execute(
                f"""
                SELECT d.decision_hash, d.strategy_policy_id, d.input_json,
                       d.result_json, d.created_at, {metadata}, m.payload_json
                FROM decisions AS d
                LEFT JOIN market_snapshots AS m
                    ON m.data_hash = CASE WHEN json_valid(d.result_json)
                        THEN json_extract(d.result_json, '$.market_snapshot_hash') END
                WHERE d.decision_hash = ?
                """,
                (decision_hash,),
            ).fetchone()
            return AuditDecision(*row) if row is not None else None
    return None


def read_decision_history(limit=5, decision_hashes=()):
    """Read only the recorded account fields and the last three fills per plan."""
    with _reader() as conn:
        if conn is None:
            return []
        conn.execute(
            "SELECT id, decision_hash, payload_json, created_at FROM actual_fills LIMIT 0"
        )
        conn.row_factory = sqlite3.Row
        where = ""
        if decision_hashes:
            where = (
                "WHERE decision_hash IN ("
                + ",".join("?" for _ in decision_hashes)
                + ")"
            )
        rows = conn.execute(
            f"""SELECT decision_hash, created_at, strategy_policy_id,
               input_json, result_json,
               json_extract(input_json,'$.as_of') AS as_of,
               json_extract(input_json,'$.strategy_spec.target_weights') AS target_weights,
               json_extract(input_json,'$.execution_context.monthly_budget') AS monthly_budget,
               json_extract(input_json,'$.portfolio_state.cash') AS opening_cash,
               json_extract(result_json,'$.execution_plan.total_gross_buy') AS risky_buy,
               json_extract(result_json,'$.execution_plan.risk_free_gross_buy') AS safe_buy,
               json_extract(result_json,'$.execution_plan.total_gross_sell') AS gross_sell,
               json_extract(result_json,'$.execution_plan.transaction_fees') AS transaction_fees,
               json_extract(result_json,'$.execution_plan.cash_after') AS cash_after,
               json_extract(result_json,'$.execution_plan.pending_sale_proceeds') AS pending_after
               FROM decisions {where} ORDER BY created_at DESC, decision_hash DESC LIMIT ?""",
            (*decision_hashes, limit),
        )
        output = []
        for row in rows:
            record = dict(row)
            drift = extract_recorded_drift(
                record.pop("input_json"), record.pop("result_json")
            )
            record.update(drift)
            record["gross_buy"] = record.pop("risky_buy") + record.pop("safe_buy")
            record["target_weights"] = json.loads(record["target_weights"])
            fills = conn.execute(
                """SELECT payload_json, COUNT(*) OVER () AS total,
                          COALESCE(json_extract(payload_json,'$.filled_at'), created_at) AS fill_time
                   FROM actual_fills WHERE decision_hash=?
                   ORDER BY julianday(fill_time) DESC, id DESC LIMIT 3""",
                (record["decision_hash"],),
            ).fetchall()
            items = []
            for fill in fills:
                parsed = json.loads(fill["payload_json"])
                items.append(
                    {
                        "filled_at": fill["fill_time"],
                        "fills": parsed.get("fills"),
                        "fees": parsed.get("fees"),
                    }
                )
            count = fills[0]["total"] if fills else 0
            record["actual_fills"] = {
                "count": count,
                "latest_filled_at": items[0]["filled_at"] if items else None,
                "items": items,
                "truncated": count > len(items),
            }
            output.append(record)
        return output


def read_previous_decision_hash(
    current_decision_hash: str, *, path: Path | None = None
) -> str | None:
    """Return the most recent recorded decision strictly preceding the given hash."""
    with _reader(path) as conn:
        if conn is None:
            return None
        current = conn.execute(
            "SELECT created_at FROM decisions WHERE decision_hash = ?",
            (current_decision_hash,),
        ).fetchone()
        if current is not None:
            row = conn.execute(
                """SELECT decision_hash FROM decisions
                   WHERE decision_hash != ?
                     AND (created_at < ? OR (created_at = ? AND decision_hash < ?))
                   ORDER BY created_at DESC, decision_hash DESC LIMIT 1""",
                (
                    current_decision_hash,
                    current[0],
                    current[0],
                    current_decision_hash,
                ),
            ).fetchone()
            if row is not None:
                return str(row[0])
        fallback = conn.execute(
            """SELECT decision_hash FROM decisions
               WHERE decision_hash != ?
               ORDER BY created_at DESC, decision_hash DESC LIMIT 1""",
            (current_decision_hash,),
        ).fetchone()
        return str(fallback[0]) if fallback is not None else None
