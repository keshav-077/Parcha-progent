#!/usr/bin/env bash
# "Continue with Google": infra/google.sh client_secret_....json   (the file from Google Cloud, Clients, Download JSON)
# Puts the two values into .env and, with AWS_PROFILE and AWS_REGION set, into the AWS secret. Then run infra/deploy.sh.
set -euo pipefail
file=$(realpath "$1"); cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1 AWS_PAGER=""
python - "$(cygpath -m "$file" 2>/dev/null || echo "$file")" <<'PY'  # values never appear on screen or in a command line
import json, os, subprocess, sys, tempfile
web = json.load(open(sys.argv[1], encoding="utf-8"))["web"]
new = {"GOOGLE_CLIENT_ID": web["client_id"], "GOOGLE_CLIENT_SECRET": web["client_secret"]}
print("Return addresses allowed by Google:", *web.get("redirect_uris", ["none"]), sep="\n  ")
lines = [x for x in open(".env", encoding="utf-8").read().splitlines() if x.split("=")[0] not in new]
open(".env", "w", encoding="utf-8", newline="\n").write("\n".join([*lines, *(f"{k}={v}" for k, v in new.items())]) + "\n")
if os.environ.get("AWS_PROFILE"):
    aws = ["aws", "secretsmanager"]
    old = json.loads(subprocess.run([*aws, "get-secret-value", "--secret-id", "parcha/ai-keys", "--query", "SecretString", "--output", "text"], check=True, capture_output=True, text=True).stdout)
    handle, path = tempfile.mkstemp()
    try:
        with os.fdopen(handle, "w") as f:
            json.dump(old | new, f)
        subprocess.run([*aws, "put-secret-value", "--secret-id", "parcha/ai-keys", "--secret-string", "file://" + path.replace(os.sep, "/")], check=True, stdout=subprocess.DEVNULL)
    finally:
        os.remove(path)
print("Saved.")
PY
