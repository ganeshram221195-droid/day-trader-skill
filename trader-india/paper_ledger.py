#!/usr/bin/env python3
"""Manual paper-trade ledger and daily risk gate. No broker execution."""
import argparse
import contextlib
import datetime
import json
import math
import os
import pathlib
import stat
import sys
import tempfile
import uuid
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


class PaperLedgerError(ValueError):
    pass



@contextlib.contextmanager
def _ledger_lock(path):
    """Serialize read-modify-write operations across processes."""
    target = pathlib.Path(path).resolve()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise PaperLedgerError("Cannot prepare paper ledger lock directory: %s" % exc)
    lock_path = str(target) + ".lock"
    flags = os.O_CREAT | os.O_RDWR
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    elif pathlib.Path(lock_path).is_symlink():
        raise PaperLedgerError("Refusing to use a symlink as the paper ledger lock")
    try:
        fd = os.open(lock_path, flags, 0o600)
    except OSError as exc:
        raise PaperLedgerError("Cannot open paper ledger lock safely: %s" % exc)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise PaperLedgerError("Paper ledger lock must be a regular file")
        handle = os.fdopen(fd, "r+b")
    except PaperLedgerError:
        try:
            os.close(fd)
        except OSError:
            pass
        raise
    except OSError as exc:
        try:
            os.close(fd)
        except OSError:
            pass
        raise PaperLedgerError("Cannot prepare paper ledger lock safely: %s" % exc)
    try:
        if os.name == "nt":
            import msvcrt
            if os.fstat(handle.fileno()).st_size == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        active_error = sys.exc_info()[1]
        try:
            handle.close()
        except OSError as exc:
            if active_error is None:
                raise PaperLedgerError(
                    "Cannot close paper ledger lock safely: %s" % exc
                )

def _number(value, label):
    """Accept finite JSON numbers only; reject booleans and numeric strings."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PaperLedgerError("%s must be a JSON number" % label)
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise PaperLedgerError("%s must be a finite JSON number" % label)
    if not math.isfinite(number):
        raise PaperLedgerError("%s must be finite" % label)
    return number


def _validate_ledger_structure(data):
    """Validate the common ledger envelope and stable trade identities."""
    if not isinstance(data, dict) or not isinstance(data.get("trades"), list):
        raise PaperLedgerError("Paper ledger must contain a trades array")
    version = data.get("version", 1)
    if isinstance(version, bool) or not isinstance(version, int) or version != 1:
        raise PaperLedgerError("Unsupported paper ledger schema version")
    seen_ids = set()
    for index, trade in enumerate(data["trades"]):
        if not isinstance(trade, dict):
            raise PaperLedgerError("Paper ledger contains a malformed trade record")
        trade_id = trade.get("trade_id")
        if (not isinstance(trade_id, str) or not trade_id.strip()
                or trade_id != trade_id.strip()):
            raise PaperLedgerError("Paper ledger trade %d has no valid trade ID" % index)
        if trade_id in seen_ids:
            raise PaperLedgerError("Paper ledger contains duplicate trade ID: %s" % trade_id)
        seen_ids.add(trade_id)
    return data


def validate_ledger_document(data):
    """Validate a ledger object supplied by another local read-only component."""
    return _validate_ledger_structure(data)


def load_ledger(path):
    try:
        data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"version": 1, "trades": []}
    except (OSError, ValueError) as exc:
        raise PaperLedgerError("Cannot read paper ledger: %s" % exc)
    return _validate_ledger_structure(data)


def save_ledger(path, ledger):
    """Durably publish a structurally valid ledger without exposing partial JSON."""
    _validate_ledger_structure(ledger)
    target = pathlib.Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise PaperLedgerError("Cannot prepare paper ledger directory: %s" % exc)
    if target.is_symlink():
        raise PaperLedgerError("Refusing to replace a symlink used as the paper ledger")
    fd = None
    temp_path = None
    try:
        # Keep temporary-file creation inside the persistence error boundary too.
        fd, temp_path = tempfile.mkstemp(
            prefix=target.name + ".", dir=str(target.parent)
        )
        handle = os.fdopen(fd, "w", encoding="utf-8")
        fd = None  # Ownership transfers to the file object only after fdopen succeeds.
        with handle:
            json.dump(ledger, handle, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        # The temporary file is in the same directory, so replacement is atomic.
        os.replace(temp_path, target)
        # Persist the directory entry on POSIX where directory fsync is supported.
        if os.name != "nt":
            try:
                directory_fd = os.open(str(target.parent), os.O_RDONLY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
            except OSError:
                pass
    except (OSError, TypeError, ValueError) as exc:
        raise PaperLedgerError("Cannot persist paper ledger: %s" % exc)
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if temp_path is not None and os.path.exists(temp_path):
            try:
                os.unlink(temp_path)
            except OSError:
                # Preserve the original persistence error rather than masking it.
                pass


def _validated_trade_date(day=None):
    value = datetime.datetime.now(IST).date().isoformat() if day is None else day
    try:
        parsed = datetime.date.fromisoformat(value)
    except (TypeError, ValueError):
        raise PaperLedgerError("Trade date must be a valid ISO date (YYYY-MM-DD)")
    if parsed.isoformat() != value:
        raise PaperLedgerError("Trade date must use ISO format YYYY-MM-DD")
    return value


def daily_snapshot(ledger, day=None):
    day = _validated_trade_date(day)
    _validate_ledger_structure(ledger)
    for trade in ledger["trades"]:
        if not isinstance(trade.get("trade_date"), str):
            raise PaperLedgerError("Every paper trade must have an ISO trade_date")
        _validated_trade_date(trade["trade_date"])
        if trade.get("status") not in ("OPEN", "CLOSED"):
            raise PaperLedgerError("Paper ledger contains an unsupported trade status")
    trades = [t for t in ledger["trades"] if t.get("trade_date") == day]
    closed = [t for t in trades if t.get("status") == "CLOSED"]
    open_trades = [t for t in trades if t.get("status") == "OPEN"]
    if len(closed) + len(open_trades) != len(trades):
        raise PaperLedgerError("Paper ledger contains an unsupported trade status")
    realized_values = []
    for trade in closed:
        try:
            value = _number(trade["realized_pnl_inr"], "Closed trade realized P&L")
        except (TypeError, ValueError, KeyError):
            raise PaperLedgerError("Closed trade has invalid realized P&L")
        if not math.isfinite(value):
            raise PaperLedgerError("Closed trade realized P&L must be finite")
        realized_values.append(value)
    risk_values = []
    for trade in open_trades:
        try:
            value = _number(trade["planned_risk_inr"], "Open trade planned risk")
        except (TypeError, ValueError, KeyError):
            raise PaperLedgerError("Open trade has invalid planned risk")
        if not math.isfinite(value) or value < 0:
            raise PaperLedgerError("Open trade planned risk must be non-negative and finite")
        risk_values.append(value)
    try:
        realized_total = sum(realized_values)
        open_risk_total = sum(risk_values)
        realized_pnl = round(realized_total, 2)
        open_planned_risk = round(open_risk_total, 2)
        realized_loss = max(0.0, -realized_pnl)
        daily_loss = round(realized_loss + open_planned_risk, 2)
    except (OverflowError, ValueError):
        raise PaperLedgerError("Daily paper-ledger totals exceed the supported numeric range")
    if not all(math.isfinite(value) for value in (
            realized_pnl, open_planned_risk, realized_loss, daily_loss)):
        raise PaperLedgerError("Daily paper-ledger totals must remain finite")
    return {
        "trade_date": day, "trades_opened": len(trades), "open_trades": len(open_trades),
        "realized_pnl_inr": realized_pnl, "realized_loss_inr": round(realized_loss, 2),
        "open_planned_risk_inr": open_planned_risk,
        "daily_loss_inr": daily_loss,
    }


def check_daily_limits(ledger, risk_limits, day=None):
    if not isinstance(risk_limits, dict):
        raise PaperLedgerError("Daily risk limits must be an object")
    snapshot = daily_snapshot(ledger, day)
    max_trades = risk_limits.get("max_trades_per_day")
    max_daily_loss = risk_limits.get("max_daily_loss_inr")
    reasons = []
    for trade in ledger["trades"]:
        if trade["status"] == "OPEN" and trade["trade_date"] != snapshot["trade_date"]:
            reasons.append(
                "Open trade from another date requires reconciliation before new entries"
            )
            break
    if max_trades is None or max_daily_loss is None:
        reasons.append("Daily risk limits are not fully configured")
    else:
        try:
            parsed_trades = _number(max_trades, "Maximum trades per day")
            parsed_daily_loss = _number(max_daily_loss, "Maximum daily loss")
        except (TypeError, ValueError):
            raise PaperLedgerError("Daily trade and loss limits must be numeric")
        if (not math.isfinite(parsed_trades) or parsed_trades <= 0
                or not parsed_trades.is_integer()):
            raise PaperLedgerError("Maximum trades per day must be a positive integer")
        if not math.isfinite(parsed_daily_loss) or parsed_daily_loss <= 0:
            raise PaperLedgerError("Maximum daily loss must be positive and finite")
        if snapshot["trades_opened"] >= int(parsed_trades):
            reasons.append("Maximum trades per day reached")
        if snapshot["daily_loss_inr"] >= parsed_daily_loss:
            reasons.append("Maximum daily loss reached")
    return {"allowed": not reasons, "reasons": reasons, "snapshot": snapshot}


def record_open_trade(path, plan, entry_fill, risk_limits, day=None):
    if not isinstance(risk_limits, dict):
        raise PaperLedgerError("Risk limits must be an object")
    with _ledger_lock(path):
        if not isinstance(plan, dict) or plan.get("status") != "PLAN_READY":
            raise PaperLedgerError("Only a PLAN_READY manual trade plan can be paper-logged")
        if plan.get("execution") != "MANUAL_ONLY":
            raise PaperLedgerError("Only MANUAL_ONLY plans can enter the paper ledger")
        raw_exchange = plan.get("exchange")
        raw_symbol = plan.get("symbol")
        if not isinstance(raw_exchange, str) or raw_exchange.strip().upper() not in ("NSE", "BSE"):
            raise PaperLedgerError("Plan must identify a supported NSE or BSE listing")
        if not isinstance(raw_symbol, str) or not raw_symbol.strip() or any(
                character.isspace() for character in raw_symbol.strip()):
            raise PaperLedgerError("Plan must contain a valid listing symbol")
        plan_exchange = raw_exchange.strip().upper()
        plan_symbol = raw_symbol.strip().upper()
        raw_isin = plan.get("isin")
        if raw_isin is not None:
            if (not isinstance(raw_isin, str) or len(raw_isin.strip()) != 12
                    or not raw_isin.strip().upper().startswith("IN")
                    or not raw_isin.strip().isalnum()):
                raise PaperLedgerError("Plan ISIN must be a valid 12-character Indian security identifier")
            plan_isin = raw_isin.strip().upper()
        else:
            plan_isin = None
        try:
            entry = _number(entry_fill, "Entry fill")
            raw_quantity = _number(plan["quantity"], "Plan quantity")
        except (TypeError, ValueError, KeyError):
            raise PaperLedgerError("Entry fill and plan quantity must be valid")
        if not math.isfinite(entry) or not math.isfinite(raw_quantity):
            raise PaperLedgerError("Entry fill and quantity must be finite")
        if entry <= 0 or raw_quantity <= 0 or not raw_quantity.is_integer():
            raise PaperLedgerError("Entry fill must be positive and quantity must be a positive whole number")
        qty = int(raw_quantity)
        try:
            planned_entry = _number(plan["entry"], "Planned entry")
            planned_risk = _number(plan["max_planned_loss_inr"], "Planned risk")
            max_trade_risk = _number(risk_limits["max_loss_per_trade_inr"], "Maximum trade risk")
            stop_loss = _number(plan["stop_loss"], "Stop-loss")
            target = _number(plan["target"], "Target")
            estimated_costs = _number(plan.get("estimated_round_trip_cost_inr", 0.0), "Estimated costs")
        except (TypeError, ValueError, KeyError):
            raise PaperLedgerError("Per-trade risk, stop-loss, target and plan risk must be configured")
        if not all(map(math.isfinite, (planned_entry, planned_risk, max_trade_risk,
                                        stop_loss, target, estimated_costs))):
            raise PaperLedgerError("Plan entry, risk, stop-loss, target and costs must be finite")
        if (planned_entry <= 0 or planned_risk <= 0 or max_trade_risk <= 0
                or stop_loss <= 0 or target <= 0 or estimated_costs < 0):
            raise PaperLedgerError("Plan has invalid entry, per-trade risk, stop-loss, target or costs")
        if not stop_loss < planned_entry < target:
            raise PaperLedgerError("Planned entry must be above stop-loss and below target")
        if planned_risk > max_trade_risk:
            raise PaperLedgerError("Plan exceeds per-trade risk limit")
        if entry <= stop_loss:
            raise PaperLedgerError("Actual entry fill must be above the stop-loss")
        if entry >= target:
            raise PaperLedgerError(
                "Actual entry fill is at or above the planned target; regenerate the trade plan"
            )
        try:
            actual_planned_risk = round((entry - stop_loss) * qty + estimated_costs, 2)
            actual_position_value = entry * qty
        except (OverflowError, ValueError):
            raise PaperLedgerError("Actual entry risk or position value exceeds the supported numeric range")
        if not math.isfinite(actual_planned_risk) or not math.isfinite(actual_position_value):
            raise PaperLedgerError("Actual entry risk and position value must remain finite")
        if actual_planned_risk > max_trade_risk:
            raise PaperLedgerError(
                "Actual entry fill raises estimated risk to %.2f, above the %.2f per-trade limit"
                % (actual_planned_risk, max_trade_risk)
            )
        position_cap = risk_limits.get("max_position_value_inr")
        if position_cap is not None:
            try:
                position_cap = _number(position_cap, "Maximum position value")
            except (TypeError, ValueError):
                raise PaperLedgerError("Maximum position value must be numeric")
            if not math.isfinite(position_cap) or position_cap <= 0:
                raise PaperLedgerError("Maximum position value must be positive and finite")
            if actual_position_value > position_cap:
                raise PaperLedgerError("Actual entry value exceeds maximum position value")
        ledger = load_ledger(path)
        portfolio_cap = risk_limits.get("max_portfolio_exposure_inr")
        if portfolio_cap is not None:
            try:
                portfolio_cap = _number(portfolio_cap, "Maximum portfolio exposure")
            except (TypeError, ValueError):
                raise PaperLedgerError("Maximum portfolio exposure must be numeric")
            if not math.isfinite(portfolio_cap) or portfolio_cap <= 0:
                raise PaperLedgerError("Maximum portfolio exposure must be positive and finite")
            open_exposure = 0.0
            for existing in ledger["trades"]:
                status = existing.get("status")
                if status not in ("OPEN", "CLOSED"):
                    raise PaperLedgerError("Paper ledger contains an unsupported trade status")
                if status == "CLOSED":
                    continue
                try:
                    existing_entry = _number(existing["actual_entry"], "Open trade entry")
                    existing_quantity = _number(existing["quantity"], "Open trade quantity")
                except (TypeError, ValueError, KeyError):
                    raise PaperLedgerError("Open trade has invalid exposure details")
                if (not math.isfinite(existing_entry) or not math.isfinite(existing_quantity)
                        or existing_entry <= 0 or existing_quantity <= 0 or not existing_quantity.is_integer()):
                    raise PaperLedgerError("Open trade exposure details must be valid positive values")
                try:
                    existing_value = existing_entry * int(existing_quantity)
                except (OverflowError, ValueError):
                    raise PaperLedgerError(
                        "Open trade exposure exceeds the supported numeric range"
                    )
                if not math.isfinite(existing_value):
                    raise PaperLedgerError("Open trade exposure exceeds the supported numeric range")
                open_exposure += existing_value
                if not math.isfinite(open_exposure):
                    raise PaperLedgerError("Open portfolio exposure exceeds the supported numeric range")
            proposed_exposure = actual_position_value
            total_exposure = open_exposure + proposed_exposure
            if not math.isfinite(total_exposure):
                raise PaperLedgerError("Proposed portfolio exposure exceeds the supported numeric range")
            if total_exposure > portfolio_cap:
                raise PaperLedgerError(
                    "New entry would exceed maximum portfolio exposure (%.2f + %.2f > %.2f)"
                    % (open_exposure, proposed_exposure, portfolio_cap)
                )
        gate = check_daily_limits(ledger, risk_limits, day)
        if not gate["allowed"]:
            raise PaperLedgerError("; ".join(gate["reasons"]))
        # Reserve the proposed trade's full planned loss before accepting it.
        # Checking only the existing ledger would allow the new trade to push
        # aggregate daily risk beyond the configured cap.
        max_daily_loss = _number(
            risk_limits["max_daily_loss_inr"], "Maximum daily loss"
        )
        projected_daily_loss = round(
            gate["snapshot"]["daily_loss_inr"] + actual_planned_risk, 2
        )
        if projected_daily_loss > max_daily_loss:
            raise PaperLedgerError(
                "New trade would exceed maximum daily loss (%.2f + %.2f > %.2f)"
                % (gate["snapshot"]["daily_loss_inr"], actual_planned_risk, max_daily_loss)
            )
        trade = {
            "trade_id": str(uuid.uuid4()),
            "trade_date": _validated_trade_date(day),
            "opened_at": datetime.datetime.now(IST).isoformat(),
            "exchange": plan_exchange, "symbol": plan_symbol,
            "isin": plan_isin,
            "strategy": plan.get("strategy"), "direction": "LONG", "quantity": qty,
            "planned_entry": planned_entry, "actual_entry": entry,
            "stop_loss": plan.get("stop_loss"), "target": plan.get("target"),
            "planned_round_trip_cost_estimate_inr": estimated_costs,
            "planned_risk_inr": actual_planned_risk, "status": "OPEN", "realized_pnl_inr": None,
        }
        ledger["trades"].append(trade)
        save_ledger(path, ledger)
        return trade


def close_paper_trade(path, trade_id, exit_fill, estimated_costs_inr=None):
    with _ledger_lock(path):
        ledger = load_ledger(path)
        trade = next((t for t in ledger["trades"] if t.get("trade_id") == trade_id), None)
        if not trade:
            raise PaperLedgerError("Trade ID not found")
        if trade.get("status") != "OPEN":
            raise PaperLedgerError("Trade is not open")
        try:
            exit_price = _number(exit_fill, "Exit fill")
            actual_entry = _number(trade["actual_entry"], "Stored entry fill")
            raw_quantity = _number(trade["quantity"], "Stored trade quantity")
            if estimated_costs_inr is None:
                costs = _number(trade.get("planned_round_trip_cost_estimate_inr", 0.0), "Stored cost estimate")
                cost_source = "OPENING_PLAN_ESTIMATE"
            else:
                costs = _number(estimated_costs_inr, "Exit costs")
                cost_source = "MANUALLY_SUPPLIED_EXIT_COST"
        except PaperLedgerError:
            raise
        except (TypeError, ValueError, KeyError):
            raise PaperLedgerError("Exit fill, costs and stored entry details must be numeric")
        if not all(map(math.isfinite, (exit_price, costs, actual_entry, raw_quantity))):
            raise PaperLedgerError("Exit fill, costs and stored entry details must be finite")
        if exit_price <= 0 or costs < 0 or actual_entry <= 0 or raw_quantity <= 0 or not raw_quantity.is_integer():
            raise PaperLedgerError("Exit fill and stored trade details must be valid positive values")
        quantity = int(raw_quantity)
        try:
            realized_pnl = round((exit_price - actual_entry) * quantity - costs, 2)
            rounded_costs = round(costs, 2)
        except (OverflowError, ValueError):
            raise PaperLedgerError("Realized P&L exceeds the supported numeric range")
        if not math.isfinite(realized_pnl) or not math.isfinite(rounded_costs):
            raise PaperLedgerError("Realized P&L and costs must remain finite")
        trade["actual_exit"] = exit_price
        trade["estimated_costs_inr"] = rounded_costs
        trade["cost_source"] = cost_source
        trade["realized_pnl_inr"] = realized_pnl
        trade["status"] = "CLOSED"
        trade["closed_at"] = datetime.datetime.now(IST).isoformat()
        save_ledger(path, ledger)
        return trade


def _load_risk_limits(config_path):
    try:
        config = json.loads(pathlib.Path(config_path).read_text(encoding="utf-8"))
        limits = config["risk_limits"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise PaperLedgerError("Cannot load risk_limits from config: %s" % exc)
    if not isinstance(limits, dict):
        raise PaperLedgerError("Config risk_limits must be an object")
    return limits


def main(argv=None):
    argv = list(argv) if argv is not None else sys.argv[1:]
    if argv and argv[0].startswith("-"):
        argv.insert(0, "snapshot")
    parser = argparse.ArgumentParser(description="Manual paper-trade ledger; never sends broker orders")
    sub = parser.add_subparsers(dest="command")
    snap = sub.add_parser("snapshot", help="show daily risk snapshot")
    snap.add_argument("--ledger", default="trader-india/paper_ledger.json")
    snap.add_argument("--date")
    op = sub.add_parser("open", help="record an entry fill placed manually")
    op.add_argument("--plan", required=True)
    op.add_argument("--entry-fill", required=True, type=float)
    op.add_argument("--config", default="trader-india/india_config.json")
    op.add_argument("--ledger", default="trader-india/paper_ledger.json")
    op.add_argument("--date")
    cl = sub.add_parser("close", help="record an exit fill placed manually")
    cl.add_argument("--trade-id", required=True)
    cl.add_argument("--exit-fill", required=True, type=float)
    cl.add_argument("--estimated-costs", type=float, help="Override the opening-plan round-trip cost estimate")
    cl.add_argument("--ledger", default="trader-india/paper_ledger.json")
    args = parser.parse_args(argv)
    if args.command in (None, "snapshot"):
        result = daily_snapshot(load_ledger(args.ledger if args.command else "trader-india/paper_ledger.json"), getattr(args, "date", None))
    elif args.command == "open":
        try:
            plan = json.loads(pathlib.Path(args.plan).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise PaperLedgerError("Cannot read trade plan JSON: %s" % exc)
        trade = record_open_trade(args.ledger, plan, args.entry_fill, _load_risk_limits(args.config), args.date)
        result = {"message": "Manual entry fill recorded; no order was sent.", "trade": trade}
    else:
        trade = close_paper_trade(args.ledger, args.trade_id, args.exit_fill, args.estimated_costs)
        result = {"message": "Manual exit fill recorded; no order was sent.", "trade": trade}
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except PaperLedgerError as exc:
        raise SystemExit("ERROR: %s" % exc)
