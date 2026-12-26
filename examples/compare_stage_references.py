#!/usr/bin/env python3
"""Compare compiler references at matching stage boundaries in two custom bundles."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from opennpu import manifest, verify_bundle  # noqa: E402
from opennpu.bundle import output_stages, unpack  # noqa: E402
from opennpu.frontend.reference import Reference  # noqa: E402


def load_bundle(root):
    if verify_bundle(root, strict=True).get("model") != "onnx":
        raise ValueError(f"expected a custom graph bundle at {root}")
    doc = manifest.read_doc(root / manifest.MANIFEST)
    if not doc.get("bindings"):
        raise ValueError(f"{root} has no stage bindings")
    return doc


def read_output(path, task):
    data = path.with_name("expected.bin").read_bytes()
    if hashlib.sha256(data).hexdigest() != task["expected_sha256"]:
        raise ValueError(f"reference changed after verification in {path.parent}")
    return unpack(data, task)


def compare_stage(entry, baseline, candidate):
    stage = entry["stage_id"]
    left, right = manifest.read_doc(baseline), manifest.read_doc(candidate)
    shapes = [{x["name"]: x["logical_shape"] for x in t["inputs"]} for t in (left, right)]
    if shapes[0] != shapes[1] or left["logical_output_shape"] != right["logical_output_shape"]:
        raise ValueError(f"{stage} has different logical shapes")
    if any(t["output_dtype"] not in ("fp32", "bf16") for t in (left, right)):
        raise ValueError(f"expected floating-point outputs at {stage}")

    ref = read_output(baseline, left)
    actual = read_output(candidate, right)
    same_bytes = left["expected_sha256"] == right["expected_sha256"]
    metrics = Reference().compare(actual, ref, exact=same_bytes)
    row = dict(stage=stage, ops=entry["ops"], shape=list(ref.shape),
               baseline_dtype=left["output_dtype"], candidate_dtype=right["output_dtype"],
               same_bytes=same_bytes)
    for field in ("elements", "mismatches", "cosine", "psnr_db", "max_abs_diff"):
        row[field] = metrics[field]
    if row["mismatches"]:
        delta = np.abs(actual.astype(np.float64) - ref)
        index = np.unravel_index(delta.argmax(), ref.shape)
        row["worst"] = dict(index=list(map(int, index)), baseline=float(ref[index]),
                            candidate=float(actual[index]))
    return row


def compare(baseline, candidate):
    left, right = load_bundle(baseline), load_bundle(candidate)
    if left["source"] != right["source"] or left["input_names"] != right["input_names"]:
        raise ValueError("different source frontends or input bindings")
    if len(left["bindings"]) != len(right["bindings"]):
        raise ValueError("different stage counts")
    if output_stages(left) != output_stages(right):
        raise ValueError("different graph output bindings")

    rows = []
    for a, b, path_a, path_b in zip(left["bindings"], right["bindings"],
                                    left["stages"], right["stages"], strict=True):
        for key in ("stage_id", "ops", "sources"):
            if a[key] != b[key]:
                raise ValueError(f"{a['stage_id']} has different {key}")
        rows.append(compare_stage(a, baseline / path_a, candidate / path_b))
    first = next((row["stage"] for row in rows if row["mismatches"]), None)
    return dict(scope="compiler_references", alignment="structural_only",
                baseline_quant=left["quant"], candidate_quant=right["quant"],
                first_differing_stage=first, stages=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(compare(args.baseline, args.candidate), allow_nan=False, indent=2))
    except Exception as exc:
        print(json.dumps(dict(error=type(exc).__name__, detail=str(exc))), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
