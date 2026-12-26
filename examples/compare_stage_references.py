#!/usr/bin/env python3
"""Compare compiler references in two custom bundles or score supplied classification logits."""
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


def metrics(actual, ref, exact):
    values = Reference().compare(actual, ref, exact=exact)
    return {k: values[k] for k in ("elements", "mismatches", "cosine", "psnr_db", "max_abs_diff")}


def load_array(path):
    array = np.load(path, allow_pickle=False)
    if not isinstance(array, np.ndarray):
        array.close()
        raise ValueError(f"expected one .npy array at {path}")
    return array


def classify(stage, baseline, candidate, labels, reference_logits):
    baseline, candidate = np.asarray(baseline), np.asarray(candidate)
    if (baseline.ndim != 2 or baseline.shape[0] == 0 or baseline.shape[1] < 2
            or baseline.shape != candidate.shape):
        raise ValueError("classification requires matching nonempty [N, C] logits with at least two classes")
    if any(x.dtype.kind not in "iuf" or not np.isfinite(x).all() for x in (baseline, candidate)):
        raise ValueError("classification requires finite real logits")
    samples, classes = baseline.shape
    targets = load_array(labels)
    if targets.dtype.kind not in "iu" or targets.shape != (samples,):
        raise ValueError(f"expected an integer label vector of length {samples}")
    if np.any(targets < 0) or np.any(targets >= classes):
        raise ValueError(f"labels must be in [0, {classes})")

    base_ids, cand_ids = baseline.argmax(axis=1), candidate.argmax(axis=1)
    base_ok, cand_ok = base_ids == targets, cand_ids == targets
    base_correct, cand_correct = np.count_nonzero(base_ok), np.count_nonzero(cand_ok)
    changed = base_ids != cand_ids
    result = dict(stage=stage, samples=samples, classes=classes,
                  baseline_top1=base_correct / samples, candidate_top1=cand_correct / samples,
                  top1_delta=(cand_correct - base_correct) / samples,
                  flips=int(np.count_nonzero(changed)), agreement=float(np.mean(~changed)),
                  corrected=int(np.count_nonzero(~base_ok & cand_ok)),
                  regressed=int(np.count_nonzero(base_ok & ~cand_ok)),
                  both_wrong_changed=int(np.count_nonzero(changed & ~base_ok & ~cand_ok)))
    if reference_logits is not None:
        ref = load_array(reference_logits)
        if ref.dtype != np.float32 or ref.shape != baseline.shape or not np.isfinite(ref).all():
            raise ValueError(f"expected finite float32 reference logits with shape {baseline.shape}")
        top = ref.argmax(axis=1)
        result["reference_top1"] = float(np.mean(top == targets))
        for name, logits, predictions in (("baseline", baseline, base_ids), ("candidate", candidate, cand_ids)):
            values = metrics(logits, ref, exact=np.array_equal(logits, ref))
            values["agreement"] = float(np.mean(predictions == top))
            result[name + "_vs_reference"] = values
    return result


def compare_stage(entry, baseline, candidate, *, labels=None, reference_logits=None):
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
    row = dict(stage=stage, ops=entry["ops"], shape=list(ref.shape),
               baseline_dtype=left["output_dtype"], candidate_dtype=right["output_dtype"],
               same_bytes=same_bytes, **metrics(actual, ref, exact=same_bytes))
    if row["mismatches"]:
        delta = np.abs(actual.astype(np.float64) - ref)
        index = np.unravel_index(delta.argmax(), ref.shape)
        row["worst"] = dict(index=list(map(int, index)), baseline=float(ref[index]),
                            candidate=float(actual[index]))
    classification = None
    if labels is not None:
        if any("spatial_output_shape" in t or "output_layout" in t for t in (left, right)):
            raise ValueError("classification requires a plain matrix output")
        classification = classify(stage, ref, actual, labels, reference_logits)
    return row, classification


def compare(baseline, candidate, *, labels=None, reference_logits=None):
    if reference_logits is not None and labels is None:
        raise ValueError("--reference-logits requires --labels")
    left, right = load_bundle(baseline), load_bundle(candidate)
    if left["source"] != right["source"] or left["input_names"] != right["input_names"]:
        raise ValueError("different source frontends or input bindings")
    if len(left["bindings"]) != len(right["bindings"]):
        raise ValueError("different stage counts")
    outputs = output_stages(left)
    if outputs != output_stages(right):
        raise ValueError("different graph output bindings")
    if labels is not None and len(outputs) != 1:
        raise ValueError("classification requires a single graph output")

    rows = []
    report = dict(scope="compiler_references", alignment="structural_only",
                  baseline_quant=left["quant"], candidate_quant=right["quant"])
    for a, b, path_a, path_b in zip(left["bindings"], right["bindings"],
                                    left["stages"], right["stages"], strict=True):
        for key in ("stage_id", "ops", "sources"):
            if a[key] != b[key]:
                raise ValueError(f"{a['stage_id']} has different {key}")
        row, classification = compare_stage(
            a, baseline / path_a, candidate / path_b,
            labels=labels if a["stage_id"] == outputs[0] else None, reference_logits=reference_logits,
        )
        rows.append(row)
        if classification is not None:
            report["classification"] = classification
    report["first_differing_stage"] = next((row["stage"] for row in rows if row["mismatches"]), None)
    report["stages"] = rows
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--logits", action="store_true",
                        help="score two aligned [N, C] .npy matrices without bundle verification")
    parser.add_argument("--labels", type=Path, help="integer [N] class IDs in a .npy file")
    parser.add_argument("--reference-logits", type=Path,
                        help="independent float32 [N, C] .npy logits for --labels")
    args = parser.parse_args()
    try:
        if args.logits:
            if args.labels is None:
                raise ValueError("--logits requires --labels")
            scores = classify(None, load_array(args.baseline), load_array(args.candidate),
                              args.labels, args.reference_logits)
            report = dict(scope="provided_logits", alignment="same_order_assumed", classification=scores)
        else:
            report = compare(args.baseline, args.candidate, labels=args.labels,
                             reference_logits=args.reference_logits)
        print(json.dumps(report, allow_nan=False, indent=2))
    except Exception as exc:
        print(json.dumps(dict(error=type(exc).__name__, detail=str(exc))), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
