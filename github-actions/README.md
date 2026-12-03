# AITestPilot GitHub Action

AI-powered smart test execution on every PR and push. Powered by [CaseMindPilot](https://github.com/casemindpilot).

## Features

- **Change Impact Analysis**: Automatically detects which test cases are affected by code changes
- **Risk-Driven Execution**: Prioritizes high-risk test cases first
- **Smart Mode Selection**: Auto-selects between Smoke (fast) and Full (deep) execution modes
- **PR Comments**: Posts test results as PR comments
- **Coverage Gates**: Blocks merge if coverage drops below threshold
- **Bug Detection**: Fails the check if new bugs are found

## Quick Start

### 1. Get your API credentials

In the AITestPilot Settings page, create an API Key with `write` permissions.

### 2. Add to your workflow

```yaml
name: CI
on:
  pull_request:
    branches: [main]
  push:
    branches: [main]

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0  # Required for change detection

      - name: Get changed files
        id: changed-files
        uses: tj-actions/changed-files@v41

      - name: AITestPilot Smart Test
        uses: casemindpilot/github-action@v1
        with:
          api_url: ${{ secrets.AITESTPILOT_API_URL }}
          api_key: ${{ secrets.AITESTPILOT_API_KEY }}
          project_id: "your-project-id"
          changed_files: ${{ steps.changed-files.outputs.all_changed_files }}
          mode: auto
          min_coverage: 80
          fail_on_bug: true
```

### 3. Set secrets

In your repository's Settings → Secrets and variables → Actions, add:

- `AITESTPILOT_API_URL`: Your AITestPilot instance URL (e.g., `https://aitestpilot.example.com`)
- `AITESTPILOT_API_KEY`: Your API key from the Settings page

## Inputs

| Input | Required | Default | Description |
|-------|----------|---------|-------------|
| `api_url` | Yes | - | AITestPilot API base URL |
| `api_key` | Yes | - | API Key for authentication |
| `project_id` | Yes | - | Project ID to run tests against |
| `mode` | No | `auto` | Execution mode: `smoke`, `full`, `auto`, `risk-based` |
| `min_coverage` | No | `80` | Minimum coverage threshold (0-100) |
| `fail_on_bug` | No | `true` | Fail CI if new bugs are found |
| `changed_files` | No | `""` | Comma-separated changed files for impact analysis |
| `timeout_minutes` | No | `30` | Max wait time for test execution |
| `poll_interval_seconds` | No | `15` | Status polling interval |

## Outputs

| Output | Description |
|--------|-------------|
| `run_id` | The AITestPilot run ID |
| `status` | Final test status (PASSED/FAILED/CANCELED) |
| `pass_rate` | Test pass rate percentage |
| `bugs_found` | Number of bugs found |

## Execution Modes

| Mode | Description | Speed | Use Case |
|------|-------------|-------|----------|
| `smoke` | API-level fast validation | ~30s/100 cases | Every PR commit |
| `full` | Real browser + visual comparison | ~10min/100 cases | Daily regression, pre-release |
| `auto` | Smart selection based on risk and context | Varies | Default for most workflows |
| `risk-based` | Execute high-risk Full, low-risk Smoke | Varies | When you want risk-driven execution |

## How It Works

```
PR Opened / Push to main
    ↓
Get changed files (git diff)
    ↓
POST /api/atp/ci/trigger
    ├── Analyze change impact (file → module → test cases)
    ├── Determine execution mode (smoke/full/risk-based)
    └── Create TestRun and enqueue
    ↓
Poll GET /api/atp/ci/status/{run_id}
    ├── Every 15 seconds
    └── Until status is PASSED/FAILED/CANCELED
    ↓
Report results
    ├── Post PR comment (on PR events)
    ├── Set workflow outputs
    └── Fail workflow if tests fail or coverage drops
```

## Requirements

- AITestPilot instance with `enable_aitestpilot` and `enable_atp_ci_integration` feature flags enabled
- API Key with `write` permission
- `actions/checkout@v4` with `fetch-depth: 0` for accurate change detection