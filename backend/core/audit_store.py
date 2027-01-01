"""Versioned SQLite audit store and read-only decision history queries."""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sqlite3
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


def migrate(conn: sqlite3.Connection) -> None:
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_meta (version INTEGER NOT NULL)"
        )
        row = conn.execute("SELECT version FROM schema_meta LIMIT 1").fetchone()
        cur = int(row[0]) if row else 0
        if cur < 1:
            for ddl in (
                "CREATE TABLE IF NOT EXISTS market_snapshots (data_hash TEXT PRIMARY KEY, payload_json TEXT NOT NULL, created_at TEXT NOT NULL)",
                "CREATE TABLE IF NOT EXISTS decisions (decision_hash TEXT PRIMARY KEY, strategy_policy_id TEXT NOT NULL, input_json TEXT NOT NULL, result_json TEXT NOT NULL, created_at TEXT NOT NULL)",
                "CREATE TABLE IF NOT EXISTS actual_fills (id INTEGER PRIMARY KEY AUTOINCREMENT, decision_hash TEXT NOT NULL, payload_json TEXT NOT NULL, created_at TEXT NOT NULL, FOREIGN KEY(decision_hash) REFERENCES decisions(decision_hash))",
            ):
                conn.execute(ddl)
        if cur < 2:
            conn.execute("ALTER TABLE decisions ADD COLUMN replay_json TEXT")
            sql = (
                "UPDATE schema_meta SET version = ?"
                if row
                else "INSERT INTO schema_meta(version) VALUES (?)"
            )
            conn.execute(sql, (SCHEMA_VERSION,))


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
        h = getattr(snapshot, "data_hash", canonical_hash(snapshot))
        self.connection.execute(
            "INSERT OR IGNORE INTO market_snapshots VALUES (?, ?, ?)",
            (h, self._json(snapshot), str(created_at)),
        )
        self.connection.commit()
        return h

    def save_decision(
        self,
        decision_input: Any,
        decision_result: Any,
        created_at: Any,
        *,
        unique_fund_codes=None,
        project_risk_free: bool = False,
    ) -> str:
        h = canonical_hash({"input": decision_input, "result": decision_result})
        meta = (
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
                "INSERT INTO decisions (decision_hash, strategy_policy_id, input_json, result_json, created_at, replay_json) "
                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(decision_hash) DO UPDATE SET created_at = excluded.created_at, "
                "replay_json = CASE WHEN decisions.replay_json IS excluded.replay_json THEN decisions.replay_json ELSE ? END",
                (
                    h,
                    decision_result.strategy_policy_id,
                    self._json(decision_input),
                    self._json(decision_result),
                    str(created_at),
                    meta,
                    _AMBIGUOUS_REPLAY,
                ),
            )
        return h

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

    def __exit__(self, *_exc) -> None:
        self.close()


def audit_path() -> Path:
    cfg = os.environ.get("QUANT_COMPASS_AUDIT_DB")
    return (
        Path(cfg)
        if cfg
        else Path(__file__).resolve().parents[1] / "data" / "audit.sqlite3"
    )


def default_audit_store() -> AuditStore:
    return AuditStore(audit_path())


@contextmanager
def _reader(path=None):
    try:
        ledger = (path if path is not None else audit_path()).resolve()
        if not ledger.exists():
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
        if conn is None:
            return None
        cols = {r[1] for r in conn.execute("PRAGMA table_info(decisions)")}
        meta_col = "d.replay_json" if "replay_json" in cols else "NULL"
        row = conn.execute(
            f"SELECT d.decision_hash, d.strategy_policy_id, d.input_json, d.result_json, d.created_at, {meta_col}, m.payload_json "
            "FROM decisions AS d LEFT JOIN market_snapshots AS m ON m.data_hash = CASE WHEN json_valid(d.result_json) THEN json_extract(d.result_json, '$.market_snapshot_hash') END "
            "WHERE d.decision_hash = ?",
            (decision_hash,),
        ).fetchone()
        return AuditDecision(*row) if row is not None else None


def read_decision_history(limit=5, decision_hashes=()):
    with _reader() as conn:
        if conn is None:
            return []
        conn.execute(
            "SELECT id, decision_hash, payload_json, created_at FROM actual_fills LIMIT 0"
        )
        conn.row_factory = sqlite3.Row
        where = (
            f"WHERE decision_hash IN ({','.join('?' for _ in decision_hashes)})"
            if decision_hashes
            else ""
        )
        sql = (
            "SELECT decision_hash, created_at, strategy_policy_id, input_json, result_json,"
            " json_extract(input_json,'$.as_of') AS as_of,"
            " json_extract(input_json,'$.strategy_spec.target_weights') AS target_weights,"
            " json_extract(input_json,'$.execution_context.monthly_budget') AS monthly_budget,"
            " json_extract(input_json,'$.portfolio_state.cash') AS opening_cash,"
            " json_extract(result_json,'$.execution_plan.total_gross_buy') AS risky_buy,"
            " json_extract(result_json,'$.execution_plan.risk_free_gross_buy') AS safe_buy,"
            " json_extract(result_json,'$.execution_plan.total_gross_sell') AS gross_sell,"
            " json_extract(result_json,'$.execution_plan.transaction_fees') AS transaction_fees,"
            " json_extract(result_json,'$.execution_plan.cash_after') AS cash_after,"
            " json_extract(result_json,'$.execution_plan.pending_sale_proceeds') AS pending_after "
            f"FROM decisions {where} ORDER BY julianday(created_at) DESC, created_at DESC, decision_hash DESC LIMIT ?"
        )
        out = []
        for row in conn.execute(sql, (*decision_hashes, limit)):
            rec = dict(row)
            rec.update(
                extract_recorded_drift(rec.pop("input_json"), rec.pop("result_json"))
            )
            rec["gross_buy"] = rec.pop("risky_buy") + rec.pop("safe_buy")
            rec["target_weights"] = json.loads(rec["target_weights"])
            fills = conn.execute(
                "SELECT payload_json, COUNT(*) OVER () AS total, COALESCE(json_extract(payload_json,'$.filled_at'), created_at) AS fill_time "
                "FROM actual_fills WHERE decision_hash=? ORDER BY julianday(fill_time) DESC, id DESC LIMIT 3",
                (rec["decision_hash"],),
            ).fetchall()
            items = [
                {
                    "filled_at": f["fill_time"],
                    "fills": p.get("fills"),
                    "fees": p.get("fees"),
                }
                for f in fills
                for p in (json.loads(f["payload_json"]),)
            ]
            count = fills[0]["total"] if fills else 0
            rec["actual_fills"] = {
                "count": count,
                "latest_filled_at": items[0]["filled_at"] if items else None,
                "items": items,
                "truncated": count > len(items),
            }
            out.append(rec)
        return out


def read_previous_decision_hash(
    current_decision_hash: str, *, path: Path | None = None
) -> str | None:
    with _reader(path) as conn:
        if conn is None:
            return None
        cur = conn.execute(
            "SELECT created_at, julianday(created_at) FROM decisions WHERE decision_hash = ?",
            (current_decision_hash,),
        ).fetchone()
        if cur is None:
            return None
        row = conn.execute(
            "SELECT decision_hash FROM decisions WHERE decision_hash != ? "
            "AND (julianday(created_at) < ? OR (julianday(created_at) = ? AND created_at < ?) "
            "OR (julianday(created_at) = ? AND created_at = ? AND decision_hash < ?)) "
            "ORDER BY julianday(created_at) DESC, created_at DESC, decision_hash DESC LIMIT 1",
            (
                current_decision_hash,
                cur[1],
                cur[1],
                cur[0],
                cur[1],
                cur[0],
                current_decision_hash,
            ),
        ).fetchone()
        return str(row[0]) if row is not None else None
