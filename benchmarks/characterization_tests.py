"""
benchmarks/characterization_tests.py
------------------------------------
Golden characterization tests that verify behavioral equivalence between
legacy (synchronous) and migrated (sync or async) Python modules.

Unlike LLM-synthesized tests, these are fixed human-written contracts
executed identically against BOTH the original repo and the migrated output.
"""

import asyncio
import importlib
import inspect
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from typing import Any, Callable, Dict, List, Tuple


def _maybe_await(val: Any) -> Any:
    """Invoke/unwrap coroutines transparently so sync & async impls share the same contract."""
    if inspect.iscoroutine(val) or inspect.isawaitable(val):
        return asyncio.run(val)
    return val


def _call(fn: Callable, *args, **kwargs) -> Any:
    return _maybe_await(fn(*args, **kwargs))


def _to_dict(obj: Any) -> Dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "to_dict"):
        return obj.to_dict()
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    if hasattr(obj, "__dict__"):
        return dict(obj.__dict__)
    raise TypeError(f"Cannot convert {type(obj)} to dict")


def _load_modules_from_dir(repo_dir: Path, module_names: List[str]) -> Tuple[Dict[str, Any], List[str]]:
    """
    Import a set of modules from `repo_dir` cleanly without polluting global state.
    Returns (modules_dict, import_errors).
    """
    loaded: Dict[str, Any] = {}
    errors: List[str] = []

    # Remove colliding names from sys.modules
    for name in module_names:
        sys.modules.pop(name, None)

    path_str = str(repo_dir.resolve())
    inserted = False
    if path_str not in sys.path:
        sys.path.insert(0, path_str)
        inserted = True

    try:
        for name in module_names:
            try:
                loaded[name] = importlib.import_module(name)
            except Exception as e:
                errors.append(f"{name}: {type(e).__name__}: {e}")
    finally:
        if inserted and path_str in sys.path:
            sys.path.remove(path_str)

    return loaded, errors


def _run_cases(cases: List[Tuple[str, Callable[[], None]]]) -> Dict[str, Any]:
    passed = 0
    failed = 0
    details = []
    tracemalloc.start()
    t0 = time.perf_counter()

    for name, fn in cases:
        try:
            fn()
            passed += 1
            details.append({"case": name, "status": "PASS", "error": None})
        except Exception as e:
            failed += 1
            details.append({"case": name, "status": "FAIL", "error": f"{type(e).__name__}: {e}"})

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    total = passed + failed
    return {
        "total": total,
        "passed": passed,
        "failed": failed,
        "pass_rate": round((passed / total) * 100.0, 2) if total else 0.0,
        "runtime_ms": round(elapsed_ms, 2),
        "peak_ram_kb": round(peak_bytes / 1024.0, 2),
        "details": details,
    }


def characterize_payment_service(repo_dir: Path) -> Dict[str, Any]:
    mods, import_errors = _load_modules_from_dir(repo_dir, ["models", "database", "service"])
    if import_errors:
        return {
            "total": 6, "passed": 0, "failed": 6, "pass_rate": 0.0,
            "runtime_ms": 0.0, "import_errors": import_errors, "details": [],
        }

    models = mods["models"]
    database = mods["database"]
    service = mods["service"]

    with tempfile.TemporaryDirectory() as td:
        db_file = str(Path(td) / "payment_char.db")
        if hasattr(database, "DB_FILE"):
            database.DB_FILE = db_file

        def setup():
            if hasattr(database, "init_tables"):
                _call(database.init_tables)
            if hasattr(database, "save_account"):
                _call(database.save_account, models.Account(account_id="A1", balance=100.0, currency="USD"))
                _call(database.save_account, models.Account(account_id="B1", balance=50.0, currency="USD"))

        def case_account_model():
            acc = models.Account(account_id="X1", balance=25.5, currency="EUR")
            d = _to_dict(acc)
            assert d["account_id"] == "X1"
            assert abs(float(d["balance"]) - 25.5) < 1e-6
            assert d["currency"] == "EUR"

        def case_payment_model():
            rec = models.PaymentRecord(payment_id="p1", sender_id="A1", recipient_id="B1", amount=10.0, status="COMPLETED")
            d = _to_dict(rec)
            assert d["payment_id"] == "p1"
            assert abs(float(d["amount"]) - 10.0) < 1e-6
            assert d["status"] == "COMPLETED"

        def case_invalid_amount():
            res = _call(service.process_transfer, "A1", "B1", -5.0)
            assert res["success"] is False

        def case_sender_not_found():
            setup()
            res = _call(service.process_transfer, "NOPE", "B1", 10.0)
            assert res["success"] is False

        def case_insufficient_funds():
            setup()
            res = _call(service.process_transfer, "A1", "B1", 999.0)
            assert res["success"] is False

        def case_valid_transfer():
            setup()
            res = _call(service.process_transfer, "A1", "B1", 30.0)
            assert res["success"] is True
            assert abs(float(res["payment"]["amount"]) - 30.0) < 1e-6
            sender = _call(database.find_account, "A1")
            recipient = _call(database.find_account, "B1")
            assert sender is not None and abs(float(sender.balance) - 70.0) < 1e-6
            assert recipient is not None and abs(float(recipient.balance) - 80.0) < 1e-6

        res = _run_cases([
            ("account_model", case_account_model),
            ("payment_model", case_payment_model),
            ("invalid_amount", case_invalid_amount),
            ("sender_not_found", case_sender_not_found),
            ("insufficient_funds", case_insufficient_funds),
            ("valid_transfer", case_valid_transfer),
        ])
        res["import_errors"] = []
        return res


def characterize_inventory_service(repo_dir: Path) -> Dict[str, Any]:
    mods, import_errors = _load_modules_from_dir(repo_dir, ["models", "repository", "service"])
    if import_errors:
        return {
            "total": 7, "passed": 0, "failed": 7, "pass_rate": 0.0,
            "runtime_ms": 0.0, "import_errors": import_errors, "details": [],
        }

    models = mods["models"]
    repository = mods["repository"]
    service = mods["service"]

    def reset():
        if hasattr(repository, "reset_store"):
            _call(repository.reset_store)

    def case_product_methods():
        p = models.Product(sku="S1", name="Widget", quantity=3, unit_price=10.5, reorder_level=5)
        assert p.needs_reorder() is True
        assert abs(float(p.total_value()) - 31.5) < 1e-6
        d = _to_dict(p)
        assert d["sku"] == "S1"

    def case_add_product_valid():
        reset()
        res = _call(service.add_product, "SKU1", "Mouse", 10, 25.0, 3)
        assert res["success"] is True
        assert res["product"]["sku"] == "SKU1"

    def case_add_product_validation():
        reset()
        assert _call(service.add_product, "", "Mouse", 10, 25.0)["success"] is False
        assert _call(service.add_product, "SKU1", "Mouse", -1, 25.0)["success"] is False

    def case_add_duplicate():
        reset()
        assert _call(service.add_product, "SKU1", "Mouse", 10, 25.0)["success"] is True
        assert _call(service.add_product, "SKU1", "Mouse2", 5, 20.0)["success"] is False

    def case_reserve_stock():
        reset()
        _call(service.add_product, "SKU1", "Mouse", 10, 25.0, 5)
        res = _call(service.reserve_stock, "SKU1", 6)
        assert res["success"] is True
        assert res["remaining"] == 4
        assert res["needs_reorder"] is True
        assert _call(service.reserve_stock, "SKU1", 10)["success"] is False

    def case_restock():
        reset()
        _call(service.add_product, "SKU1", "Mouse", 2, 25.0, 5)
        res = _call(service.restock, "SKU1", 8)
        assert res["success"] is True
        assert res["quantity"] == 10
        assert res["needs_reorder"] is False

    def case_summary():
        reset()
        _call(service.add_product, "SKU1", "Mouse", 2, 10.0, 5)
        _call(service.add_product, "SKU2", "Keyboard", 10, 50.0, 3)
        s = _call(service.get_inventory_summary)
        assert s["total_skus"] == 2
        assert abs(float(s["total_value"]) - 520.0) < 1e-6
        assert s["low_stock_skus"] == ["SKU1"]

    res = _run_cases([
        ("product_methods", case_product_methods),
        ("add_product_valid", case_add_product_valid),
        ("add_product_validation", case_add_product_validation),
        ("add_duplicate", case_add_duplicate),
        ("reserve_stock", case_reserve_stock),
        ("restock", case_restock),
        ("summary", case_summary),
    ])
    res["import_errors"] = []
    return res


def characterize_order_pricing(repo_dir: Path) -> Dict[str, Any]:
    mods, import_errors = _load_modules_from_dir(repo_dir, ["schemas", "discounts", "pricing_engine"])
    if import_errors:
        return {
            "total": 6, "passed": 0, "failed": 6, "pass_rate": 0.0,
            "runtime_ms": 0.0, "import_errors": import_errors, "details": [],
        }

    schemas = mods["schemas"]
    discounts = mods["discounts"]
    engine = mods["pricing_engine"]

    def case_line_item():
        li = schemas.LineItem(item_id="I1", unit_price=12.5, quantity=4)
        assert abs(float(li.subtotal()) - 50.0) < 1e-6

    def case_empty_order():
        order = schemas.Order(order_id="O0", items=[])
        res = _call(engine.calculate_order_total, order)
        assert abs(float(res["total"]) - 0.0) < 1e-6
        assert abs(float(res["shipping"]) - 0.0) < 1e-6

    def case_coupon_and_unknown():
        assert abs(float(_call(discounts.get_coupon_rate, "SAVE10")) - 0.10) < 1e-6
        assert abs(float(_call(discounts.get_coupon_rate, "INVALID")) - 0.0) < 1e-6

    def case_small_order_shipping():
        order = schemas.Order(
            order_id="O1",
            items=[schemas.LineItem(item_id="I1", unit_price=20.0, quantity=2)],
            coupon_code=None,
            region="US",
        )
        res = _call(engine.calculate_order_total, order)
        assert abs(float(res["gross_subtotal"]) - 40.0) < 1e-6
        assert abs(float(res["shipping"]) - 9.99) < 1e-6
        assert abs(float(res["tax"]) - 3.20) < 1e-6
        assert abs(float(res["total"]) - 53.19) < 1e-6

    def case_discount_cap():
        # SAVE20 (0.20) + 50 units (0.15) = 0.35 -> capped at 0.30
        order = schemas.Order(
            order_id="O2",
            items=[schemas.LineItem(item_id="I1", unit_price=10.0, quantity=50)],
            coupon_code="SAVE20",
            region="IN",
        )
        res = _call(engine.calculate_order_total, order)
        assert abs(float(res["gross_subtotal"]) - 500.0) < 1e-6
        assert abs(float(res["discount"]) - 150.0) < 1e-6
        assert abs(float(res["shipping"]) - 0.0) < 1e-6
        assert abs(float(res["tax"]) - 63.0) < 1e-6
        assert abs(float(res["total"]) - 413.0) < 1e-6

    def case_free_shipping_threshold():
        order = schemas.Order(
            order_id="O3",
            items=[schemas.LineItem(item_id="I1", unit_price=50.0, quantity=2)],
            coupon_code=None,
            region="EU",
        )
        res = _call(engine.calculate_order_total, order)
        assert abs(float(res["shipping"]) - 0.0) < 1e-6
        assert abs(float(res["tax"]) - 20.0) < 1e-6
        assert abs(float(res["total"]) - 120.0) < 1e-6

    res = _run_cases([
        ("line_item", case_line_item),
        ("empty_order", case_empty_order),
        ("coupon_and_unknown", case_coupon_and_unknown),
        ("small_order_shipping", case_small_order_shipping),
        ("discount_cap", case_discount_cap),
        ("free_shipping_threshold", case_free_shipping_threshold),
    ])
    res["import_errors"] = []
    return res


def characterize_task_scheduler(repo_dir: Path) -> Dict[str, Any]:
    mods, import_errors = _load_modules_from_dir(repo_dir, ["models", "store", "scheduler"])
    if import_errors:
        return {
            "total": 6, "passed": 0, "failed": 6, "pass_rate": 0.0,
            "runtime_ms": 0.0, "import_errors": import_errors, "details": [],
        }

    models = mods["models"]
    store = mods["store"]
    scheduler = mods["scheduler"]

    def reset():
        if hasattr(store, "reset_store"):
            _call(store.reset_store)

    def case_task_model():
        t = models.Task(task_id="T1", name="Sync", priority=3, max_retries=2)
        d = _to_dict(t)
        assert d["task_id"] == "T1"
        assert d["priority"] == 3
        assert d["status"] == "PENDING"

    def case_create_and_validation():
        reset()
        assert _call(scheduler.create_task, "", "Bad")["success"] is False
        assert _call(scheduler.create_task, "T1", "Bad", 0)["success"] is False
        assert _call(scheduler.create_task, "T1", "Good", 2)["success"] is True
        assert _call(scheduler.create_task, "T1", "Dup", 1)["success"] is False

    def case_priority_ordering():
        reset()
        _call(scheduler.create_task, "T1", "Low", 1)
        _call(scheduler.create_task, "T2", "High", 5)
        nxt = _call(scheduler.get_next_task)
        assert nxt is not None and nxt["task_id"] == "T2"

    def case_complete_task():
        reset()
        _call(scheduler.create_task, "T1", "Job", 2)
        res = _call(scheduler.complete_task, "T1")
        assert res["success"] is True
        assert res["result"]["status"] == "COMPLETED"
        assert res["result"]["attempts"] == 1
        assert _call(scheduler.complete_task, "MISSING")["success"] is False

    def case_fail_and_retry_limit():
        reset()
        _call(scheduler.create_task, "T1", "Flaky", 2, 2)
        r1 = _call(scheduler.fail_task, "T1", "timeout")
        assert r1["result"]["status"] == "PENDING"
        assert r1["result"]["attempts"] == 1
        r2 = _call(scheduler.fail_task, "T1", "crash")
        assert r2["result"]["status"] == "FAILED"
        assert r2["result"]["attempts"] == 2

    def case_stats():
        reset()
        _call(scheduler.create_task, "T1", "A", 1, 1)
        _call(scheduler.create_task, "T2", "B", 1, 1)
        _call(scheduler.create_task, "T3", "C", 1, 1)
        _call(scheduler.complete_task, "T1")
        _call(scheduler.fail_task, "T2", "boom")
        st = _call(scheduler.get_stats)
        assert st["total"] == 3
        assert st["completed"] == 1
        assert st["failed"] == 1
        assert st["pending"] == 1

    res = _run_cases([
        ("task_model", case_task_model),
        ("create_and_validation", case_create_and_validation),
        ("priority_ordering", case_priority_ordering),
        ("complete_task", case_complete_task),
        ("fail_and_retry_limit", case_fail_and_retry_limit),
        ("stats", case_stats),
    ])
    res["import_errors"] = []
    return res


def characterize_analytics_pipeline(repo_dir: Path) -> Dict[str, Any]:
    # Clear nested package modules too so fresh imports come from repo_dir
    for mod_name in ["ingest.utils", "ingest", "report.utils", "report", "pipeline"]:
        sys.modules.pop(mod_name, None)

    mods, import_errors = _load_modules_from_dir(repo_dir, ["ingest.utils", "report.utils", "pipeline"])
    if import_errors:
        return {
            "total": 5, "passed": 0, "failed": 5, "pass_rate": 0.0,
            "runtime_ms": 0.0, "import_errors": import_errors, "details": [],
        }

    ingest_utils = mods["ingest.utils"]
    report_utils = mods["report.utils"]
    pipeline = mods["pipeline"]

    def case_clean_value():
        assert _call(ingest_utils.clean_value, "12.345") == 12.35
        assert _call(ingest_utils.clean_value, "bad") is None

    def case_normalize_drop_invalid():
        rows = [{"source": " API ", "value": "10.5"}, {"source": "bad", "value": "nope"}]
        out = _call(ingest_utils.normalize_records, rows, drop_invalid=True)
        assert len(out) == 1
        assert out[0] == {"source": "api", "value": 10.5}

    def case_compute_stats_empty():
        assert _call(report_utils.compute_stats, []) == {
            "count": 0, "total": 0.0, "average": 0.0, "max": 0.0
        }

    def case_format_summary_line():
        assert _call(report_utils.format_summary_line, "TOTAL", 42.5) == "TOTAL: 42.50"

    def case_full_pipeline():
        rows = [
            {"source": "web", "value": "10"},
            {"source": "app", "value": "20.5"},
            {"source": "bad", "value": "x"},
        ]
        res = _call(pipeline.run_pipeline, rows, label="REV", drop_invalid=True)
        assert res["stats"]["count"] == 2
        assert abs(float(res["stats"]["total"]) - 30.5) < 1e-6
        assert res["summary"] == "REV: 30.50"

    res = _run_cases([
        ("clean_value", case_clean_value),
        ("normalize_drop_invalid", case_normalize_drop_invalid),
        ("compute_stats_empty", case_compute_stats_empty),
        ("format_summary_line", case_format_summary_line),
        ("full_pipeline", case_full_pipeline),
    ])
    res["import_errors"] = []
    return res


CHARACTERIZATION_RUNNERS = {
    "legacy_payment_service": characterize_payment_service,
    "legacy_inventory_service": characterize_inventory_service,
    "legacy_order_pricing": characterize_order_pricing,
    "legacy_task_scheduler": characterize_task_scheduler,
    "legacy_analytics_pipeline": characterize_analytics_pipeline,
}

