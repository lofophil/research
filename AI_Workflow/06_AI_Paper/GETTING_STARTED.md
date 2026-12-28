# Getting started with AI Paper

AI Paper takes a research question to a paper draft with figures, code, a data card and review reports. You decide twice: at **H1** you approve the plan, at **H2** you accept or return the paper.

There are two ways to use it.

| | A. The program | B. The task templates |
|---|---|---|
| What it does | Runs the steps, downloads data, reruns the code and checks numbers and DOIs for you | You paste each task into an AI assistant and check the result yourself |
| Computer | Windows 10/11 or Windows Server | Any |
| AI | Claude Code or Codex, signed in with a paid subscription | Any assistant that can read and write files and run Python |
| Start | This page | [templates/README.md](templates/README.md) |

## What to expect

- The program has been tested with simulated tasks. Up to now, no paper has been taken through H2 with it, so read every result critically.
- The window and the program's own messages are in Chinese. The command line below prints its instructions in English, and with `--language en` the AI writes its files in English.
- One paper needs at least 14 AI steps and uses a lot of a subscription's quota. When the quota runs out, the program waits and continues later.
- The AI works under your own Windows account. Use a computer without confidential files.
- You are responsible for the paper: check the data licences, the references and the journal's rules on AI use.

## 1. Install

You need:

1. **Python 3.12 or newer** (64-bit) from python.org or Miniconda.
2. **Git for Windows**, which also contains Git Bash.
3. **LibreOffice**, which turns the DOCX into a PDF.
4. **Claude Code** or **Codex**, installed and signed in with a subscription. With both, one platform reviews the work of the other. With one, a new session does the review.

Then, in PowerShell:

```powershell
git clone https://github.com/lofophil/research.git
cd research\AI_Workflow
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r 06_AI_Paper\requirements.txt
```

Keep the path short, for example `C:\research`, and do not put it in a synchronised folder or behind a link.

## 2. Check the computer

```powershell
.\.venv\Scripts\python.exe 06_AI_Paper\engine\paper.py setup --language en --project "My first paper"
```

It creates the project folders and prints one line per requirement. Solve every line that begins with `MISS`, then run it again until it ends with `Ready.` The last lines list the project IDs, such as `01_Research/05_My_first_paper`.

Do your geospatial packages live in another Python environment? Add `--research-python C:\path\to\python.exe`.

## 3. Ask a question

A good question names the place, the period, what is compared, and what would prove you wrong.

```powershell
.\.venv\Scripts\python.exe 06_AI_Paper\engine\paper.py new "Did the number of days above 35 C at station X increase from 1990 to 2020, or does the change coincide with the new instrument in 2006? Use public daily data only." --project 01_Research/05_My_first_paper
```

The command prints a run number, for example `R-20270105-101500`, and works on in the background.

```powershell
.\.venv\Scripts\python.exe 06_AI_Paper\engine\paper.py status R-20270105-101500
```

## 4. H1: approve the plan

```powershell
.\.venv\Scripts\python.exe 06_AI_Paper\engine\paper.py show R-20270105-101500
```

`show` prints what waits for you, the file to read and the open choices. Check that the question can be answered with the data, that a result could prove the hypothesis wrong, and that the measures are fixed before the experiment. Then approve, with one choice for each open decision, or return it:

```powershell
.\.venv\Scripts\python.exe 06_AI_Paper\engine\paper.py approve R-20270105-101500 H1 --choose D1=A D2=B
```

```powershell
.\.venv\Scripts\python.exe 06_AI_Paper\engine\paper.py reject R-20270105-101500 H1 --note "Use monthly data and add a second station."
```

## 5. While it works

| Situation | Command after `paper.py` |
|---|---|
| A step is blocked and asks you something | `decide <run> <step> --note "..."` |
| Try a blocked step again | `retry <run> <step>` |
| You want something changed | `comment <run> --note "..." [--restart <step>]` |
| Data need an account | `show <run>` prints the command that stores the key in Windows; then `resume <run>` |
| Go on without that data | `skip-data <run> <item>` |
| Stop and continue | `pause <run>`, `resume <run>` |
| The computer was restarted | `kick` |

Type keys only into the small window that opens, never into a question or a note.

## 6. H2: accept the paper

`show` lists the files. Read them in this order: the PDF, the review of the results, the reproduction report, the review of the paper, and the check of references and numbers. Open some references yourself and run the code once.

`approve <run> H2` copies the accepted files to `11_Products`. Nothing is published and nothing is sent to a journal. `reject <run> H2 --note "..." --restart <step>` repeats the work from the step you name.

## Where the files are

Everything is in `01_Research\<project>\`; `<run>` is the run number.

| Step | Result |
|---|---|
| Question and plan | `00_Requirements\<run>\plan.md`, `protocol.json` |
| Data sources | `08_Results\<run>\data\source_check.md`, `downloads.json` |
| Raw data | `01_Raw_Data\` |
| Processed data and data card | `02_Processed_Data\<run>\`, `08_Results\<run>\data\data_card.md` |
| Method and trial run | `04_Code\<run>\experiments\`, `08_Results\<run>\pilot\pilot.md` |
| Results and figures | `08_Results\<run>\experiments\results.json`, `08_Results\<run>\analysis\analysis.md`, `05_Images\<run>\figures\` |
| Paper | `09_Documents\<run>\manuscript\` |
| Reviews and checks | `10_Quality_Control\<run>\` |

## Test the program

The tests use simulated AI answers and no network.

```powershell
.\.venv\Scripts\python.exe -I -B 06_AI_Paper\engine\test_paper.py
```

## The window

The window is optional and in Chinese. Its source is in `app\`. To build it, put `Microsoft.Web.WebView2.Core.dll`, `Microsoft.Web.WebView2.WinForms.dll` and `WebView2Loader.dll` (64-bit) from Microsoft's NuGet package `Microsoft.Web.WebView2` into `app\` and run `app\build.ps1`. It uses the Python named in the environment variable `AIWF_PYTHON`, otherwise the one on `PATH`.

## Licence

You may use, change and share AI Paper, also commercially, if you keep the copyright notice and give credit: the code is under the MIT License, the text and images (including the task templates) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The studies in `projects/` are not included; all rights to them are reserved. Details: [LICENSE](../../LICENSE).
