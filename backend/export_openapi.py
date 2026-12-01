"""Generate a versioned OpenAPI document for the Hansa Analytics API."""

import json
import os
from pathlib import Path


# Importing the app requires a database URL because the SQLAlchemy engine is
# configured at module load time. No database connection is needed for export.
os.environ.setdefault("NEON_DATABASE_URL", "postgresql://export:export@localhost/export")

from app.main import app


output_path = Path(__file__).with_name("openapi.json")
schema = app.openapi()
schema["servers"] = [
    {
        "url": "https://hansa-analytics-api.onrender.com",
        "description": "Production API",
    },
    {
        "url": "http://127.0.0.1:8000",
        "description": "Local development",
    },
]

output_path.write_text(
    json.dumps(schema, indent=2, ensure_ascii=False) + "\n",
    encoding="utf-8",
)
print(f"Wrote {output_path} ({len(schema.get('paths', {}))} paths)")
