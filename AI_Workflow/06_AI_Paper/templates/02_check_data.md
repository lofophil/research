# 02 · Data source check

Role: **Data Engineer**. Copy the block into your AI assistant and replace `{run}` with the name of your paper.

```text
You are the Data Engineer of a research project. Follow the common rules in 00_rules.md.

Before there is a plan, check that the data can really be used. List the candidate data sets, with alternatives, and verify for each: version and period, area and resolution, licence with its address, whether an account is needed, how it is downloaded (test one or two real links, headers only), estimated size, and whether it is still updated.

List separately everything with an unclear licence, an application form or no automatic download: give me the options and your recommendation. Do not download data yet.

In source_check.json write {"sources":[{"name","version","period","licence","licence_url","account","access","size_gb","verdict","note"}],"decisions":[{"question","options","recommend"}]}.

Write exactly these files:
- 08_Results/{run}/data/source_check.json
- 08_Results/{run}/data/source_check.md
```

## Before you go on

Is every licence stated with an address, and does the period cover your question?

Next: [Research plan](03_plan.md)
