#!/usr/bin/env bash
set -Eeuo pipefail

cd "$(dirname "$0")"

if [[ ! -f .env ]]; then
  echo "Missing backend/.env. Configure production settings before updating." >&2
  exit 2
fi

# Read only the public deployment hostname and image tag. Never source the .env
# file as shell code, because it contains credentials and is not a shell script.
VOSI_DOMAIN="$(python -c 'import os; from dotenv import dotenv_values; print(os.environ.get("VOSI_DOMAIN") or dotenv_values(".env").get("VOSI_DOMAIN", ""))')"
VOSI_API_IMAGE="$(python -c 'import os; from dotenv import dotenv_values; print(os.environ.get("VOSI_API_IMAGE") or dotenv_values(".env").get("VOSI_API_IMAGE", ""))')"
export VOSI_DOMAIN VOSI_API_IMAGE

python validate_production_config.py
docker compose config --quiet

container_id="$(docker compose ps -q api)"
if [[ -z "$container_id" ]]; then
  echo "No running API container found. Use the first-deployment instructions instead." >&2
  exit 2
fi

previous_image="$(docker inspect --format '{{.Config.Image}}' "$container_id")"
if [[ -z "$previous_image" || "$previous_image" == "$VOSI_API_IMAGE" ]]; then
  echo "VOSI_API_IMAGE must be a new release tag different from the running image." >&2
  exit 2
fi

echo "Building API release image: $VOSI_API_IMAGE"
docker compose build api

mkdir -p backups
echo "Pausing API writes for a cross-database consistent pre-update backup."
api_stopped=0
resume_api_after_backup() {
  if [[ "$api_stopped" == "1" ]]; then
    docker compose start api || echo "WARNING: the previous API container could not be restarted automatically." >&2
  fi
}
trap resume_api_after_backup EXIT

docker compose stop api
api_stopped=1
echo "Creating a pre-update backup using the newly built backup utility."
docker compose --profile backup run --rm backup

latest_backup="$(find backups -maxdepth 1 -type f -name 'vosi-backup-*.tar.gz' -printf '%T@ %p\n' | sort -nr | head -n 1 | cut -d' ' -f2-)"
if [[ -z "$latest_backup" ]]; then
  echo "No backup archive was created; update aborted." >&2
  exit 1
fi
docker compose --profile backup run --rm --entrypoint python backup verify_backup_vosi.py "/backups/$(basename "$latest_backup")"

docker compose start api
api_stopped=0
trap - EXIT

rollback_api() {
  echo "Rolling back API to the previous image: $previous_image" >&2
  if ! VOSI_API_IMAGE="$previous_image" docker compose up -d --no-deps --no-build api; then
    echo "Rollback container recreation failed. Keep traffic disabled and restore the verified backup: $latest_backup" >&2
    return 1
  fi
  for attempt in $(seq 1 30); do
    if curl --fail --silent --show-error --max-time 5 "https://$VOSI_DOMAIN/health/ready" >/dev/null; then
      echo "Previous API image is healthy again. Verified backup retained at: $latest_backup" >&2
      echo "If the new release performed an incompatible migration, restore the verified backup manually." >&2
      return 0
    fi
    sleep 5
  done
  echo "Rollback image did not become ready. Keep traffic disabled and follow the documented restore procedure." >&2
  echo "Verified backup retained at: $latest_backup" >&2
  return 1
}

echo "Switching API container to the new release."
if ! docker compose up -d --no-deps --no-build api; then
  echo "New API container recreation failed; attempting rollback." >&2
  rollback_api || true
  exit 1
fi

for attempt in $(seq 1 30); do
  if curl --fail --silent --show-error --max-time 5 "https://$VOSI_DOMAIN/health/ready" >/dev/null; then
    echo "API release is healthy. Previous image remains available for rollback: $previous_image"
    exit 0
  fi
  sleep 5
done

echo "New API release did not become ready." >&2
rollback_api || true
exit 1