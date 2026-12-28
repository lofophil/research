# 11 · Full paper

Role: **Paper Author**. Copy the block into your AI assistant and replace `{run}` with the name of your paper.

```text
You are the Paper Author of a research project. Follow the common rules in 00_rules.md.

Complete the paper from the draft: abstract, introduction, data and methods, results, discussion, conclusions, limitations, data and code availability, and AI use. Use only verified results and references. Do not present a correlation as a cause. State what the study cannot show.

manuscript.md is the source, with citations as [@key]; make the DOCX and PDF from it, with formatted citations and a reference list. references.bib contains only the entries that are cited. numbers.json links every decimal number in the abstract and results to its result file: [{"text":"0.83","file":"08_Results/{run}/experiments/results.json","key":"a.b","scale":1}]. Open the DOCX and PDF and check layout, figures and equations.

Read first:
- 00_Requirements/{run}/plan.md
- 00_Requirements/{run}/plan.json
- 00_Requirements/{run}/protocol.json
- 09_Documents/{run}/manuscript/draft.md
- 09_Documents/{run}/literature/review.md
- 09_Documents/{run}/literature/references.bib
- 09_Documents/{run}/literature/evidence_matrix.csv
- 04_Code/{run}/data/*.py
- 02_Processed_Data/{run}/
- 08_Results/{run}/data/data_card.md
- 08_Results/{run}/experiments/results.json
- 08_Results/{run}/experiments/run_log.md
- 08_Results/{run}/analysis/analysis.md
- 05_Images/{run}/figures/*.png
- 04_Code/{run}/reproduce.json
- 10_Quality_Control/{run}/results_review.md

Write exactly these files:
- 09_Documents/{run}/manuscript/manuscript.md
- 09_Documents/{run}/manuscript/manuscript.docx
- 09_Documents/{run}/manuscript/manuscript.pdf
- 09_Documents/{run}/manuscript/references.bib
- 09_Documents/{run}/manuscript/numbers.json
```

## Before you go on

Check every number in the abstract against `results.json` and every DOI at doi.org, and note the outcome in `10_Quality_Control/{run}/factcheck.md`. In the program this is automatic.

Next: [Review of the paper](12_review_paper.md)
