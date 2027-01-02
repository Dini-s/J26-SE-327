HRIM V4 Integration Candidate — Stage 2
========================================

Main dataset: hrim_v4_integration_candidate_R01_R14.csv
Audit workbook: HRIM_V4_stage2_integration_audit.xlsx

Integration:
- V3 is the canonical source for R01, R12, R13 and R14.
- Stage 1 R02-R11 structural/dependency/evolution records are integrated.
- Stage 1 R01 rows are excluded because the same five modules already exist in V3.
- Module identifiers for R02-R11 are harmonized as java::module_path.
- The dataset retains 768 semantic feature columns from V3.
- R02-R11 semantic vectors remain unavailable because semantic.zip contained no CSV data.
- Five R02-R11 evolution records remain unavailable; no zero imputation is applied.
- fan_in/fan_out/total_coupling are mapped to graph_in_degree/graph_out_degree/graph_total_degree.
- Missing PageRank, betweenness and component identifiers are not fabricated.
- The exploratory semantic CSV was not merged because its snapshot alignment is marked unverified and it contains duplicate repository/package records.
- R15 is not included because no R15 feature dataset was supplied.
- No prediction labels are included.

Current coverage:
- R01-R14
- 3,035 unique repository/module records
- 768 semantic dimensions
- 265 records with semantic_available=True
- 2,770 records with semantic_available=False
- 3,030 records with evolution_available=True
- 5 records with evolution_available=False

This is an integration candidate, not the final fully complete HRIM V4 training dataset.
Complete semantic extraction/alignment for R02-R11, add R15 if required, and construct/validate the three prediction targets before final model training.
