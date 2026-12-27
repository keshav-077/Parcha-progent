#!/usr/bin/env bash
# Copies the AI keys from .env into the AWS secret. They never appear on screen or in a command line. Then run infra/deploy.sh.
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1 AWS_PAGER=""
python - <<'PY'
import json, os, subprocess, tempfile
env = dict(x.strip().split("=", 1) for x in open(".env", encoding="utf-8") if "=" in x and not x.startswith("#"))
new = {k: env[k].strip("\"' ") for k in ("GEMINI_API_KEY", "GROQ_API_KEY", "SARVAM_API_KEY", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET") if env.get(k, "").strip("\"' ")}
aws = ["aws", "secretsmanager"]
old = json.loads(subprocess.run([*aws, "get-secret-value", "--secret-id", "parcha/ai-keys", "--query", "SecretString", "--output", "text"], check=True, capture_output=True, text=True).stdout)
handle, path = tempfile.mkstemp()
try:
    with os.fdopen(handle, "w") as f:
        json.dump(old | new, f)
    subprocess.run([*aws, "put-secret-value", "--secret-id", "parcha/ai-keys", "--secret-string", "file://" + path.replace(os.sep, "/")], check=True, stdout=subprocess.DEVNULL)
finally:
    os.remove(path)
print("Updated:", ", ".join(k for k in new if old.get(k) != new[k]) or "nothing new")
PY
