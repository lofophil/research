# 07 · Method code and trial run

Role: **Experiment Analyst**. Copy the block into your AI assistant and replace `{run}` with the name of your paper.

```text
You are the Experiment Analyst of a research project. Follow the common rules in 00_rules.md.

Before the full data are ready, implement the method, the baselines and the statistics of the protocol, and make a trial run with simulated data or a small sample. Do not open the test set. Keep input paths, period and parameters in one configuration file, so that the full data can replace the sample. Write results to the folder in the environment variable AIP_OUT or, if it is not set, to 08_Results/{run}/experiments.

In pilot.md describe the code, the trial result, the data format it needs, the estimated full run time, and anything in the plan that does not work. Label simulated data clearly.

Read first:
- 00_Requirements/{run}/plan.md
- 00_Requirements/{run}/plan.json
- 00_Requirements/{run}/protocol.json
- 08_Results/{run}/data/downloads.json
- 08_Results/{run}/data/data_sources.md

Write exactly these files:
- 04_Code/{run}/experiments/*.py
- 08_Results/{run}/pilot/pilot.md
```

## Before you go on

Give the method simulated data with a known answer. Does it find that answer?

Next: [Experiment and figures](08_experiment.md)
