# Open-source software used

## Libraries

| Library | Version | Used for | License |
|---|---|---|---|
| FastAPI | 0.115 | HTTP APIs (CDMS, Vietful emulator) | MIT |
| Uvicorn | 0.32 | ASGI server | BSD-3-Clause |
| Pydantic | 2.x | request validation, config models | MIT |
| python-multipart | 0.0.x | multipart parsing for Excel upload / OAuth form | Apache-2.0 |
| psycopg / psycopg_pool | 3.2 | PostgreSQL driver, async connection pool | LGPL-3.0 |
| APScheduler | 3.10 | scheduled polling and Excel-job resume | MIT |
| httpx | 0.27 | HTTP client (Vietful client, emulating clients, webhook push) | BSD-3-Clause |
| tenacity | 9.x | retry with exponential backoff + jitter | Apache-2.0 |
| openpyxl | 3.1 | reading / writing .xlsx | MIT |
| PyYAML | 6.x | `config.yaml` | MIT |
| Faker | 33.x | fake product data | MIT |
| pytest | 8.x | tests | MIT |

Versions are pinned to a minor series in `*/requirements.txt`.

## Runtime / infrastructure

| Software | Used for | License |
|---|---|---|
| PostgreSQL 16 (`postgres:16` image) | Change Database | PostgreSQL License |
| Python 3.12 (`python:3.12-slim` image) | all services and clients | PSF License |
| Docker / Docker Compose | containerized single-machine deployment | Apache-2.0 |

## Code

The services, clients, tests and harnesses in this repository were written for this
assignment; no third-party source code was copied into it. The emulator's API shape follows
the public Vietful OpenAPI spec (`docs/vietful-openapi.json`). The failure and load harnesses
use only the Python standard library on the host.
