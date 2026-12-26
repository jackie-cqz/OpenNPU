"""Read static matrix, DMA and scheduler counters from verified compiler bundles."""
from pathlib import Path

from . import manifest
from .api import _verified


_PRECISIONS = ("bf16", "int8", "w4")
_ENGINES = ("DMA", "PE", "COMP")
_MORPH_MODES = ("MODE0_16x16", "MODE1_4x64", "MODE2_4x16x4K")


def _stage_counters(root, rel, pinned):
    schedule = Path(rel).with_name("schedule.json").as_posix()
    if schedule not in pinned:
        return None
    doc = manifest.read_doc(root / schedule)
    if not isinstance(doc, dict) or not isinstance(doc.get("matrix", {}), dict):
        raise ValueError(f"{schedule}: invalid matrix schedule")
    matrix = doc.get("matrix", {})
    stats = matrix.get("real_w8a8_int8")
    if stats is None:
        return None
    if not isinstance(stats, dict):
        raise ValueError(f"{schedule}: invalid matrix counters")

    def count(key, source=stats, *, optional=False):
        if optional and key not in source:
            return None
        value = source.get(key)
        if type(value) is not int or value < 0:
            raise ValueError(f"{schedule}: invalid {key}")
        return value

    def optional_group(key, fields):
        group = matrix.get(key)
        if group is None:
            return None
        if not isinstance(group, dict):
            raise ValueError(f"{schedule}: invalid {key}")
        values = {field: count(field, group, optional=True) for field in fields}
        return None if None in values.values() else values

    macs = {p: count(f"final_{p}_macs") for p in _PRECISIONS}
    if sum(macs.values()) != count("final_total_macs"):
        raise ValueError(f"{schedule}: inconsistent MAC total")
    bus = count("final_total_bus_wire_bytes")
    op4_w = count("final_op4_w_wire_bytes", optional=True)
    if op4_w is not None and op4_w > bus:
        raise ValueError(f"{schedule}: final_op4_w_wire_bytes exceeds total bus traffic")

    # Mode selections are recorded during lowering, before final scheduling.
    modes = optional_group("morph_mode_counts", _MORPH_MODES)
    folds = count("op2_m1_fold_count", matrix, optional=True)
    # Even a partial legacy histogram can constrain the fold count.
    mode_one = (matrix.get("morph_mode_counts") or {}).get("MODE1_4x64")
    if folds is not None and mode_one is not None and folds > mode_one:
        raise ValueError(f"{schedule}: op2_m1_fold_count exceeds Mode 1 count")

    scheduler = matrix.get("scheduler", {})
    if not isinstance(scheduler, dict):
        raise ValueError(f"{schedule}: invalid scheduler")
    # Per-engine costs can overlap. Only the scheduler models that overlap.
    return dict(macs=macs, op2_count={p: count(f"final_{p}_op2_count") for p in _PRECISIONS},
                morph_mode_counts=modes, op2_m1_fold_count=folds,
                bus_wire_bytes=bus, op4_w_wire_bytes=op4_w,
                estimated_engine_cycles=optional_group("engine_cycle_totals", _ENGINES),
                scheduler_model_cycles=count("model_cycles_after", scheduler, optional=True))


def _summary(counters):
    def optional_sum(key, fields=()):
        values = [c[key] for c in counters]
        if None in values:
            return None
        if fields:
            return {field: sum(row[field] for row in values) for field in fields}
        return sum(values)

    # Weight the shares by work. Stage percentages can have very different denominators.
    macs = {p: sum(c["macs"][p] for c in counters) for p in _PRECISIONS}
    total = sum(macs.values())
    return dict(macs=macs, total_macs=total,
                mac_share_pct={p: round(100 * n / total, 2) if total else None
                               for p, n in macs.items()},
                op2_count={p: sum(c["op2_count"][p] for c in counters) for p in _PRECISIONS},
                morph_mode_counts=optional_sum("morph_mode_counts", _MORPH_MODES),
                op2_m1_fold_count=optional_sum("op2_m1_fold_count"),
                bus_wire_bytes=sum(c["bus_wire_bytes"] for c in counters),
                op4_w_wire_bytes=optional_sum("op4_w_wire_bytes"),
                estimated_engine_cycles=optional_sum("estimated_engine_cycles", _ENGINES),
                scheduler_model_cycles=optional_sum("scheduler_model_cycles"))


def inspect_bundle(bundle, *, by_stage=False):
    """Count each packaged stage once, independent of runtime dispatch frequency."""
    root = Path(bundle).resolve()
    doc, pinned = _verified(root)
    rows = []
    for rel in doc["stages"]:
        task = manifest.read_doc(root / rel)
        rows.append(dict(task=rel, image_bytes=task["image_bytes"],
                         counters=_stage_counters(root, rel, pinned)))
    missing = [r["task"] for r in rows if r["counters"] is None]
    report = dict(model=doc["model"], target=doc["target"], requested_quant=doc.get("quant"),
                  stages=len(rows), image_bytes=sum(r["image_bytes"] for r in rows),
                  missing_counters=missing,
                  totals=None if missing else _summary([r["counters"] for r in rows]))
    if by_stage:
        report["by_stage"] = rows
    return report
