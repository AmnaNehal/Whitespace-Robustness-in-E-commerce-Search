# WANDS real-world whitespace robustness experiment

**Status:** full original benchmark executed on all 42,994 products and 480 queries; additional exploratory title-phrase repair benchmark executed. This is a completed empirical experiment, not a guarantee of W-category journal acceptance.

## Data and provenance
Wayfair ANnotation Dataset (WANDS), companion to Chen et al., *WANDS: Dataset for Product Search Relevance Assessment*, ECIR 2022. Source: https://github.com/wayfair/WANDS. The uploaded CSVs are tab-separated and byte-identical to the corresponding entries in the supplied WANDS-main.zip (archive commit 3b74dcf4ba29ab8ff3e6a50b5b09fc627cb882b5). Input SHA-256 hashes are in `results/manifest.json`. Original input files are not modified or bundled again; the database includes all product IDs, titles, classes, queries and usable relevance judgments, not the full product descriptions/features. Original annotation rows: 233,448; 231,873 unique pairs, 1,467 repeated pairs (1,575 extra rows), 14 conflicting pairs excluded, 231,859 usable unique judgments. Conflicts are listed in `results/conflicting_labels.csv`. Missing product classes are represented as empty strings. Original names may already contain noise; `clean` means original unchanged WANDS titles. The second catalog condition synthetically modifies 28,613 titles. No real user intent labels exist for generated transformations. Boundary changes are simulated typos, analyzed separately from separator changes.

## Reproduce (Python 3.13.5, SQLite 3.46.1 with FTS5)
No third-party libraries are needed for the supplied Python programs. Place the original `product.csv`, `query.csv`, `label.csv` in a directory, e.g. `dataset/`. Run from this project directory:

```sh
python -m unittest discover -s tests -v
python run_wands.py --dataset dataset --output reproduced
python audit_and_analyze.py --dataset dataset --output reproduced
python title_extension.py --dataset dataset --output reproduced
```

## Design
Six methods: raw LIKE, normalized LIKE, FTS5 phrase, FTS5 bare terms, Python term substring, Python exact token matching. Five arms: raw, normalization, catalog greedy, exact-first greedy, CWRA. Two catalogs. Up to 12 perturbations per query, 6,014 applicable cases including baselines. 360,840 logical evaluations, 72,204 actual engine calls (identical method/input within query and scenario cached). 332,040 follow-up rows; audit found no duplicate/no-op follow-ups within the same method/arm/query/scenario/stratum. The exploratory title extension evaluates three arms (normalization, title exact-first greedy, title CWRA), with 216,504 logical evaluations and 24 new engine calls; unchanged searches are reused from original benchmark. Do not sum logical evaluations and call them independent experiments. No relevance labels or query_class are used in correction; labels are used only in evaluation. Title extension builds candidate phrases from contiguous original product-title spans up to eight words, retaining requested compact keys, preserving exact phrases, requiring at least two catalog titles for a unique repair, abstaining from ambiguous candidates. The greedy baseline uses the same index and chooses the most frequent candidate when ambiguous. This is post-hoc exploratory, not independent confirmatory evaluation.

## Metrics
Jaccard against each arm's own unperturbed result; parser errors are failures. Empty/empty similarity = 1, so consistency does not imply correctness. Exact-only and Exact+Partial relevance evaluated separately. Known-relevant recall is relative to pooled judgments; precision/F1 use judged retrieved products, not all retrieved items. Queries without Exact labels are excluded from Exact F1; 379 queries have Exact labels, 376 in boundary stratum. Unjudged products are unknown. Supplemental analysis gives coverage, precision bounds (conditional on known labels), conservative F1 sensitivity, fixed raw-baseline Jaccard and weight sensitivity. Real-data composite score is 100 times the mean of Jaccard and exact judged-pool F1 on eligible queries; not the four-component synthetic score. Macro averages across variants within query; query-level paired bootstrap with 2,000 resamples, 95% percentile intervals, exploratory/descriptive and not multiplicity-adjusted. Scores/thresholds are proposed not validated standards.

## Findings
Original-catalog separator changes: mean composite score raw 45.49, normalization 60.71, original CWRA 60.71; original CWRA exactly matches normalization for all query-level metrics. Its product-class dictionary yields no candidates on WANDS. Boundary changes: original CWRA/normalization 32.77 (original catalog), 34.98 (noisy catalog). Exploratory title CWRA improves boundary scores to 44.57 and 45.84, respectively. Original-catalog boundary exact judged-pool F1 rises from 2.63% to 10.86% (paired +8.24 percentage points; descriptive 95% CI 6.23–10.51). Jaccard rises 69.55% to 81.86%; composite improves +11.81 points (95% CI 9.21–14.66). However, exact-first greedy title baseline scores 45.09, marginally above title CWRA (44.57); 8 ambiguous decision instances are abstained from, and their intended meaning is not independently known. No claim of superiority over greedy or confirmed product identity safety on WANDS. Separator changes are not improved in Exact F1 by the title extension. Absolute retrieval F1 remains low because these are simple title-only retrieval methods, not tuned ranked production engines.

## Publication limitations / next steps
Original synthetic and real-data results answer different questions. WANDS does not contain verified conflicting SKU pairs or exhaustive negative-query truth; identity preservation and negative-query rejection must remain controlled synthetic outcomes. Catalog-side noise is artificial; clean title lexicon is a deployment assumption for exploratory noisy-catalog extension. Real-world human judgments are incomplete. Boundary changes may be semantic, so invariance is a hypothesis, not universal truth. A second independent benchmark and real typo/identifier intent labels, stronger ranked search baselines (e.g. BM25/Elasticsearch), locked algorithm with held-out evaluation and systematic literature review are needed before claiming W-category readiness or novelty. No fabricated or selectively discarded negative results. Full benchmark run once; six automated tests passed, database integrity and result consistency audited; no claim of independent reproduction of full benchmark.

## Files
- `research.py`: original search algorithms and transformation/repair functions.
- `run_wands.py`: full benchmark, conflict policy, caching, per-query and per-transformation results.
- `audit_and_analyze.py`: supplemental data and metric audit.
- `title_extension.py`: separately labeled exploratory extension and baselines.
- `results/wands.sqlite`: real benchmark database and FTS indexes.
- `results/all_executions.csv.gz`: all 360,840 original logical evaluations with input/output, returned IDs, errors and metrics. Use Python gzip or extract before opening CSV.
- `results/summary.csv`, `query_metrics.csv`, `paired_bootstrap.csv`, `by_transformation.csv`: main results.
- `results/overall_query_macro.csv`, `overall_paired_bootstrap.csv`, `nontrivial_summary.csv`, `nontrivial_query_metrics.csv`, `weight_sensitivity.csv`, `repair_actions.csv`: sensitivity analyses.
- `results/title_*.csv`, `title_manifest.json`: exploratory extension results and repair decisions.
- `results/manifest.json`, `audit.json`, `conflicting_labels.csv`: provenance/audit.
- `run.log`, `audit.log`, `title.log`, `tests.log`: actual execution logs.
