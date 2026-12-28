# Task templates

These are the steps of AI Paper as English prompts, adapted for work by hand. They work with any AI assistant that can read and write files and run Python. With a chat-only assistant, you attach the files, save the answers and run the code yourself.

## How to use them

1. Create a project folder with these subfolders: `00_Requirements`, `01_Raw_Data`, `02_Processed_Data`, `04_Code`, `05_Images`, `08_Results`, `09_Documents`, `10_Quality_Control`, `12_Logs`.
2. Choose a short name for the paper, such as `hot-days`, and use it wherever a template says `{run}`.
3. Start a new chat for each step. Give it the [common rules](00_rules.md), your research question and the template.
4. Do the check under "Before you go on". Continue only when the files exist and the check is satisfied.

## Order

| No. | Step | Role | Needs |
|---|---|---|---|
| 01 | [Literature scan](01_scan.md) | Literature Researcher | your question |
| 02 | [Data source check](02_check_data.md) | Data Engineer | your question |
| 03 | [Research plan](03_plan.md) | Principal Investigator | 01, 02 |
| 04 | [Literature review](04_literature.md) | Literature Researcher | 01, 03 |
| 05 | [Download list](05_sources.md) | Data Engineer | 03, 02 |
| 06 | [Data processing and data card](06_data.md) | Data Engineer | 03, 05 |
| 07 | [Method code and trial run](07_method.md) | Experiment Analyst | 03, 05 |
| 08 | [Experiment and figures](08_experiment.md) | Experiment Analyst | 03, 06, 07 |
| 09 | [Introduction and methods](09_draft.md) | Paper Author | 03, 04, 06, 07 |
| 10 | [Review of the results](10_review_results.md) | Independent Reviewer | 03, 06, 07, 08 |
| 11 | [Full paper](11_manuscript.md) | Paper Author | 03, 09, 04, 06, 08, 10 |
| 12 | [Review of the paper](12_review_paper.md) | Independent Reviewer | 03, 04, 10, 11, 08 |
| 13 | [Submission material](13_submission.md) | Paper Author | 03, 11, 12 |
| 14 | [Web page and code repository](14_site.md) | Web and Code Editor | 03, 11, 08, 12 |

Steps whose needs are finished can run at the same time: 01 with 02; after H1, 04 with 05; then 06 with 07.

Two decisions are always yours. **H1**, after step 03: approve the plan before any data are downloaded. **H2**, after step 13: accept the paper or send it back.

## What the program adds

By hand you do four things that the [program](../GETTING_STARTED.md) does itself: download the files, rerun the code, check numbers and DOIs, and send work back after a review.

## Licence

CC BY 4.0: use and adapt the templates freely, with credit to "AI Paper by lofophil, https://github.com/lofophil/research".
