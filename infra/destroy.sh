#!/usr/bin/env bash
# Remove everything deploy.sh made, with the database and all visits in it. Usage: AWS_PROFILE=... AWS_REGION=... infra/destroy.sh
set -euo pipefail
export MSYS_NO_PATHCONV=1 AWS_PAGER=""
read -r -p "This deletes the Parcha site and every visit on it. Type 'delete parcha' to go on: " answer
[ "$answer" = "delete parcha" ] || { echo "Nothing was deleted."; exit 1; }
aws cloudformation delete-stack --stack-name parcha
aws cloudformation wait stack-delete-complete --stack-name parcha
aws ecr delete-repository --repository-name parcha --force >/dev/null
aws secretsmanager delete-secret --secret-id parcha/ai-keys --force-delete-without-recovery >/dev/null
echo "Everything is gone."
