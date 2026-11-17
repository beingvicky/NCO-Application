# NCO Occupation Search

A Flask web application for searching India's National Classification of Occupations dataset and saving selected occupations for an administrator to review.

## Features

- Search 5,408 occupation titles from `occupations_clean.csv`.
- Use keyword search with the base installation, or optional semantic search with Sentence Transformers.
- Save selections to a local CSV file and review or remove them in the admin dashboard.
- Switch between English and Hindi UI labels and use browser speech recognition where supported.
- Run the base app without a database, mail server, or network connection after dependencies are installed.

## Run locally

Python 3.10 or newer is recommended.

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
python app.py
```

Open `http://127.0.0.1:5000`. The first visit to the search page uses keyword matching by default. To enable semantic search, install `requirements-ml.txt`; the `all-MiniLM-L6-v2` model is downloaded the first time a semantic search is used. If the model cannot load, search continues with keyword matching.

## Configuration

Set these values in `.env` before starting the app:

- `SECRET_KEY`: a long random value used to sign Flask sessions.
- `ADMIN_CREDENTIALS`: a JSON object mapping admin IDs to `password` and optional `display` values. For example: `{"admin-id":{"password":"","display":"Administrator"}}`.
- `HOST` and `PORT`: optional server bind address and port (defaults: `127.0.0.1` and `5000`).
- `FLASK_DEBUG`: set to `true` only for local development.
- `SESSION_COOKIE_SECURE`: set to `true` when serving over HTTPS.
- `OCCUPATIONS_CSV` and `SUBMISSIONS_CSV`: optional dataset and submissions file paths.

The user form collects a name and age to associate with saved selections; it does not create or authenticate user accounts. Admin accounts are disabled until configured. Do not commit `.env` or real credentials.

## Data and auxiliary scripts

`occupations_clean.csv` must contain `Code` and `Job Title` columns. An `embeddings` column is used by semantic search when available. Saved records go to `resubmission.csv` by default. The scripts `clean_csv.py`, `generate_embeddings.py`, and `indexer.py` are optional data preparation tools and may require additional packages beyond the web application requirements.

`test_mail.py` is an optional SMTP diagnostic. It requires `MAIL_USERNAME` and `MAIL_PASSWORD` in `.env` and only checks authentication; it does not send email.
