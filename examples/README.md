# OpenNPU Examples

| Directory | What it demonstrates | Requires PyTorch / Hardware? |
| --- | --- | --- |
| [`offline_demo/`](offline_demo/) | Pre-compiled, strictly verified 2-stage BF16 bundle (`MatMul -> ReLU`) ready for immediate `opennpu verify` and `opennpu run --backend mock` or ZCU102 dispatch. | No PyTorch; runs offline or on ZCU102 |
| [`quickstart/`](quickstart/) | Compile a custom PyTorch `nn.Module` from scratch into `opennpu.bundle.v1`, run strict binary verification, and execute in resident mode. | PyTorch (host compilation) |
| [`custom_op/`](custom_op/) | Developer guide to adding a new operator across frontend import, microcode lowering, non-circular binary verification, and RTL simulation. | Guide |

## Immediate 10-Second Smoke Test

```sh
make build
opennpu verify examples/offline_demo --strict
opennpu run examples/offline_demo --mode resident --backend mock --out-dir build/demo_out
```

## Compare compiler references offline

Run [compare_stage_references.py](compare_stage_references.py) with a baseline
and a candidate custom graph bundle. A self-comparison of the included demo
needs only Python and NumPy.

```sh
python examples/compare_stage_references.py examples/offline_demo examples/offline_demo
# Replace these paths with your own compiled bundles.
python examples/compare_stage_references.py build/baseline build/candidate
```

The script strictly verifies both bundles and compares each stage's
`expected.bin` after decoding its logical FP32 or BF16 tensor. The JSON
report identifies the first stage with different values, or `null` for a
logical match. Each differing stage includes the zero-based index and values
at the largest absolute error. `same_bytes` covers physical storage including
padding. Cosine is `null` for a zero vector. A completed comparison exits 0
even when values differ. Invalid or incompatible bundles produce a JSON
error on stderr and exit 2.

Keep the model, weights, and example inputs fixed when testing a compiler
change. The script checks the frontend, input bindings, ordered stage
operations, dependencies, output bindings, and logical shapes. Matching
structure alone cannot establish identical weights or inputs. A stage can
contain multiple layers and inherit earlier errors. For measured RTL outputs,
use [the simulation flow](../docs/simulation.md).

### Check classification accuracy

For one exported matrix of logits shaped `[N, C]`, provide integer class
IDs in a `[N]` NumPy array. Use at least two classes, numbered from zero to
`C - 1`. Optionally save independent FP32 model outputs from the same
examples and class order as finite `float32` logits shaped `[N, C]`.

```sh
python examples/compare_stage_references.py build/baseline build/candidate \
  --labels labels.npy --reference-logits fp32.npy
```

The `classification` report gives each bundle's top-1 accuracy as a fraction,
`top1_delta` (candidate minus baseline), and the prediction agreement rate.
Every changed prediction counts once in `flips`. The candidate can fix a
baseline error (`corrected`), lose a correct prediction (`regressed`), or
switch to a different wrong class (`both_wrong_changed`). These counts sum
to `flips`, even when the two accuracies are identical.

Class selection ignores physical padding and breaks ties in favor of the
lowest class ID. With `--reference-logits`, the report adds reference accuracy,
prediction agreement with that model, and numerical metrics over all logits.
Bundle comparisons cover only the samples embedded in both bundles.

### Score saved logits across batches

Concatenate the decoded rows from each run into one finite `[N, C]` NumPy
matrix per model. Remove padded rows from the final batch and keep the same
sample and class order across files. Supply `--labels` and optionally
`--reference-logits`.

```sh
python examples/compare_stage_references.py --logits baseline.npy candidate.npy \
  --labels labels.npy --reference-logits fp32.npy
```

This mode reports `scope=provided_logits` with `classification.stage=null`.
It reads only the supplied arrays and skips bundle verification. The caller
is responsible for data provenance and alignment.
