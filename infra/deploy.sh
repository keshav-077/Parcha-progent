#!/usr/bin/env bash
# Build, push and deploy. Usage: AWS_PROFILE=... AWS_REGION=... infra/deploy.sh   (reads the two AI keys from .env once)
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1 AWS_PAGER=""
tag="Key=Project,Value=parcha"
account=$(aws sts get-caller-identity --query Account --output text)
registry="$account.dkr.ecr.$AWS_REGION.amazonaws.com"

aws ecr describe-repositories --repository-names parcha >/dev/null 2>&1 ||
  aws ecr create-repository --repository-name parcha --image-scanning-configuration scanOnPush=true --image-tag-mutability IMMUTABLE --tags "$tag" >/dev/null
if ! aws secretsmanager describe-secret --secret-id parcha/ai-keys >/dev/null 2>&1; then
  python - <<'P'  # through a private temporary file, so the keys never appear in a command line
import json, os, subprocess, tempfile
env = dict(line.strip().split("=", 1) for line in open(".env", encoding="utf-8") if "=" in line and not line.startswith("#"))
keys = json.dumps({k: env[k].strip("\"'") for k in ("GEMINI_API_KEY", "GROQ_API_KEY")})
handle, path = tempfile.mkstemp()
try:
    with os.fdopen(handle, "w") as f:
        f.write(keys)
    subprocess.run(["aws", "secretsmanager", "create-secret", "--name", "parcha/ai-keys", "--tags", "Key=Project,Value=parcha", "--secret-string", "file://" + path.replace(os.sep, "/")], check=True, stdout=subprocess.DEVNULL)
finally:
    os.remove(path)
P
fi
version="$(git rev-parse --short HEAD)-$(date +%H%M%S)"
if [ -n "${BASE:-}" ]; then  # on top of the image that is live: much less to download and upload
  docker build --platform linux/amd64 --provenance=false -f infra/Dockerfile.update --build-arg BASE="$BASE" -t "$registry/parcha:$version" .
else
  docker build --platform linux/amd64 --provenance=false -t "$registry/parcha:$version" .
fi
# A login file of its own, removed afterwards: the Windows password store cannot hold a token this long.
login=$(mktemp -d); trap 'rm -rf "$login"' EXIT
(umask 077; printf '{"auths":{"%s":{"auth":"%s"}}}' "$registry" "$(printf 'AWS:%s' "$(aws ecr get-login-password)" | base64 | tr -d '\r\n')" >"$login/config.json")
docker --config "$(cygpath -m "$login" 2>/dev/null || echo "$login")" push -q "$registry/parcha:$version"
digest=$(aws ecr describe-images --repository-name parcha --image-ids imageTag="$version" --query 'imageDetails[0].imageDigest' --output text)

names=$(aws secretsmanager get-secret-value --secret-id parcha/ai-keys --query SecretString --output text | grep -o '"[A-Z_]*"' || true)  # only the names
sarvam=$(grep -q SARVAM_API_KEY <<<"$names" && echo yes || echo no)
google=$(grep -q GOOGLE_CLIENT_SECRET <<<"$names" && echo yes || echo no)
aws cloudformation deploy --stack-name parcha --template-file infra/aws.yaml --capabilities CAPABILITY_IAM --tags Project=parcha --no-fail-on-empty-changeset --parameter-overrides \
  Sarvam="$sarvam" Google="$google" Image="$registry/parcha@$digest" \
  AiKeysArn="$(aws secretsmanager describe-secret --secret-id parcha/ai-keys --query ARN --output text)" \
  CloudFrontPrefixList="$(aws ec2 describe-managed-prefix-lists --filters Name=prefix-list-name,Values=com.amazonaws.global.cloudfront.origin-facing --query 'PrefixLists[0].PrefixListId' --output text)"
aws cloudformation describe-stacks --stack-name parcha --query 'Stacks[0].Outputs[?OutputKey==`Link`].OutputValue' --output text
