"""Read static matrix and DMA counters from verified compiler bundles."""
from pathlib import Path

from . import manifest
from .api import _verified


_PRECISIONS = ("bf16", "int8", "w4")


def _stage_counters(root, rel, pinned):
    schedule = Path(rel).with_name("schedule.json").as_posix()
    if schedule not in pinned:
        return None
    doc = manifest.read_doc(root / schedule)
    if not isinstance(doc, dict) or not isinstance(doc.get("matrix", {}), dict):
        raise ValueError(f"{schedule}: invalid matrix schedule")
    stats = doc.get("matrix", {}).get("real_w8a8_int8")
    if stats is None:
        return None
    if not isinstance(stats, dict):
        raise ValueError(f"{schedule}: invalid matrix counters")

    def count(key):
        value = stats.get(key)
        if type(value) is not int or value < 0:
            raise ValueError(f"{schedule}: invalid {key}")
        return value

    macs = {p: count(f"final_{p}_macs") for p in _PRECISIONS}
    if sum(macs.values()) != count("final_total_macs"):
        raise ValueError(f"{schedule}: inconsistent MAC total")
    return dict(macs=macs, op2_count={p: count(f"final_{p}_op2_count") for p in _PRECISIONS},
                bus_wire_bytes=count("final_total_bus_wire_bytes"))


def _summary(counters):
    # Weight the shares by work. Stage percentages can have very different denominators.
    macs = {p: sum(c["macs"][p] for c in counters) for p in _PRECISIONS}
    total = sum(macs.values())
    return dict(macs=macs, total_macs=total,
                mac_share_pct={p: round(100 * n / total, 2) if total else None
                               for p, n in macs.items()},
                op2_count={p: sum(c["op2_count"][p] for c in counters) for p in _PRECISIONS},
                bus_wire_bytes=sum(c["bus_wire_bytes"] for c in counters))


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
