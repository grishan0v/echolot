---
applyTo: ".github/workflows/*.yml,action.yml"
paths:
  - ".github/workflows/*.yml"
  - "action.yml"
---

# Workflows and the action

`workflowlint` runs actionlint and then zizmor on every pull request that
changes these files, and any finding fails it. `tests/test_workflows.py` holds
the same rules in pytest
([CONTRIBUTING.md](../../CONTRIBUTING.md#working-on-the-tool)).

- Pin every action to a full commit SHA, with the version in a comment:
  `uses: actions/checkout@<sha>  # v7.0.1`.
- Every `actions/checkout` step sets `persist-credentials: false`.
- Give a workflow the narrowest `permissions:` it needs at the top, and widen
  them only on the job that needs more.
- Do not run on `pull_request_target` or `workflow_run` with a token that can
  write. Do not paste event fields into a `run:` script: pass them through
  `env:` or read them from `$GITHUB_EVENT_PATH`.
- Run zizmor locally with CI's settings before pushing:
  `pipx run zizmor .github/workflows action.yml`.
- `copilot-setup-steps.yml` must keep a single job named
  `copilot-setup-steps`, with `timeout-minutes` no higher than 59, or Copilot
  ignores the file.
