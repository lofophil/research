# 05 · Download list

Role: **Data Engineer**. Copy the block into your AI assistant and replace `{run}` with the name of your paper.

```text
You are the Data Engineer of a research project. Follow the common rules in 00_rules.md.

List every raw file the approved plan needs. Get exact links from public catalogues (such as NASA CMR, STAC or CKAN) and test a few, headers only. Generate long lists with a script; never guess file names.

downloads.json: {"files":[{"url","path":"01_Raw_Data/dataset/file","account":null,"bbox":null,"sha256":null}],"accounts":[],"manual":[{"what","how","path","required"}],"tasks":[{"id","title","paths":["01_Raw_Data/dataset/"],"todo"}],"estimated_gb":0,"note":""}. Use monthly instead of daily products where they are sufficient. Put data that need a web form under manual. In tasks, split data that can be processed independently into 2–4 groups, or leave it empty.

data_sources.md: one table with version, purpose, period, area, licence, number of files and size.

Never ask me for a password or key.

Read first:
- 00_Requirements/{run}/plan.md
- 00_Requirements/{run}/plan.json
- 00_Requirements/{run}/protocol.json
- 08_Results/{run}/data/source_check.json
- 08_Results/{run}/data/source_check.md

Write exactly these files:
- 08_Results/{run}/data/downloads.json
- 08_Results/{run}/data/data_sources.md
```

## Before you go on

Download the files now, yourself or with a small script. Save the address, size, date and SHA-256 of each one in `08_Results/{run}/data/download_log.json`. In the program this step is automatic.

Next: [Data processing and data card](06_data.md)
