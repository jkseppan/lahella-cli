#!/bin/bash
# Install a built package in a fresh environment and try the commands that need no login.
set -euo pipefail

wheel="$(realpath "$1")"
cd "$(mktemp -d)"

lahella() {
    uvx --isolated --from "$wheel" lahella "$@"
}

lahella --version
printf 'nobody@example.com\n1\n' | lahella init
lahella validate --file example.yaml
lahella create 1 --file example.yaml --dry-run > payload.json
grep -q '"traits"' payload.json
lahella install-skill
test -s .claude/skills/lahella-listings/SKILL.md
test -s .agents/skills/lahella-listings/SKILL.md
