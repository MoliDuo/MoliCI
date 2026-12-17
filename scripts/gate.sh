#!/usr/bin/env bash
set -euo pipefail
# Only the fixed stage names go to Actions. Private output stays on the ephemeral VM.
exec 3>&1
exec >/dev/null 2>&1
stage() { printf '%s\n' "$1" >&3; }
unset GITHUB_STEP_SUMMARY GITHUB_OUTPUT GITHUB_PATH GITHUB_ENV
cd source
stage 'Scan history'
if [[ $RUNNER_OS == macOS ]]; then
  case $(uname -m) in
    arm64) arch=arm64; checksum=b40ab0ae55c505963e365f271a8d3846efbc170aa17f2607f13df610a9aeb6a5 ;;
    x86_64) arch=x64; checksum=dfe101a4db2255fc85120ac7f3d25e4342c3c20cf749f2c20a18081af1952709 ;;
    *) exit 1 ;;
  esac
  curl -fsSL --retry 3 -o "$RUNNER_TEMP/scan.tgz" "https://github.com/gitleaks/gitleaks/releases/download/v8.30.1/gitleaks_8.30.1_darwin_$arch.tar.gz"
  echo "$checksum  $RUNNER_TEMP/scan.tgz" | shasum -a 256 -c -
  tar -C "$RUNNER_TEMP" -xzf "$RUNNER_TEMP/scan.tgz" gitleaks
  "$RUNNER_TEMP/gitleaks" git . --redact --no-banner
else
  docker run --rm -v "$PWD:/repo:ro" ghcr.io/gitleaks/gitleaks:v8.30.1 git /repo --redact --no-banner
fi
stage 'Check changelog'
if [[ -f changelog.json || $IMAGE_NAME == moli-cashier ]]; then python3 ../scripts/changelog.py; fi
case "$IMAGE_NAME" in
  moli-mac|moli-switch)
    export SIGN_IDENTITY=- UNIVERSAL=0
    stage 'Run Swift checks'
    Scripts/check.sh
    stage 'Package and verify without release credentials'
    Scripts/package-release.sh
    Scripts/verify-package.sh
    exit 0 ;;
  cashier-helper)
    stage 'Check Android release tools'
    python3 scripts/test_release.py
    stage 'Install Android SDK'
    export ANDROID_HOME="$RUNNER_TEMP/android-sdk" ANDROID_SDK_ROOT="$RUNNER_TEMP/android-sdk"
    scripts/install-android-sdk.sh
    stage 'Test, lint and assemble Android'
    log="$RUNNER_TEMP/android-build.log"
    for attempt in 1 2 3; do
      if ./gradlew --stacktrace testDebugUnitTest lintDebug assembleRelease >"$log" 2>&1; then
        exit 0
      fi
      if grep -Eqi 'Could not (resolve|GET|HEAD|download)|timed out|HTTP (403|429|5..)|UnknownHostException|IOException: Server returned' "$log"; then
        stage 'Android dependency download failed'
        sleep "$((attempt*10))"
        continue
      fi
      if grep -Fq 'SDK location' "$log"; then stage 'SDK location error'
      elif grep -Fq 'Plugin [' "$log"; then stage 'Plugin resolution error'
      elif grep -Fq 'failed for task' "$log"; then stage 'Gradle task failed'
      elif grep -Fq 'daemon disappeared' "$log"; then stage 'Gradle daemon exited'
      elif grep -Fq 'verification' "$log"; then stage 'Dependency verification error'
      elif grep -Fq 'Downloading' "$log"; then stage 'Gradle bootstrap failed'
      else stage 'Gradle configuration failed'; fi
      exit 1
    done
    exit 1 ;;
  moli-spec)
    stage 'Verify standards and shared tooling'
    python3 -c "import yaml" || python3 -m pip install PyYAML==6.0.3
    ./tools/check.sh
    exit 0 ;;
esac
stage 'Install dependencies'
npm ci
stage 'Run repository checks'
npm run check
if [[ $1 == check && $IMAGE_NAME == moli-cashier ]]; then exit 0; fi

stage 'Build production image'
export CI_NAME="ci-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
export COMPOSE_PROJECT_NAME="$CI_NAME" COMPOSE_FILE=compose.yaml:compose.ci.yaml
APP_VERSION=$(git rev-parse HEAD)
export APP_VERSION
if [[ $IMAGE_NAME != moli-cashier ]]; then
  docker build --build-arg "VERSION=$APP_VERSION" -t "$IMAGE_NAME:$CI_NAME" .
  if [[ -f scripts/ci/smoke.sh ]]; then
    stage 'Run project smoke tests'
    bash scripts/ci/smoke.sh "$IMAGE_NAME:$CI_NAME" "$APP_VERSION"
  elif [[ -f .gitea/workflows/ci.yml ]]; then
    stage 'Run migrated image tests'
    python3 -c "import yaml" || python3 -m pip install PyYAML==6.0.3
    python3 ../scripts/smoke.py
  else
    echo 'Missing smoke tests' >&3
    exit 1
  fi
  exit 0
fi
settings="$PWD/../scripts/test.env.example"
compose() { docker compose --env-file "$settings" "$@"; }
trap 'compose down -v --remove-orphans || true' EXIT
compose build cashier
stage 'Verify bundle budget'
docker run --rm "moli-cashier:$CI_NAME" npm run --silent check:bundle
stage 'Start isolated stack and verify migrations'
docker network create server-internal-net
compose up -d --no-build --wait --wait-timeout 240
stage 'Verify health and revision'
compose exec -T cashier node -e 'fetch("http://127.0.0.1:3000/healthz").then(r=>r.json()).then(b=>{if(b.ok!==true || b.version!==process.argv[1])process.exit(1)})' "$APP_VERSION"
stage 'Run browser smoke tests'
playwright=$(node -p 'require("./node_modules/@playwright/test/package.json").version')
docker run --rm --name "$CI_NAME-smoke" --network "container:$CI_NAME" --ipc=host \
  --env-file "$settings" -e SMOKE_SERVER_URL=http://127.0.0.1:3000 \
  -v "$PWD:/work" -w /work "mcr.microsoft.com/playwright:v$playwright-noble" npm run test:smoke
