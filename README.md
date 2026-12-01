# ESG Greenwashing Detector

[![CI](https://github.com/ananya240903/ESG-Greenwashing-Detector/actions/workflows/ci.yml/badge.svg)](https://github.com/ananya240903/ESG-Greenwashing-Detector/actions/workflows/ci.yml)

Upload an Indian company's sustainability report and see which of its environmental claims are
backed up by its own figures, which are vague, and which are left unsupported.

Large listed companies in India must publish a **BRSR** (Business Responsibility and
Sustainability Report) every year. These reports mix hard numbers ("Scope 1 emissions fell 12%")
with soft statements ("we are deeply committed to the planet"). Checking every claim against the
rest of a 40 to 80 page report by hand is slow. This project does a first pass automatically:

1. It reads the PDF and splits it into the BRSR's standard sections.
2. It finds the sentences that make an environmental claim.
3. For each claim, it searches the same report for evidence.
4. It gives each claim a **verdict**, with the reason and the passage it relied on:
   - **Substantiated**: a passage in the report backs the claim.
   - **Vague**: the claim is too general to check ("we care about water").
   - **Unsupported**: the claim is specific, but nothing in the report backs it.
5. It gives each report a **risk score** from 0 to 100: the share of its claims that are vague or
   unsupported, with headline claims counting more.

Everything is shown in a web dashboard, where you can upload reports, compare them and read
every claim with its evidence.

<!-- Screenshots live in docs/screenshots/ (overview.png, report.png, upload.png). To refresh one,
     capture the running dashboard at about 1900 x 950 and save it under the same name. -->
![The Overview page: risk score and verdict mix for every report](docs/screenshots/overview.png)

> **Read the scores with care.** On a hand-labelled test set the verdicts score a macro F1 of 0.49,
> where 1.0 is perfect, against 0.26 for the simple baseline it replaced. Use them to compare
> reports and to find claims worth reading yourself, not as findings about a company. See
> [How well it works](#how-well-it-works).

## Contents

- [Quick start](#quick-start)
- [Using the dashboard](#using-the-dashboard)
- [How it works](#how-it-works)
- [How well it works](#how-well-it-works)
- [A worked example](#a-worked-example)
- [API](#api)
- [Repository layout](#repository-layout)
- [Development](#development)
- [Troubleshooting](#troubleshooting)
- [Status and next steps](#status-and-next-steps)

## Quick start

**You need** Docker Desktop (or Docker Engine with Compose), about 15 GB of free disk space and
8 GB of RAM. No GPU is needed; everything runs on the CPU.

**1. Start everything.** From the repository root:

```bash
docker compose up -d --build
```

This starts eight containers (the API, two Python workers, the dashboard, Postgres, Kafka,
ZooKeeper and a Kafka UI). The first start takes a while: it builds the images and downloads
about 1 GB of models into a cached volume.

**2. Train the two claim classifiers, once.** They are not stored in git. Training downloads two
public datasets and takes about 40 minutes on a CPU:

```bash
docker compose run --rm tools python -m scripts.train_classifier --task claims
docker compose run --rm tools python -m scripts.train_classifier --task specificity
docker compose restart analyzer-worker
```

Without them the pipeline still parses reports, but finds no claims.

**3. Get a BRSR report.** Companies publish their BRSR as a PDF, usually inside or next to the
annual report on their investor-relations page; they are also filed with the stock exchanges
(BSE and NSE). The project was developed on the FY2023-24 reports of Axis Bank, Hindustan
Unilever, NTPC, Tata Steel and Wipro. PDFs are not stored in git; keep your copies in `data/`.

**4. Upload it.** Open the dashboard at <http://127.0.0.1:8501>, go to **Upload**, choose the
PDF, type the company name and the year the financial year ends (FY2023-24 is `2024`), and press
**Upload and analyse**. A progress bar follows the report through the pipeline; a typical report
takes a few minutes. Then press **Open report**.

You can also upload from the command line (on Windows PowerShell, type `curl.exe`):

```bash
curl -F file=@data/tatasteel_fy2023-24.pdf -F company="Tata Steel" -F fiscalYear=2024 \
     http://127.0.0.1:8080/api/reports
```

| Service | Address |
|---|---|
| Dashboard | <http://127.0.0.1:8501> |
| API | <http://127.0.0.1:8080/api/reports> |
| Kafka UI (Kafdrop) | <http://127.0.0.1:9000> |
| Postgres | `127.0.0.1:5432`, user, password and database all `esg` |

Use `127.0.0.1` rather than `localhost`; see [Troubleshooting](#troubleshooting).

## Using the dashboard

The dashboard has three pages. Every filter is kept in the page address, so you can bookmark or
share a filtered view.

- **Overview** ranks all analysed reports by risk score and shows each one's mix of verdicts.
  Click a bar to open that report, or click a coloured segment to open just that report's vague
  or unsupported claims. Filter by company name and financial year.
- **Report** shows one report: its risk score, its claims by topic, and a chart of where in the
  BRSR the claims sit (click a bar to show only that section). Below that, every claim is listed
  with its verdict, the reason, its scores and the evidence passages, with the one it relied on
  marked. Filter by verdict, topic, section or text; sort by how specific or confident the claims
  are; download the list as CSV. The **Manage** menu re-runs the analysis or removes the report.
- **Upload** adds new reports and shows every report's progress through the pipeline. Any report
  can be re-run or removed here, including one that failed.

| Report | Upload |
|---|---|
| ![A report's claims, with where they sit in the BRSR and their evidence](docs/screenshots/report.png) | ![A report moving through the pipeline](docs/screenshots/upload.png) |

Removing a report deletes its PDF and everything derived from it. Uploading the same PDF again
re-creates it from scratch. Uploading a file that is already there just opens the existing report.

## How it works

```
   PDF + company + year
            │
     ┌──────▼───────┐  report.uploaded  ┌───────────────┐  report.parsed  ┌─────────────────┐
     │ ingestor-api │ ────────────────▶ │ parser-worker │ ──────────────▶ │ analyzer-worker │
     │ Java, Spring │      (Kafka)      │    Python     │     (Kafka)     │     Python      │
     └──────┬───────┘                   └───────┬───────┘                 └────────┬────────┘
            │                                   │                                  │
            └──────────── Postgres + pgvector: reports, chunks, claims, verdicts ──┘
            ▲
            │ HTTP
     ┌──────┴───────┐
     │  dashboard   │
     │  Streamlit   │
     └──────────────┘
```

**The components**

- **ingestor-api** (Java 17, Spring Boot 3): the only way in. It checks the upload is a PDF,
  fingerprints it (SHA-256) so the same file is never processed twice, saves it, records it in
  Postgres and puts the report's ID on a Kafka topic. It also serves the results to the dashboard.
- **parser-worker** (Python): reads the PDF and splits it into chunks.
- **analyzer-worker** (Python): finds the claims, gathers evidence and decides the verdicts.
- **Postgres with pgvector**: stores everything, including the vector embedding of each chunk
  used for search. The schema is in [db/init/](db/init/).
- **Kafka**: a queue between the stages. Messages carry only a report ID (`{"reportId": 42}`);
  the data itself stays in Postgres. Parsing is quick and model inference is slow, so the two run
  as separate workers that can each be scaled on their own.
- **dashboard** (Streamlit): reads and changes data only through the API.

**What happens to one report**

1. **Parse.** PyMuPDF extracts the text and tables. The parser detects the BRSR's structure:
   Section A (company details), Section B (management and the director's statement) and
   Section C, which holds the nine principles (Principle 6 is the environment). Text is cut into
   chunks of about 200 words, tables into slices of rows, each labelled with its section,
   principle and page. Each chunk is embedded with `BAAI/bge-small-en-v1.5` for semantic search.
2. **Find claims.** The text is split into sentences, and a classifier keeps those that make an
   environmental claim. A second classifier scores how specific each claim is, from vague (0) to
   specific (1). Both are ClimateBERT models fine-tuned on public datasets of labelled climate
   claims. Each claim is also tagged with the BRSR topics it covers, such as GHG emissions or
   water, by keyword rules.
3. **Gather evidence.** For each claim the report is searched two ways: by keywords (BM25, good at
   exact terms and figures) and by meaning (vector search, good at paraphrases). The two result
   lists are merged, and a cross-encoder reranker reads each candidate together with the claim to
   pick the best three passages. A claim is never allowed to be its own evidence.
4. **Decide the verdict.** A natural language inference (NLI) model scores whether each passage
   entails or contradicts the claim. A figure check looks for the claim's numbers (94%, 2,928
   tonnes, 3 lakh) elsewhere in the report, since NLI models handle tables of figures badly.
   Explicit rules turn these scores into a verdict with a written reason that cites the passage,
   for example *"Backed by text, Principle 2, p. 32 (entailment 0.91)."*
5. **Score the report.** The risk score is the share of claims that are vague or unsupported,
   weighted by prominence: claims in Section B, where the headline commitments are, count 1.5
   times. It is computed by a database view, [db/init/002_report_risk.sql](db/init/002_report_risk.sql).

The original version of this project scored each passage with two FinBERT sentiment models. That
approach is kept as the **baseline** that every new stage is measured against.

Each stage is described in more detail in [nlp-analyzer/README.md](nlp-analyzer/README.md).

## How well it works

Every stage was measured, either on public test sets or on a gold set of 200 sentences from the
five BRSRs above, labelled by hand. Thresholds were tuned on one half of the gold set (dev) and
the numbers below are from the other half (test). Ranges are 95% confidence intervals.

**Finding and grading claims** (public test sets; F1 combines precision and recall, 1.0 is perfect):

| Task | Baseline | This project |
|---|---|---|
| Is this sentence an environmental claim? (265 sentences) | 0.62 (0.54–0.69) | **0.84** (0.78–0.90) |
| Is this passage specific rather than vague? (320 paragraphs) | 0.54 (0.48–0.59) | **0.74** (0.66–0.79) |

**On the BRSR gold set:**

| Stage | Result |
|---|---|
| Claim extraction: share of extracted sentences that really are claims | 0.73 (0.66–0.78) |
| Evidence search: a backing passage among the top 3 results | **0.91** (keywords alone 0.84, meaning alone 0.83) |
| Verdicts: macro F1 over the three verdicts (87 test claims) | **0.49** (0.37–0.60); baseline 0.26; always guessing the most common verdict 0.23 |

What this means:

- **Evidence search works well.** For 9 in 10 substantiated claims, the backing passage is in the
  top three results.
- **Verdicts are the weak stage.** They are almost twice as good as the baseline, but not
  reliable. The NLI model barely tells substantiated claims from unsupported ones, mostly because
  BRSR evidence is largely tables of numbers. The figure check gave the biggest gain (macro F1
  from 0.39 to 0.49).
- **The labels have limits.** One person labelled the gold set, quickly (a median of 16 seconds
  per claim). A second pass over the test claims agreed with the first 84% of the time (Cohen's
  kappa 0.73): consistent, but not checked by a second person.
- **Risk scores are best read as lower bounds**, because the verdicts lean towards
  "substantiated".

**Risk scores of the five development reports:**

| Report | Claims | Substantiated | Vague | Unsupported | Risk score |
|---|---|---|---|---|---|
| NTPC | 25 | 9 | 7 | 9 | 64.0 \* |
| Wipro | 28 | 11 | 9 | 8 | 60.7 |
| Axis Bank | 42 | 28 | 6 | 8 | 33.3 |
| Tata Steel | 143 | 96 | 27 | 20 | 32.7 |
| HUL | 185 | 126 | 37 | 22 | 30.9 |

\* NTPC was re-run after an image rebuild had pulled newer library versions. PyMuPDF 2.2 found
two more tables in the PDF (179 chunks instead of 177), one claim moved from vague to
substantiated, and the score went from 68.0 to 64.0, with no change to the code. All other numbers
in this README come from the earlier run. Library versions are now pinned so this cannot happen
silently again; see [Reproducibility](#reproducibility).

Full tables, with precision, recall, ROC AUC, confusion matrices and every rule variant tried:
[nlp-analyzer/eval/metrics.md](nlp-analyzer/eval/metrics.md) (public test sets) and
[nlp-analyzer/eval/gold_metrics.md](nlp-analyzer/eval/gold_metrics.md) (gold set).

<details>
<summary>Parsing results on the five reports</summary>

| Report | Pages | Chunks (text / table) | Section A / B / C starts on page | Principles found |
|---|---|---|---|---|
| Axis Bank | 41 | 119 / 79 | 1 / 6 / 11 | 1–9 |
| HUL | 75 | 163 / 78 | 10 / 20 / 26 | 1–9 |
| NTPC | 40 | 101 / 76 (78 since the re-run) | 2 / 9 / 12 | 1–9 |
| Tata Steel | 80 | 199 / 117 | 2 / 22 / 27 | 1–9 |
| Wipro | 47 | 104 / 73 | 2 / 9 / 12 | 1–9 |

</details>

## A worked example

One claim from HUL's FY2023-24 BRSR, followed through the pipeline. Page 32, under Principle 2,
has a headline figure:

> 94% Sustainable sourcing of paper and board

1. **Parse.** It lands in a Section C, Principle 2 text chunk on page 32.
2. **Find claims.** The claim classifier scores it 0.91, so it is kept. The specificity classifier
   gives 0.45: it has a figure, but it is a heading fragment rather than a sentence. It is tagged
   *sustainable sourcing*.
3. **Gather evidence.** The best passage (reranker relevance 6.9) is the rest of the same chunk,
   with the claim itself cut out: *"we have achieved sustainable sourcing for 94% of our total
   paper and board, 81% of our total tomatoes and 79% of our total tea procured during the
   calendar year 2023."* Next come the CEO's letter (page 3) and the director's statement (page 23).
4. **Decide the verdict.** NLI scores the top passage as entailing the claim (0.91), so it is
   **substantiated**: *"Backed by text, Principle 2, p. 32 (entailment 0.91)."* The hand label
   agrees.

**And one it gets wrong.** Wipro: *"We estimate that close to more than 50% of suppliers by value
of business would be assessed for environmental impact."* It is called substantiated because a
nearby passage on supplier assessment is relevant enough (reranker score 2.8, threshold 2). That
passage is on the same topic but does not back the 50% estimate, and the hand label is
unsupported. Relevance measures topic, not support; a stricter support test is one of the
[next steps](#status-and-next-steps).

<details>
<summary>The HUL claim as the API returns it (trimmed)</summary>

`GET /api/reports/2/claims`:

```json
{
  "id": 1879,
  "sentence": "94% Sustainable sourcing of paper and board",
  "location": { "kind": "text", "section": "C", "principle": 2, "page": 32 },
  "claimScore": 0.914,
  "specificityScore": 0.451,
  "topics": ["sourcing"],
  "verdict": {
    "label": "substantiated",
    "confidence": 0.907,
    "reason": "Backed by text, Principle 2, p. 32 (entailment 0.91).",
    "citedChunkIds": [6010]
  },
  "evidence": [
    { "rank": 1, "location": { "kind": "text", "section": "C", "principle": 2, "page": 32 },
      "rerankScore": 6.94, "cited": true, "ownPassage": true, "text": "48.1%* of key crops were sourced sustainably. ..." },
    { "rank": 2, "location": { "kind": "text", "section": null, "principle": null, "page": 3 },
      "rerankScore": 4.11, "cited": false, "ownPassage": false, "text": "Chief Executive Officer and Managing Director ..." },
    { "rank": 3, "location": { "kind": "text", "section": "B", "principle": null, "page": 23 },
      "rerankScore": 3.49, "cited": false, "ownPassage": false, "text": "We believe that corporates will need to play ..." }
  ]
}
```

`ownPassage: true` marks the rest of the claim's own chunk; the models saw it with the claim cut out.

</details>

## API

All endpoints are under <http://127.0.0.1:8080>. Errors come back as JSON with a `detail` message.

| Endpoint | What it does |
|---|---|
| `POST /api/reports` | Upload a PDF (form fields `file`, `company`, `fiscalYear`). 202 when queued; 200 with the existing report if the same file was uploaded before |
| `GET /api/reports?company=` | List reports, newest first, optionally filtered by company name |
| `GET /api/reports/{id}` | One report and its status: `UPLOADED → PARSING → PARSED → ANALYZING → ANALYZED`, or `FAILED` with an error |
| `POST /api/reports/{id}/reprocess` | Send a report through the pipeline again |
| `DELETE /api/reports/{id}` | Remove a report, everything derived from it and its PDF. 204; 409 while a worker is processing it |
| `GET /api/reports/risk` | Every analysed report with its verdict counts and risk score, riskiest first |
| `GET /api/reports/{id}/claims?verdict=&topic=` | A report's claims in reading order, each with its verdict, reason and top 3 evidence passages. Optional filters: `verdict` (`substantiated`, `vague`, `unsupported`) and `topic` (`ghg`, `water`, `energy`, `waste`, `biodiversity`, `air`, `sourcing`) |

## Repository layout

```
ingestor-api/         Java API: upload, storage, Kafka publishing, read and delete endpoints
nlp-analyzer/
  esg/parsing/        PDF parsing and BRSR-aware chunking
  esg/claims/         sentence splitting, claim and specificity classifiers, topic tags
  esg/retrieval/      BM25, vector search, rank fusion, reranker
  esg/verdict/        NLI, the figure check, the verdict rules
  esg/eval/           datasets, metrics, gold-set loading
  esg/workers/        the parser and analyzer workers
  scripts/            training, evaluation, gold-set export
  eval/               committed results (metrics.md, gold_metrics.md) and the gold labels
  label_app.py        the Streamlit app used to hand-label the gold set
dashboard/            Streamlit dashboard (Overview, Report, Upload pages)
db/init/              Postgres schema, the risk-score view, claim topics
docker-compose.yml    the whole system, plus a "tools" service for one-off jobs
```

The [nlp-analyzer](nlp-analyzer/README.md) and [ingestor-api](ingestor-api/README.md) folders
have their own READMEs with the details of each stage and every setting.

## Development

**Tests** (each block from the repository root; on macOS and Linux use `.venv/bin/` instead of
`.venv/Scripts/`, and `./mvnw` instead of `mvnw.cmd`). The same tests run on GitHub Actions for
every push and pull request ([.github/workflows/ci.yml](.github/workflows/ci.yml)).

```bash
# Python environment, with the same pinned versions as the Docker images
python -m venv .venv
.venv/Scripts/pip install torch -c nlp-analyzer/constraints.txt     --index-url https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple
.venv/Scripts/pip install -r nlp-analyzer/requirements.txt -c nlp-analyzer/constraints.txt

# Worker unit tests (no models, database or Kafka needed)
cd nlp-analyzer && ../.venv/Scripts/python -m pytest

# Dashboard tests (a small fake of the API runs inside the tests; no Docker needed)
.venv/Scripts/pip install -r dashboard/requirements.txt -c dashboard/constraints.txt pytest
cd dashboard && ../.venv/Scripts/python -m pytest

# Java tests (an in-memory H2 database stands in for Postgres, and Kafka is mocked)
cd ingestor-api && mvnw.cmd test

# Parse PDFs and print what the chunker found, without Postgres or Kafka
cd nlp-analyzer && ../.venv/Scripts/python scripts/parse_pdf.py ../data/*.pdf
```

**Evaluation** runs in Docker, where the models are:

```bash
docker compose run --rm tools python -m scripts.evaluate        # public test sets -> eval/metrics.md
docker compose run --rm tools python -m scripts.evaluate_gold   # gold set -> eval/gold_metrics.md
docker compose run --rm tools python -m pytest -m eval          # fails if a metric drops below its floor
```

The gold-set evaluation needs the five development reports in the database.

### Reproducibility

`requirements.txt` lists the version ranges the code works with. `constraints.txt`, in
[nlp-analyzer/](nlp-analyzer/constraints.txt) and [dashboard/](dashboard/constraints.txt), pins
the exact version of every installed package, and the Dockerfiles install with it, so rebuilding
an image cannot change the results. To upgrade on purpose: change the ranges, rebuild, regenerate
`constraints.txt` with `pip freeze` inside the container, then re-run the reports and the
evaluations so the numbers in this README match the code.

## Troubleshooting

- **`localhost` does not respond on Windows.** WSL can hold the IPv6 address `[::1]:8080`, so
  `localhost` goes nowhere. Use `127.0.0.1`.
- **Kafka exits on start with `NodeExists`.** After Docker was shut down uncleanly, ZooKeeper
  still remembers the old Kafka broker. Restart ZooKeeper, wait a few seconds and start again:
  `docker compose restart zookeeper && docker compose up -d`.
- **Reports are parsed but have no claims.** The classifiers have not been trained; see step 2 of
  the [quick start](#quick-start).
- **A report shows `FAILED`.** The error is on the Upload page. Fix the cause, then press
  **Re-run**.
- **"Structure needs cleaning" or missing-module errors inside containers.** Docker's virtual disk
  is corrupted, usually after unclean shutdowns. Back up the database with `pg_dump`, reset
  Docker's data, rebuild and restore.

## Status and next steps

The project was rebuilt in four phases, all complete:

1. **Foundation**: Postgres, a single docker-compose, BRSR-aware PDF parsing.
2. **Claims**: fine-tuned claim and specificity classifiers, an evaluation harness, baseline numbers.
3. **Verification**: evidence retrieval, the verdict model, the hand-labelled gold set.
4. **Surface**: the API for results, the dashboard, the figure check, topic tagging.

Next steps, in order of expected gain:

1. A second, careful labeller, to put the verdict numbers on firmer ground.
2. A stricter test for "substantiated" than reranker relevance, which rewards passages on the
   same topic (the Wipro example), for example requiring NLI entailment or a figure match.
3. A large language model as a judge, for comparison with the NLI model.
4. Topic labels in the gold set, to measure the topic tagging.
