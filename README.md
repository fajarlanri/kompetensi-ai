# KOMPETENSI.AI V5 — HCDP Planner

V5 menggabungkan:
- Renstra/LKjIP analysis
- Peta Jabatan
- data quality alerts
- evidence traceability
- exactly 8 competency priorities
- target jabatan
- urgency-driven 5-year HCDP planning
- recommended year/month
- participant estimates
- batch/capacity planning
- development mode
- CSV/JSON/HTML export

Deployment target: Render Web Service.
Build: `pip install -r requirements.txt`
Start: `uvicorn app:app --host 0.0.0.0 --port $PORT`

Set secrets in Render:
- OPENAI_API_KEY
- OPENAI_MODEL

The participant and schedule numbers are planning estimates, not factual employee counts, unless derived from an uploaded Peta Jabatan. For production, add authentication, database, audit trail, encrypted storage, retention policy, OCR, and individual competency assessment.
