#!/bin/sh
# Look with Trivy for known holes in packages, secrets in files and mistakes in Dockerfiles:
# without an argument in this repository (uv.lock, its files, docker/), with the name of an image
# that was built before in everything that image holds. Fails on a finding; trivy.yaml says how
# strict, .trivyignore.yaml what is excepted and why. CI runs it too
# (.github/workflows/security.yml).
#
#   sh docker/scan.sh                    (needs Docker and network)
#   sh docker/scan.sh thresy-app:latest
set -eu

# By its digest, because in 2026 somebody replaced published versions of Trivy. The list of known
# holes is new with each run, so an older Trivy still does.
TRIVY_IMAGE=aquasec/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36

# From anywhere else Trivy would not find trivy.yaml, and without it no finding fails.
cd "$(dirname "$0")/.."

# The volume keeps the list of known holes between runs, about 2 GB (`docker volume rm
# thresy-trivy` deletes it).
run() {
  docker run --rm -v thresy-trivy:/root/.cache/trivy -v "$PWD:/src:ro" -w /src "$@"
}

if [ $# -eq 0 ]; then
  run "$TRIVY_IMAGE" fs .
else
  docker image inspect "$1" > /dev/null
  # Through a pipe: whoever holds Docker's socket holds the computer, and a scanner does not need
  # that.
  docker save "$1" | run -i --entrypoint sh "$TRIVY_IMAGE" -c \
    'cat > /tmp/image.tar && trivy image --input /tmp/image.tar'
fi
