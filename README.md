<div align="center">

<img src="assets/logo.png" alt="Singularity logo" width="360">

# Singularity

**Turn SQL Server stored procedures into typed Pydantic v2 models — no hand-written schemas.**

[![CI](https://github.com/Samuel-Urrego/Singularity/actions/workflows/ci.yml/badge.svg)](https://github.com/Samuel-Urrego/Singularity/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/singularitysql?label=PyPI)](https://pypi.org/project/singularitysql/)
![Python](https://img.shields.io/badge/Python-3.10%20%7C%203.11%20%7C%203.12%20%7C%203.13-3776AB?logo=python&logoColor=white)
![Pydantic v2](https://img.shields.io/badge/Pydantic-v2-E92063)
![License: MIT](https://img.shields.io/badge/License-MIT-22C55E)

[Overview video](docs/media/singularity-overview.mp4) · [Architecture](#architecture) · [Quickstart](#quickstart) · [Python API](#python-api) · [Configuration](#configuration)

</div>

![](https://github.com/user-attachments/assets/65922a4d-c155-47d4-9858-b42beca3d728)

*13-second overview · [repo-hosted MP4 backup](docs/media/singularity-overview.mp4) · [poster](docs/media/singularity-overview.png) · [rendering recipe](docs/media/src/) · attachment hosted in [issue #4](https://github.com/Samuel-Urrego/Singularity/issues/4)*

## What it is

**Singularity** (published as `singularitysql`) bridges SQL Server and Python. Point it at a database, choose one or more stored procedures, and it reads the SQL Server system catalog to produce **Pydantic v2 models** for their parameters and result sets — either as `.py` source files you can commit and review, or as runtime classes created on the fly. It can also render Markdown documentation for each procedure.

### The problem it solves

When a Python service calls SQL Server stored procedures, every procedure usually needs a hand-written model for its parameters and result columns. Those models drift as soon as a column is renamed, and nobody notices until production. Singularity derives the models directly from the database catalog, so the schema you call is the schema the database actually exposes.

| Approach | Lines of code | Maintainable | Type-safe |
|---|---|---|---|
| Hand-written Pydantic models | 100s–1000s | ❌ drifts with schema changes | ⚠️ by hand |
| Raw dicts / tuples | fewer | ❌ | ❌ |
| **SingularitySQL** | **0 per procedure** | ✅ catalog is the source of truth | ✅ Pydantic v2 |

## Features

- 🔌 **Auto-connect** — builds a pyodbc connection string from TOML config and detects the server generation with `SELECT @@VERSION`.
- 🧠 **Version-aware strategies** — Modern (SQL Server 2016+), Legacy (2008–2014, with a `sys.columns` fallback) and Azure SQL strategies behind one facade.
- 📦 **Two output modes** — `source` returns valid Python source (typed `BaseModel`, `from_db()` classmethod); `dynamic` returns a real model class via `create_model()`.
- 🧩 **Multi result set support** — `generate_all_models()` emits one model per result set; OUTPUT/INOUT parameters become optional fields.
- 🏷️ **Full type mapping** — `INT`→`int`, `VARCHAR`→`str`, `DATETIME`→`datetime`, `BIT`→`bool`, `DECIMAL`→`float`, unknown types fall back to `str` with a warning.
- 🎨 **Configurable naming** — `snake_case`, `camelCase` or `PascalCase` field names, with sanitization for titles, spaces and Python keywords.
- 🗂️ **File naming templates** — `{schema}`, `{database}` and `{sp_name}` placeholders.
- 📝 **Markdown docs** — `singularity docs --config config.toml` writes one Markdown file per procedure: parameter table, result-set columns, descriptions from `sys.extended_properties`, and the generated model source.
- 🛡️ **Nullable awareness** — nullable columns and output parameters become `Optional[T]`.
- ⚡ **uv-first** — locked dependencies in `uv.lock`.

## Architecture

![Singularity architecture](docs/architecture.svg)

The pipeline is a facade over three small layers:

| Layer | Module | Responsibility |
|---|---|---|
| Introspection | `singularity/introspector.py`, `singularity/version/` | Connect with pyodbc, detect the server version, pick the Modern/Legacy/Azure strategy, fill `SPMetadata`. |
| Generation | `singularity/model_generator.py` | Map SQL types, sanitize field names, emit source or dynamic Pydantic v2 models. |
| Execution | `singularity/executor.py` | `from_db()` support: call the stored procedure with typed parameters and return model instances. |
| CLI | `singularity/cli/` | Typer app with `generate` and `docs` commands, TOML config validation via Pydantic. |

## Installation

```bash
# with uv (recommended)
uv add singularitysql

# or pip
pip install singularitysql
```

**Prerequisite:** an [ODBC Driver for SQL Server](https://learn.microsoft.com/en-us/sql/connect/odbc/download-odbc-driver-for-sql-server) (17 or 18) and a SQL Server login that can read the catalog of the target database (`VIEW DEFINITION` is enough to see procedure definitions; `db_datareader` is not required for introspection).

> **Windows users:** the `singularity` script is installed into `.venv/Scripts/`. Activate the virtual environment first or run `uv run singularity ...`.

## Quickstart

### 1. Create a config file

Start from [`config.example.toml`](config.example.toml):

```toml
# config.toml
[connection]
server = "localhost"
database = "AdventureWorks"
driver = "ODBC Driver 18 for SQL Server"
trusted_connection = true          # Windows auth; set false + username/password for SQL auth

[sp_selection]
procedures = ["dbo.usp_GetOrders", "dbo.usp_GetCustomers"]
# pattern = "usp_%"                # or a wildcard against INFORMATION_SCHEMA.ROUTINES

[output]
directory = "generated_models"
mode = "source"
file_naming = "{schema}_{sp_name}.py"
naming_convention = "snake_case"
```

### 2. Generate models

```bash
singularity generate --config config.toml
```

The command connects, prints the detected server version, introspects each procedure and writes one `.py` file per procedure. It finishes with a Rich summary table and exits non-zero if any procedure failed:

```text
Connected. Detected version: modern
┏━━━━━━━━━━━━━━━━━━━┳━━━━━━━━┳━━━━━━━━━┳━━━━━━━━┓
┃ SP Name           ┃ Params ┃ Columns ┃ Status ┃
┡━━━━━━━━━━━━━━━━━━━╇━━━━━━━━╇━━━━━━━━━╇━━━━━━━━┩
│ dbo.usp_GetOrders │      1 │       4 │ OK     │
└───────────────────┴────────┴─────────┴────────┘
Done. 1 succeeded, 0 failed.
```

> **Note:** the CLI is designed for `mode = "source"`. With `mode = "dynamic"` it still connects and introspects but only reports the summary; use the Python API (below) to obtain the runtime class.

### 3. Use the generated models

Generated files contain typed fields and a `from_db()` classmethod that executes the procedure and returns model instances:

```python
from generated_models.dbo_usp_GetOrders import UspGetOrders

# construct manually from any mapping, or:
orders = UspGetOrders.from_db(conn_str, CustomerId=42)
```

### 4. Generate Markdown documentation

```bash
singularity docs --config config.toml --output docs/stored-procedures
```

Writes one `<sp_name>.md` per procedure with parameter and column tables, extended-property descriptions and the generated Pydantic model source. Output defaults to `[output].docs_directory` when set, otherwise `docs/`.

## Python API

```python
from singularity import SQLServerIntrospector, generate_model, generate_all_models

introspector = SQLServerIntrospector(conn_str)   # "DRIVER={...};SERVER=...;DATABASE=..."
introspector.connect()
version = introspector.detect_version()          # ServerVersion.MODERN
metadata = introspector.introspect("usp_GetOrders")   # SPMetadata

# 1. Runtime model (create_model)
DynamicModel = generate_model(metadata, mode="dynamic")
row = DynamicModel(id=1, customer_name="Acme", total=99.99)
rows = DynamicModel.from_db(conn_str, CustomerId=42)

# 2. Source code string you can write to a file
source = generate_model(metadata, mode="source")

# 3. Procedures with several result sets
models_or_sources = generate_all_models(metadata, mode="source")
```

Public exports: `SQLServerIntrospector`, `generate_model`, `SPMetadata`, `ColumnInfo`, `Parameter`, `ServerVersion`, `SingularityError`, `SpNotFoundError`.

## Configuration

Full commented example in [`config.example.toml`](config.example.toml). Configuration is validated with Pydantic when loaded by the CLI.

### `[connection]`

| Field | Required | Default | Description |
|---|---|---|---|
| `server` | ✅ | — | Server hostname or IP |
| `database` | ✅ | — | Database name |
| `driver` | ❌ | `ODBC Driver 18 for SQL Server` | ODBC driver name |
| `trusted_connection` | ❌ | `true` | Windows authentication; ignores username/password |
| `username` | ❌ | — | SQL login username (when `trusted_connection = false`) |
| `password` | ❌ | — | SQL login password (when `trusted_connection = false`) |

> Keep real credentials out of version control; prefer Windows/integrated auth or environment-specific config files that are not committed.

### `[sp_selection]`

| Field | Required | Description |
|---|---|---|
| `procedures` | ❌ | Explicit list of procedure names (schema-qualified or not) |
| `pattern` | ❌ | SQL `LIKE` wildcard resolved against `INFORMATION_SCHEMA.ROUTINES` (e.g. `usp_%`) |

Provide at least one of the two. Both can be combined; names are introspected in order.

### `[output]`

| Field | Required | Default | Description |
|---|---|---|---|
| `directory` | ❌ | `.` | Output directory for generated files |
| `mode` | ❌ | `source` | `source` or `dynamic` |
| `file_naming` | ❌ | `{sp_name}.py` | Template using `{schema}`, `{database}`, `{sp_name}` |
| `naming_convention` | ❌ | `snake_case` | `snake_case`, `camelCase` or `PascalCase` |
| `docs_directory` | ❌ | `docs` | Default output directory for `singularity docs` |

## Supported SQL Server versions

| Version | Strategy | Parameter introspection | Result set metadata |
|---|---|---|---|
| SQL Server 2016+ | `ModernIntrospector` | `sys.parameters` | `sp_describe_first_result_set` |
| SQL Server 2008–2014 | `LegacyIntrospector` | `sys.parameters` | `sp_describe_first_result_set`, with `sys.columns` + `sys.objects` fallback |
| Azure SQL Database | `AzureIntrospector` | `sys.parameters` | `sys.dm_exec_describe_first_result_set` |

The server generation is parsed from `SELECT @@VERSION`: output containing `Azure SQL` selects Azure, years 2016 or later select Modern, everything else selects Legacy.

## Type mapping

| SQL Server type | Python | Pydantic field |
|---|---|---|
| `INT`, `BIGINT`, `SMALLINT`, `TINYINT` | `int` | `int` |
| `VARCHAR`, `NVARCHAR`, `CHAR`, `NCHAR`, `TEXT` | `str` | `str` |
| `DATETIME`, `DATETIME2`, `DATE`, `SMALLDATETIME` | `datetime` | `datetime` |
| `BIT` | `bool` | `bool` |
| `DECIMAL`, `NUMERIC`, `FLOAT`, `REAL`, `MONEY` | `float` | `float` |
| `UNIQUEIDENTIFIER` | `str` | `str` |
| Unknown types (e.g. `HIERARCHYID`) | `str` + warning | `str` |

See `singularity/model_generator.py` (`TYPE_MAP`) for the exact list.

## Project structure

```text
Singularity/
├── singularity/
│   ├── cli/                 # Typer app: _app.py, generate.py, docs_generate.py, config.py
│   ├── version/             # Modern, Legacy, Azure introspection strategies + version parser
│   ├── introspector.py      # SQLServerIntrospector facade
│   ├── model_generator.py   # SQL → Pydantic v2 (dynamic + source, multi result set)
│   ├── executor.py          # execute_sp / execute_sp_multi for from_db()
│   ├── types.py             # SPMetadata, Parameter, ColumnInfo
│   └── exceptions.py        # SingularityError, SpNotFoundError
├── tests/                   # 130 pytest tests (mocked pyodbc, no live DB needed)
├── config.example.toml      # Commented configuration reference
├── docs/
│   ├── architecture.svg     # Diagram shown above
│   └── media/               # Overview video, poster and the recipe that renders them
└── pyproject.toml           # Package metadata, ruff/mypy/pytest config
```

## Testing & quality

```bash
git clone https://github.com/Samuel-Urrego/Singularity
cd Singularity
uv sync --extra dev

uv run pytest                      # 130 passed (last verified locally)
uv run ruff check .                # lint
uv run mypy singularity/           # strict type check
uv run pre-commit install          # optional git hooks
```

The suite covers type mapping, field sanitization, config loading, CLI generation, version detection and each version strategy. **All 130 tests use mocked pyodbc connections** — CI does not run against a live SQL Server, so real-database behaviour (ODBC driver quirks, catalog differences across editions) is only exercised when you run the CLI against your own instance. Tests marked `integration` are reserved for live-database checks and are not part of the default run.

CI (`.github/workflows/ci.yml`) runs tests on Ubuntu and Windows across Python 3.10–3.13, plus Ruff and mypy. `publish.yml` builds and publishes to PyPI via trusted publishing when a `v*` tag is pushed.

## Status & limitations

- Version `0.1.1` — early-stage, single-maintainer project. The public API may still change before `1.0`.
- The introspector collects **up to 10 result sets** per procedure via `sp_describe_first_result_set`; procedures with more result sets are truncated at that limit.
- Temporary tables (`#temp`) and dynamic SQL inside procedures cannot be described reliably by `sp_describe_first_result_set`. In that case introspection returns empty result sets (Modern/Azure) or falls back to `sys.columns` (Legacy) instead of raising.
- Column descriptions come from `sys.extended_properties`; unnamed result columns are skipped.
- `singularity docs` introspects each procedure again (one extra connection round-trip per call).

## License

MIT — see [LICENSE](LICENSE).
