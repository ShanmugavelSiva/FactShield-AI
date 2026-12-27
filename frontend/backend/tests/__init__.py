"""Tests must never touch a real database or use a real key, whatever is set in the shell."""

import atexit
import os
import shutil
import tempfile

for _name in ("DATABASE_URL", "GEMINI_API_KEY", "FACTSHIELD_ADMIN_KEY", "FACTSHIELD_OLLAMA_TOKEN", "WEB_CONCURRENCY",
              "FACTSHIELD_PRODUCTION"):
    os.environ.pop(_name, None)
os.environ["FACTSHIELD_RAG_DATA"] = tempfile.mkdtemp(prefix="factshield-tests-")
atexit.register(shutil.rmtree, os.environ["FACTSHIELD_RAG_DATA"], ignore_errors=True)
