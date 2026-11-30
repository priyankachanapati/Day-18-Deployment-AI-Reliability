#!/usr/bin/env bash
# Show a GitHub Actions run (remote status): bash scripts/show_ci_run.sh <run-id>
gh run view "$1" --json headSha,headBranch,conclusion,url --jq '"\(.headBranch) \(.headSha[0:7]) -> \(.conclusion)\n\(.url)"'
gh run view "$1" --json jobs --jq '.jobs[] | "[\(.conclusion)] \(.name)", (.steps[] | select(.name | test("^(Post|Set up|Complete|Run actions)") | not) | "    \(.conclusion)  \(.name)")'
gh run view "$1" --log-failed 2>/dev/null | grep -oE 'FAILED tests/[^ ]+|## Evaluation gate.*|##.error.deterministic.*' || true
