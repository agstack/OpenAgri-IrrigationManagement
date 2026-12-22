# Irrigation service

:eu: *"This service was created in the context of OpenAgri project (https://horizon-openagri.eu/). OpenAgri has received funding from the EU's Horizon Europe research and innovation programme under Grant Agreement no. 101134083."*

# Description

The OpenAgri Irrigation service provides the calculation of referent evapotranspiration (ETo) as well as the analysis of the soil moisture of parcels/plots of land. These functionalities can be used via the REST APIs, which provide these them in a linked data format (using JSON-LD). This service conforms to the OpenAgri Common Semantic Model (OCSM).

## Roadmap

High-level next steps for the Irrigation Service:

- [x] Integrate with FarmCalendar
- [ ] Database models for time-series soil moisture analysis engine
- [ ] Predictive models

# Prerequisites

<ul>
    <li>git</li>
    <li>docker</li>
    <li>docker-compose</li>
</ul>

Docker version used during development: 27.0.3

Before you start, make sure Docker and Docker Compose are installed on your system.
Later versions of Docker also include now Docker Compose, but it is used as `docker compose` instead of `docker-compose`.

## Service Setup

### Setting up Configurations (.env file)

If you wish to start up this Irrigation Management Service from this repository, you'll need to first copy the `.env.example` file into a new file called `.env`, which will be the source of all configurations for this service, and its database.

In this new `.env` file you should change the configurations of the service to meet your deployment scenario. We strongly suggest changing configurations for the default usernames and passwords of the services used.

#### Logging

| Variable | Default | Description |
|---|---|---|
| `LOG_LEVEL` | `INFO` | Level of the service's log (`DEBUG`, `INFO`, `WARNING`, `ERROR`). At `INFO`, each request is logged once with its method, path, status and duration (no query string, no client address). |

#### Service, Database & GateKeeper Settings

These have no default in the code and must be set (`GATEKEEPER_BASE_URL` and `CORS_ORIGINS` may be left out). The service reads them from its environment; `compose.yaml` passes them in from `.env`.

| Variable | In `.env.example` | Description |
|---|---|---|
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB` | `POSTGRES_PORT=5432` | PostgreSQL connection. With `compose.yaml` they also set up the `postgres:16.3` container, whose hostname is `POSTGRES_HOST`. |
| `JWT_KEY`, `JWT_ALGORITHM` | `JWT_ALGORITHM=HS256` | Key and algorithm for the service's own tokens (used when `USING_GATEKEEPER` is `False`). |
| `ACCESS_TOKEN_EXPIRATION_TIME`, `REFRESH_TOKEN_EXPIRATION_TIME` | `240`, `43200` | Lifetime of those tokens, in minutes. |
| `SERVICE_PORT` | `8005` | Port the service listens on; `compose.yaml` publishes the same port on the host. |
| `CORS_ORIGINS` | `["*"]` | JSON list of the origins allowed to call the API from a browser. |
| `USING_GATEKEEPER` | `True` | `True` when running behind OpenAgri GateKeeper: tokens are checked by GateKeeper and the service registers its APIs there at startup. A crop's Kc (`crop` and `stage`) can only be used with `True`. |
| `GATEKEEPER_BASE_URL`, `GATEKEEPER_USERNAME`, `GATEKEEPER_PASSWORD` | `http://gatekeeper:8001/`, none, none | GateKeeper's address and the account used to register the APIs. Farm Calendar (parcels, crops) and the weather service are reached through GateKeeper's proxy at this address. |
| `SERVICE_NAME` | `irrigation` | Name registered in GateKeeper, which reaches the service at `http://SERVICE_NAME:SERVICE_PORT/`. |
| `OPEN_METEO_HISTORICAL_URL` | `https://historical-forecast-api.open-meteo.com/v1/forecast` | Open-Meteo's history API, for the ETo of past days (`GET /api/v1/eto/fetch-and-store-eto/`). |
| `OPEN_METEO_FORECAST_URL` | `https://api.open-meteo.com/v1/forecast` | Open-Meteo's forecast API, for the weather the nightly job calculates each location's ETo from. |
| `OPENTOPODATA_URL` | `https://api.opentopodata.org/v1/eudem25m` | The OpenTopoData data set that confirms a new location is in Europe (an elevation in EU-DEM 25 m). |
| `TAG`, `DOCKER_REGISTRY`, `SOURCE_REPO` | `latest`, `openagri-eu` | Used by `compose.yaml` only: the image is `ghcr.io/${DOCKER_REGISTRY}/openagri-irrigationmanagement:${TAG}`. |

#### Rain & Irrigation Settings

| Variable | Default | Description |
|---|---|---|
| `RAIN_THRESHOLD_MM` | `5` | Minimum total rain (mm) for a single event to qualify for field capacity calculation. Calibrated against tipping-bucket sensor data where maximum decoded event totals are 8–17 mm. |
| `LOW_DOSE_THRESHOLD_MM` | `5` | Daily rain totals below this value are classified as low-dose irrigation events. |
| `HIGH_DOSE_THRESHOLD_MM` | `5` | Daily rain totals at or above this value are classified as high-dose irrigation events. Combined with SM-response detection (see below) to catch gauge-missed events. Note that `.env.example` sets `15.0`, which replaces this default when copied. |
| `RAIN_ZERO_TOLERANCE` | `0.1` | Rain readings at or below this value (mm) are treated as zero / no rain. |

#### Field Capacity Settings

| Variable | Default | Description |
|---|---|---|
| `FIELD_CAPACITY_WINDOW_HOURS` | `24` | Hours after the end of a qualifying rain event in which the peak soil moisture reading is recorded as a field capacity candidate. |

#### Stress & Wilting Point Settings

| Variable | Default | Description |
|---|---|---|
| `STRESS_THRESHOLD_FRACTION` | `0.5` | Without a soil type: fraction of field capacity below which soil moisture is flagged as a stress condition. Auto-tuned per dataset using the 5th percentile of historical moisture; the tuned value is used whenever field capacity is known, so at present this setting does not change the analysis. |
| `SOIL_TYPE_DEPLETION_FRACTION` | `0.5` | With a soil type: the share of the water between field capacity and wilting point that plants use before stress sets in (FAO-56's depletion fraction *p*; 0.5 is commonly used for many crops). The stress level is field capacity − *p* × (field capacity − wilting point). |

#### Soil Moisture Response Detection Settings

| Variable | Default | Description |
|---|---|---|
| `SM_IRRIGATION_JUMP_PCT` | `3.0` | Minimum day-over-day rise in weighted soil moisture (percentage points) required to flag a gauge-missed irrigation event via SM-response detection. Calibrated across 6 sensor datasets: confirmed missed events show rises of 3.2–10.3 %, while noise stays below 2.5 %. |
| `SM_GAUGE_BLACKOUT_DAYS` | `2` | Number of days following a rain gauge high-dose event during which SM-response detection is suppressed. Prevents double-counting the next-day sensor response to rainfall as a separate irrigation event. |

#### Sensor Weights

| Variable | Description |
|---|---|
| `GLOBAL_WEIGHTS` | Dictionary mapping soil depth (cm) to its contribution weight in the weighted moisture average; default `{10: 0.15, 20: 0.20, 30: 0.20, 40: 0.15, 50: 0.15, 60: 0.15}`. They can also be changed while the service runs with `POST /api/v1/dataset/weights/` (all six depths, summing to 1; kept in memory until the service restarts) and read with `GET /api/v1/dataset/weights/`. Weights are automatically re-normalized to whichever depths actually have sensor data, so partial sensor coverage (e.g. only 10 cm and 30 cm installed) is handled correctly. |

# Installation

There are two ways to install this service, via docker (preferred) or directly from source.

<h3> Deploying from source </h3>

When deploying from source, use python 3.12 (the version of the service's image). Also, you should use a [venv](https://peps.python.org/pep-0405/) when doing this.

A list of libraries that are required for this service is present in the "requirements.txt" file. This service uses FastAPI as a web framework to serve APIs, alembic for database migrations and sqlalchemy for database ORM mapping. Install them with `pip install -r requirements.txt -c requirements-lock.txt`; `requirements-lock.txt` pins every installed package to the versions of the working image.

The service reads its settings from the environment, not from the `.env` file itself, so they must be set there. Then, from the repository root, `./entrypoint.sh <port>` runs the database migrations (`alembic upgrade head`) and starts the service with uvicorn. Note that it writes the database settings into `alembic.ini` in place.

<h3> Deploying via docker </h3>

After installing <code>docker compose</code> you can run the following commands to run the application:

```
docker compose build
docker compose up
```

This starts PostgreSQL and the service, which runs the database migrations first and then listens on `SERVICE_PORT` (8005 in `.env.example`). `compose.yaml` names the image `ghcr.io/${DOCKER_REGISTRY}/openagri-irrigationmanagement:${TAG}`, the name under which the repository's GitHub workflow publishes it from `main`.

<h3> Running the tests </h3>

The tests are in `app/tests` and need no database or other service. From the repository root, with the requirements installed (for example inside the service's image), run:

```
python -m pytest app/tests
```

`ruff check .` checks the code with the rules in `ruff.toml`. GitHub runs both on every push and pull request (`.github/workflows/tests.yml`).

# A List of APIs

A running service shows the full, current list of APIs at `/docs` (Swagger UI; the specification is at `/api/v1/openapi.json`).

For a more detailed view of the APIs, checkout [API.md](API.md). A running service also lists its own APIs at `/docs` (OpenAPI schema at `/api/v1/openapi.json`).

# Quick Start Guide

## Evapotranspiration (ETo) Workflow

- **Register your location**: Use `POST /api/v1/location/parcel-wkt/` to register a parcel from its boundary in WKT, each point longitude first. The boundary must be a valid `POLYGON` or `MULTIPOLYGON` on the globe (422 otherwise) and lie in continental Europe. Every day at 22:07 (server time) the service fetches the weather for each registered location from Open-Meteo and stores that day's ETo; a location for which Open-Meteo is busy or doesn't answer is asked again twice, 10 seconds apart.

- **Retrieve ETo Calculations**: Call `GET /api/v1/eto/get-calculations/{location_id}/from/{from_date}/to/{to_date}/` to get the stored ETo calculations for your registered location in that period. `GET /api/v1/eto/calculate-gk/` (`parcel_id` of a Farm Calendar parcel, `from_date`, `to_date`) and `GET /api/v1/eto/calculate-coordinates/` (`latitude`, `longitude`, `from_date`, `to_date`) get ETo from the weather service instead, for at most 366 days up to today.

- **Crop water need**: Add `crop` (the UUID of a crop in Farm Calendar) and `stage` (`KC_INIT`, `KC_MID` or `KC_END`) to multiply ETo by that crop's Kc for the stage, read from Farm Calendar. This needs `USING_GATEKEEPER=True`. If Farm Calendar can't be reached the answer is 503; a crop that doesn't exist, or has no Kc for the stage, gets 404.

[Here](scripts/eto.md) you can find more documentation about evapotranspiration analysis as well as working examples under `scripts/` directory.

## Soil Moisture Analysis

- **Upload Dataset**: Use `POST /api/v1/dataset/` to upload your soil moisture data: a JSON list of readings, each with `dataset_id` (the dataset's name), `date`, `soil_moisture_10` … `soil_moisture_60`, `rain`, `temperature` and `humidity`. Every value is required: soil moisture and humidity 0–100 %, rain 0 or more, temperature −90 to 70 °C. A name has 1 to 64 letters, digits, spaces, `_` or `-`, and can't be `weights`, `soil-types` or `soil-moisture`. If a dataset with that name already exists the upload gets 409 and nothing is saved; add `?append=true` to add the readings to it on purpose. A time with an offset is stored converted to UTC.

- **Manage Your Data**: Use `GET /api/v1/dataset/` to list the names of all datasets. To fetch full dataset use `GET /api/v1/dataset/{dataset_id}/`, and for removing it use `DELETE /api/v1/dataset/{dataset_id}/`. Datasets and locations are shared by every account of the installation for reading; deleting one, or adding readings to a dataset, is for the account that uploaded it or a platform admin (403 otherwise). Data from before this was kept has no owner and stays open to every account, as it was. The depth weights (`POST /api/v1/dataset/weights/`) are one setting for the whole installation, not per account.

- **Generate Analysis**: Call `GET /api/v1/dataset/{dataset_id}/analysis/` to get detailed soil moisture analysis from your uploaded dataset.

  Add `?soil={soil_type_id}` (an id from `GET /api/v1/dataset/soil-types/`) to base the thresholds on that soil type. Field capacity is still measured from the readings whenever they hold a large enough rain event, so the thresholds stay on the sensors' own scale; the wilting point keeps the soil type's ratio to field capacity, and the stress level follows `SOIL_TYPE_DEPLETION_FRACTION`. Without a measurable field capacity, the soil type's values are used as they are. The response's `field_capacity_measured` and `soil_type_used` say which happened. The built-in soil types hold field capacity and wilting point as shares of the soil volume; the texture classes use the averages of Rawls, Brakensiek and Saxton (1982).

- **Soil Types**: The built-in soil types are added at startup when missing. Add, change or remove soil types with `POST /api/v1/dataset/soil-types/`, `PUT` and `DELETE /api/v1/dataset/soil-types/{soil_type_id}/`. Field capacity and wilting point are shares of the soil volume (between 0 and 1), the wilting point lower than the field capacity (422 otherwise); a name already in use gets 409.

[Here](scripts/soil_analysis.md) you can find more documentation about soil analysis as well as working examples under `scripts/` directory.

### Supported Dataset Formats

The soil moisture analysis engine accepts datasets with the following column naming conventions — all are handled automatically:

| Format | Example column names |
|---|---|
| Snake case with depth | `soil_moisture_10`, `soil_moisture_30` |
| Numbered sensor index | `soil_moisture1_percent`, `soil_moisture2_percent` |
| Titled with units | `Soil Moisture 10cm (%)` |
| CamelCase | `soilMoisture10` |

Uploads through `POST /api/v1/dataset/` use only the names `soil_moisture_10` … `soil_moisture_60` and `rain`, which are what the analysis receives; `scripts/soil_analysis.py` maps CSV headers such as `Soil Moisture 10cm (%)` to them. Every reading needs all six depths, so a depth without a sensor is sent as `0`, which counts as missing (see below). Missing depth columns (all-zero or all-null) are automatically excluded from all calculations.

### How the Analysis Works

#### Rain Sensor Decoding

This service is designed to work with tipping-bucket rain sensors that broadcast their cumulative counter value at each polling interval (typically every 30 minutes). The analysis engine automatically detects this pattern and decodes the raw data into per-interval increments before any calculation. Without this step, daily rain totals would be overcounted by 2–50×.

If a dataset uses true per-interval rain readings instead (each value is a fresh measurement), the engine detects this automatically and skips decoding.

#### Field Capacity

Field capacity is calculated by finding qualifying rain events (total ≥ `RAIN_THRESHOLD_MM`) and recording the peak soil moisture reached within `FIELD_CAPACITY_WINDOW_HOURS` after each event. The median of all candidate peaks per depth is used (robust to sensor spike artifacts), then combined into a single value using depth-weighted averaging.

#### Wilting Point & Stress Level

Without a soil type (see `?soil=` above), both are derived automatically from the field capacity and the historical distribution of weighted soil moisture in the dataset. The wilting point is anchored at the 1st percentile of observed moisture; the stress threshold is placed above the wilting point using the 5th percentile, ensuring there is always a meaningful gap between the two.

#### Irrigation Event Detection

High-dose irrigation events are detected using two complementary signals:

1. **Rain gauge**: days where decoded daily rain totals ≥ `HIGH_DOSE_THRESHOLD_MM`.
2. **Soil moisture response**: days where the weighted daily SM rises ≥ `SM_IRRIGATION_JUMP_PCT` percentage points and no gauge event occurred within the preceding `SM_GAUGE_BLACKOUT_DAYS` days. This captures drip lines, subsurface emitters, and pivot irrigators that wet the soil sensors without triggering the rain gauge.

The two sources are merged and deduplicated by date.

#### Partial Sensor Coverage

Datasets with fewer than 6 depth sensors are handled transparently. The `GLOBAL_WEIGHTS` are re-normalized to the depths that have real data, so a dataset with only 10 cm and 30 cm sensors produces the same quality of output as a fully-equipped one — the effective weight split simply reflects the available sensors.

#### Missing Depth Sentinel Values

When a sensor depth is not installed, some data pipelines serialize the missing value as `0` rather than `null`. Because 0 % soil moisture is physically impossible for real soil, the engine treats any soil moisture reading of exactly `0.0` as missing data (`NaN`) before performing any calculation.

# Contribution

We welcome first-time contributions!

See our [Contributing Guide](CONTRIBUTING.md). Please report security problems privately, as described in [SECURITY.md](SECURITY.md), and follow the [code of conduct](CODE_OF_CONDUCT.md).

You can also open an issue to discuss ideas.

Irrigation Management Service is part of OpenAgri project. Your contribution helps farmers and researchers.

<a href="https://github.com/agstack/OpenAgri-IrrigationManagement/graphs/contributors">
    <img src="https://avatars.githubusercontent.com/u/19305816?v=4&s=80" width="60px;" alt="@prske's Avatar"/><img src="https://avatars.githubusercontent.com/u/173052838?v=4&s=80" width="60px;" alt="@vlf-stefan-drobic's Avatar"/><img src="https://avatars.githubusercontent.com/u/1727181?v=4&s=80" width="60px;" alt="@fedjo's Avatar"/></a>

# License

This project code is licensed under the Apache License 2.0, see the [LICENSE](LICENSE) file for more details.
Please note that each service may have different licenses, which can be found their specific source code repository.