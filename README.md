# Sakila Text-to-SQL: metadata enrichment and Execution Accuracy

This repository contains the pipeline used to measure how **metadata enrichment** affects the
**Execution Accuracy (EX)** of a Text-to-SQL system built on a local large language model.
Indonesian questions about the MySQL [Sakila](https://dev.mysql.com/doc/sakila/en/) database are
answered by Qwen3.5-9B under four metadata conditions:

| Condition | What the model receives |
|---|---|
| S0 | Technical metadata only: tables, columns, data types, keys, relationships |
| S1 | S0 + a short definition of every table and column |
| S2 | S0 + a detailed description of every table and column |
| S3 | S2 + business rule cards (stock availability, monthly rewards, late returns) |

S0 is what an LLM gets when it is connected directly to the database. S1–S3 add business
metadata that is written into the [DataHub](https://datahub.com/) catalog and read back through
the [Model Context Protocol](https://modelcontextprotocol.io/) (MCP).

## How the pipeline works

```text
data/metadata ──► DataHub ──MCP──► snapshot per condition ─┐
                                                           ▼
data/questions.jsonl ─────────────────────────────► prompt ─► local LLM (llama.cpp)
                                                                     │ SQL
data/reference_sql.jsonl ─► reference result                        ▼
            │                                            read-only MySQL (Sakila)
            └──────────────► compare results (EX) ◄──────────────────┘
                                     │
                   ledger ─► analysis: EX, paired tests, figures
```

One trial = one question × one condition × one repetition. The design has 30 questions ×
4 conditions × 5 repetitions = 600 trials. The question is the unit of analysis.

## Repository layout

| Path | Contents |
|---|---|
| `text_to_sql/database/` | Install official Sakila in an isolated MySQL container, read-only connections, schema and data fingerprint |
| `text_to_sql/dataset/` | Load questions and reference SQL; complexity labels from Spider's hardness rules |
| `text_to_sql/metadata/` | Business metadata rubric, DataHub writes, MCP exports, snapshots S0–S3 |
| `text_to_sql/prompt/` | Build the system and user messages from instruction, snapshot, and question |
| `text_to_sql/generation/` | llama.cpp client (one request per trial) and SQL extraction |
| `text_to_sql/execution/` | Read-only SQL policy and bounded execution |
| `text_to_sql/evaluation/` | Execution Accuracy comparison and replay on eight data variations |
| `text_to_sql/experiment/` | Trial plan, append-only ledger, and the runner |
| `text_to_sql/analysis/` | EX summaries, paired statistics, and figures |
| `data/` | 30 questions, reference SQL, data variations, and business metadata (`data/metadata/`) |
| `prompts/generation.txt` | The fixed instruction given to the model |
| `configs/experiment.toml` | All settings: paths, database, DataHub, model, sampling, seeds |
| `infra/` | Docker Compose for MySQL, DataHub, and the llama.cpp server |
| `environments/metadata/` | Separate Python environment for the DataHub SDK and MCP server |
| `tests/` | Unit tests per component; `tests/integration/` needs the MySQL container |

The DataHub SDK pins an older SQLGlot than the SQL policy uses, so DataHub and MCP tools run in
`environments/metadata` and exchange JSON files with the main pipeline.

## Business metadata rubric

Every element of one kind has the same components, in the same order, and none is empty
(`text-to-sql metadata check` enforces this and reports the word counts of S1 and S2):

| Level | Tables | Columns |
|---|---|---|
| S1 | Definition: one phrase with the essential meaning | Definition: one phrase with the essential meaning |
| S2 | Definition + Isi baris + Hubungan | Definition + Format + Nilai + Kosong + Peran |
| S3 | S2 + business rule cards: Istilah, Definisi, Aturan, Pengecualian, Sumber | |

The files are `data/metadata/tables.csv`, `columns.csv`, and `business_terms.csv`.
S1 follows the ISO/IEC 11179-4 rules for data definitions (a concise descriptive phrase that
states the essential meaning, without usage information); no word count is imposed.

## Running the experiment

Requirements: Docker with an NVIDIA GPU, [uv](https://docs.astral.sh/uv/), Python 3.12.

```bash
uv sync --group analysis --group dev
uv sync --project environments/metadata
uv run text-to-sql database setup          # MySQL + official Sakila, read-only
uv run text-to-sql database inspect        # schema and data fingerprint
uv run text-to-sql dataset check           # 30 questions, complexity labels
uv run text-to-sql metadata check          # rubric applied to data/metadata
environments/metadata/.venv/bin/python infra/datahub/prepare.py
docker compose --env-file secrets/datahub.env -f infra/datahub/compose.yaml --profile quickstart up -d
environments/metadata/.venv/bin/python infra/datahub/bootstrap_token.py
uv run text-to-sql metadata technical      # technical metadata into DataHub
uv run text-to-sql metadata snapshots      # S0-S3 through MCP
docker compose --env-file secrets/datahub.env -f infra/datahub/compose.yaml --profile quickstart stop
docker compose -f infra/llm/compose.yaml up -d
uv run text-to-sql experiment check        # inputs, reference results, token budgets; no generation
uv run text-to-sql experiment run          # 600 trials; resumable
uv run text-to-sql variations              # stored SQL on eight data variations
uv run text-to-sql analyze                 # EX, statistics, figures in outputs/analysis
```

Model weights go to `downloads/models/qwen3.5-9b/` (see `configs/experiment.toml` for the source
and SHA-256). Credentials are generated into `secrets/`; all results are written to `outputs/`.
Neither is tracked by git.

## Statistics

The five repetitions of a question in one condition are summed. The four conditions are compared
with a paired permutation test over question blocks; the six pairwise contrasts use an exact
two-sided sign-flip test with Holm correction; 95% intervals come from a question bootstrap
stratified by complexity. Seeds are fixed in `configs/experiment.toml`.

## License

MIT for the code in this repository. Sakila, DataHub, the MCP SDK, llama.cpp, and the model
weights keep their own licenses; see `THIRD_PARTY_NOTICES.md`.
