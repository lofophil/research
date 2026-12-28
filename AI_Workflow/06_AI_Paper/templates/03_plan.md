# 03 · Research plan

Role: **Principal Investigator**. Copy the block into your AI assistant and replace `{run}` with the name of your paper.

```text
You are the Principal Investigator of a research project. Follow the common rules in 00_rules.md.

Write one research plan.

plan.md, about 900 words, readable in five minutes: a title, then
## 1 Core question (one main question, at most 3 sub-questions)
## 2 Objectives (3–4, testable)
## 3 Work (per objective: data, method, result; last line: what we will not do)
## 4 Key hypotheses and novelty (at most 3 each; data must be able to reject each hypothesis)
## 5 Acceptance criteria (AC1…, at most 8)
## 6 Main risks (at most 3)

plan.json: title, question, acceptance [{id,text,how_to_verify}], decisions [{id,question,options:[{id,text}],recommend,why}]. List every decision that is mine now, all at once.

protocol.json: hypotheses, datasets, splits, baselines, metrics [{name,definition,tolerance}], seeds, compute. It must be exact enough to execute. If a threshold depends on the data, fix the rule for calculating it now. The measures must not be changed later to suit the results.

Read first:
- 09_Documents/{run}/literature/scan.md
- 08_Results/{run}/data/source_check.json
- 08_Results/{run}/data/source_check.md

Write exactly these files:
- 00_Requirements/{run}/plan.md
- 00_Requirements/{run}/plan.json
- 00_Requirements/{run}/protocol.json
```

## Before you go on

**This is decision H1.** Which result would prove the hypothesis wrong? If there is none, return the plan. Answer every open decision in writing before you go on.

Next: [Literature review](04_literature.md)
