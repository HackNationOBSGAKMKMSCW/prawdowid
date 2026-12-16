# Sprawdź.To (Prawdowid)

**Sprawdź.To** is a Polish-language prototype that helps people assess claims, find supporting evidence, and spot potential manipulation in text and online articles.

<h2 style="text-align:center">Check the <a href="https://prawdowid.vercel.app/">DEMO</a></h2>

> Built by team Interpoland during **HackNation 2026** for the **Prawdowid** challenge set by the **Ministry of Foreign Affairs of the Republic of Poland**. Teams had **24 hours** to build a prototype.

## The challenge

**Fact or manipulation? Build a tool that helps people tell the difference.**

In an age of information overload, it is increasingly difficult to determine which content can be trusted. Use artificial intelligence and modern technologies to build a prototype that helps users verify information, find reliable sources, and make informed judgments about the content they encounter.

Read the [original challenge brief (PDF)](https://mudnibfuppwadjkynscc.supabase.co/storage/v1/object/public/task-files/057d36b5-cb92-4062-9393-983cb8a96088/files/e873214a-a757-41a2-bbd7-998fb6994784.pdf).

## What it does

- **Checks text and links.** Paste a message or an article URL to extract its claims and look for relevant evidence.
- **Shows evidence-backed claim verdicts.** Each claim is assessed separately and is accompanied by an explanation and source excerpts. When evidence is insufficient or sources disagree, the system is designed to communicate uncertainty rather than invent certainty.
- **Analyzes possible manipulation.** Highlights patterns such as emotional language, fear appeals, conspiracy framing, false urgency, missing sources, exaggeration, and cherry-picking.
- **Checks dates and context.** Extracts relevant dates and reports potential inconsistencies with available sources.
- **Searches multiple kinds of sources.** Integrates fact-checking results, trusted publishers, public data, and legal or legislative sources. It can also check claims against the EUvsDisinfo database when configured.
- **Offers a WhatsApp-style simulator.** Try the same verification flow in a browser-based chat interface.
- **Includes an administration panel.** Authorized administrators can review activity, manage trusted sources, and inspect operational alerts and logs.
- **Supports accessibility.** Includes read-aloud features and high-contrast preferences.

The language model helps interpret text; it is **not treated as a source of truth**. Verdicts are grounded in retrieved evidence and may be inconclusive. This is a hackathon prototype, not a substitute for professional fact-checking.

### Privacy and responsible use

Checks are sent to the application backend and to the configured model and evidence providers. The admin monitoring journal may retain submitted text and extracted claims, and the check endpoint places the input in a URL that infrastructure such as proxies may log. Do not submit confidential or sensitive personal information. Review the data-handling terms of any model provider you configure.

## Architecture

The diagram below is an English adaptation of the architecture in [`docs/architektura.html`](docs/architektura.html).

![architecture](docs/architecture.png)

The website, WhatsApp simulator, and admin panel use one FastAPI backend. A check extracts claims, gathers evidence from public APIs and trusted websites, retrieves relevant articles, and then runs the message analysis and claim-verdict stages independently. EUvsDisinfo matching starts as soon as claims are available.

## Technology

| Area               | Technologies                                                                                                    |
| ------------------ | --------------------------------------------------------------------------------------------------------------- |
| Backend and API    | Python 3.14, FastAPI, Uvicorn, Pydantic, HTTPX                                                                  |
| Language models    | OpenAI-compatible API endpoints, accessed with the `openai` Python client                                       |
| Analysis           | Custom verification pipeline, dateparser, RapidFuzz, BM25 ranking                                               |
| Article extraction | Trafilatura and lxml                                                                                            |
| Database           | PostgreSQL                                                                                                      |
| Frontend           | React 19, TypeScript, Vite 8                                                                                    |
| Evidence providers | Google Fact Check Tools, EUR-Lex, Sejm / ELI, dane.gov.pl, trusted publisher websites, optional EUvsDisinfo MCP |
| Deployment         | Vercel configuration is included; the API is served as a Python function                                        |

## Getting started

### Requirements

- Python **3.14** (Python 3.13 is also supported by the local setup instructions)
- Node.js **22 LTS**, or **20.19+**
- PostgreSQL
- API credentials for an OpenAI-compatible language model and Google Fact Check Tools
- Internet access from the backend to the configured model and evidence providers

### 1. Install dependencies

Run these commands from the repository root:

```bash
python -m venv .venv
```

Activate the virtual environment and install Python dependencies:

```bash
# macOS / Linux
source .venv/bin/activate

# Windows PowerShell
.\.venv\Scripts\Activate.ps1
```

```bash
python -m pip install -r requirements.txt
python -m pip install -r requirements-dev.txt
npm --prefix frontend install
npm --prefix admin_panel/frontend install
```

### 2. Configure environment variables

Copy `.env.example` to `.env` in the repository root, then set at least:

```dotenv
DATABASE_URL=postgresql://USER:PASSWORD@localhost:5432/prawdowid
DATABASE_SSL_MODE=disable
FREELLM_API_KEY=your-model-provider-api-key
FREELLM_BASE_URL=https://api.openai.com/v1
FREELLM_MODEL=your-model-name
GOOGLE_FACT_CHECK_API_KEY=your-google-fact-check-api-key
ADMIN_USER_SALT=replace-with-a-long-random-value
```

`FREELLM_BASE_URL` must point to an endpoint compatible with the OpenAI API. Keep real credentials in your local `.env` or deployment secret manager. The example values in `.env.example` are templates, not working credentials.

The current application reads the model configuration on the backend from `FREELLM_API_KEY`, `FREELLM_BASE_URL`, and `FREELLM_MODEL`. `EUvsDisinfo_API_KEY` is optional and enables matching against the EUvsDisinfo database. Article extraction uses the local extractor by default; Diffbot is optional.

Create a PostgreSQL database named `prawdowid` (or update `DATABASE_URL` to use another database).

### 3. Initialize the database

From the repository root:

```bash
cd backend
../.venv/bin/python -m database migrate
../.venv/bin/python -m database seed-sources
../.venv/bin/python -m database create-user --email admin@example.com --name "Local Admin" --role admin
cd ..
```

On Windows PowerShell, use:

```powershell
Push-Location backend
..\.venv\Scripts\python -m database migrate
..\.venv\Scripts\python -m database seed-sources
..\.venv\Scripts\python -m database create-user --email admin@example.com --name "Local Admin" --role admin
Pop-Location
```

The `create-user` command prompts for a password without displaying it.

### 4. Start the backend

In a terminal at the repository root:

```bash
PYTHONPATH=backend:analysis:analysis/src .venv/bin/uvicorn server:app --reload --port 8000
```

Windows PowerShell:

```powershell
$env:PYTHONPATH = "backend;analysis;analysis/src"
.\.venv\Scripts\uvicorn server:app --reload --port 8000
```

Check that `http://127.0.0.1:8000/api/health` responds successfully before starting the frontends.

### 5. Start the website and admin panel

In separate terminals:

```bash
npm --prefix frontend run dev:live
npm --prefix admin_panel/frontend run dev
```

Open:

- Website and WhatsApp simulator: <http://localhost:5173>
- Admin panel: <http://localhost:5175>
- API health check: <http://127.0.0.1:8000/api/health>

The website's plain `npm run dev` command uses mock data and does **not** call the backend. Use `npm run dev:live` to run actual checks. Sign in to the local admin panel with the account created in step 3.

## API documentation

FastAPI generates interactive API documentation automatically when the backend is running:

- **Swagger UI:** <http://127.0.0.1:8000/docs>
- **ReDoc:** <http://127.0.0.1:8000/redoc>
- **OpenAPI schema:** <http://127.0.0.1:8000/openapi.json>

The main browser endpoint is `GET /api/check?text=...`. It accepts plain text or a single URL. The API also provides health checks, trusted-source routes, feedback reporting, admin routes, and WhatsApp simulator routes. See [`backend/API.md`](backend/API.md) for request and response examples.

## Repository structure

| Path                    | Contents                                                                                              |
| ----------------------- | ----------------------------------------------------------------------------------------------------- |
| `backend/`              | FastAPI application, verification pipeline, API routes, database access, admin API, and backend tests |
| `analysis/`             | Claim-verdict package, manipulation and date analysis, and related tests                              |
| `frontend/`             | Public React application, accessibility features, and WhatsApp simulator UI                           |
| `admin_panel/frontend/` | React administration panel                                                                            |
| `whatsapp_sim/backend/` | WhatsApp-compatible webhook adapter and its tests                                                     |
| `api/`                  | Vercel entry point for the FastAPI application                                                        |
| `docs/`                 | Project documentation and architecture diagram source                                                 |
| `deploy/`               | Deployment guides and configuration                                                                   |
| `requirements*.txt`     | Python runtime and development dependencies                                                           |
| `vercel.json`           | Vercel build, routing, and function configuration                                                     |

## Running tests

The default pytest configuration runs backend and analysis tests while excluding tests marked `live`:

```bash
python -m pytest
```

Frontend production builds:

```bash
npm --prefix frontend run build
npm --prefix admin_panel/frontend run build
```

## Demo access

The demo admin password is intentionally not published in this repository. For access to the hosted demo panel, obtain the current demo credentials from the project maintainers.

## Contributors

- [@oskarbozek](https://github.com/oskarbozek)
- [@AnaKr77](https://github.com/AnaKr77)
- [@glakszymon](https://github.com/glakszymon)
- [@Rajnet1](https://github.com/Rajnet1)
- [@Nisser111](https://github.com/Nisser111)

---

This project was created for the HackNation 2026 hackathon. Features, integrations, and availability may change as the prototype evolves.
