#!/usr/bin/env bash
set -euo pipefail
exec 3>&1
exec >/dev/null 2>&1
name=${IMAGE_NAME:-moli-cashier}
image=ghcr.io/moliduo/$name
echo 'Authenticate with the registry' >&3
export DOCKER_CONFIG="$RUNNER_TEMP/registry"
printf '%s' "$GH_TOKEN" | docker login ghcr.io -u "$GITHUB_ACTOR" --password-stdin
trap 'docker logout ghcr.io' EXIT

if [[ $1 == bootstrap ]] || ! gh api "orgs/MoliDuo/packages/container/$name" --silent; then
  # Probe with an empty package before any private layer is uploaded.
  printf 'FROM scratch\nLABEL purpose=visibility-check\n' | docker build -t "$image:visibility-check" -
  docker push "$image:visibility-check"
fi

echo 'Require private package visibility' >&3
# A fresh empty probe can reach the registry before the Packages API indexes it.
for attempt in 1 2 3 4 5; do
  if visibility=$(gh api "orgs/MoliDuo/packages/container/$name" --jq .visibility); then
    break
  fi
  sleep "$((attempt * 2))"
done
[[ $visibility == private ]]
if [[ $1 == bootstrap ]]; then exit 0; fi
echo 'Push the tested image' >&3
sha=$(git -C source rev-parse HEAD)
local_image="$name:ci-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
docker tag "$local_image" "$image:$sha"
result=$(docker push "$image:$sha")
digest=$(grep -oE 'digest: sha256:[a-f0-9]{64}' <<<"$result" | tail -1 | cut -d ' ' -f2)
[[ $digest =~ ^sha256:[a-f0-9]{64}$ ]]
docker buildx imagetools inspect "$image@$digest"
echo "digest=$digest" >> "$GITHUB_OUTPUT"
