# CI/CD and release process

Hosted checks run in the HomeMon repository. Third-party actions are pinned to upstream commit revisions verified during implementation. Dependency resolution is in `uv.lock`; CI uses `uv sync --locked` and a pinned uv version. Base and service image tags use explicit versions. Review and scan new versions before promoting them to a long-lived production installation.

PR checks run on GitHub-hosted Ubuntu and Windows runners. They cover lint, type checking, unit tests, PostgreSQL integration, desktop bundles, dependency and secret scans, and a container smoke test with telemetry and backup restoration. The tested Docker image is saved as an artifact. CI uses temporary credentials and redacts secret scan findings.

## Protect `main`

Import [the main branch ruleset](../.github/main-ruleset.json) in GitHub under
**Settings → Rules → Rulesets → New ruleset → Import a ruleset**. It requires a
pull request for every change to `main`, blocks force pushes and deletion, and
grants no bypass. The ruleset requires no separate approving review, so a
solo maintainer can merge their own pull request.

GitHub Free supports these rules for public repositories. A private
repository needs an eligible plan. Keep the rule active before allowing
collaborator write access. [GitHub ruleset documentation](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/creating-rulesets-for-a-repository)

Keep self-hosted deployment runners separate from untrusted fork workflows
when opening the repository to public contributions.

## Delivery and deployment

Main repeats checks through the reusable workflow. Set repository variable `ENABLE_GHCR=true` and grant the repository GITHUB_TOKEN package permission to publish. Publishing downloads the tested image artifact, loads and pushes it under the commit SHA without rebuilding, generates SPDX SBOM and attests build provenance with GitHub OIDC. Attestation describes the delivery workflow's immutable subject; verify it before deployment. No image is published from PRs. GHCR private image pulls need an authorized read-packages credential on the server.

Staging deploy runs only with `ENABLE_STAGING=true` and a configured dedicated `homemon-deploy` runner. Configure environment `staging`, `STAGING_URL`, `STAGING_ADMIN_TOKEN`, runner inventory/Vault paths and a verified Python smoke-test environment. It deploys the published digest, checks readiness and explicitly enrolls a synthetic empty-reading probe, reads its sample back and revokes it. The probe is clearly named and contains no invented measurements. It remains as a revoked audit record until retention removes its sample.

To release, update the project version, regenerate/verify the lockfile, merge to protected main, wait for its checks/publish (and configured staging), then tag that exact commit `vVERSION`. The release pipeline repeats checks, verifies the tag matches package version, pulls the SHA image already published by main, verifies provenance, and tags that same image digest with the version. It does not rebuild the production image. It publishes wheel/sdist, immutable digest, SHA256SUMS and generated release notes. Those Python artifacts include the agent and terminal UI. No PyPI publishing is configured.

Production uses a separate manual workflow. The private repository plan rejected native required reviewers. The production environment permits main only. The sole operator retroandroid must select Approve production release on main and supply the exact release tag and sha256 digest from image-digest.txt. The workflow checks numeric account ID, triggering login, first attempt, release asset and main workflow attestation. A tag push alone cannot deploy. This is single-operator authorization. A maintainer able to change workflow code can change these checks.

Keep ENABLE_PRODUCTION off until the trusted runner, inventory, Vault, environment URL and token exist. Publishing and staging are independently opt-in. To test recovery locally run bash scripts/rollback-drill.sh after building homemon:local. A temporary loopback registry and isolated Compose project exercise manual rollback and automatic recovery from an unhealthy image while retaining telemetry.

Least-privilege workflow permissions default to contents:read; only publishing jobs receive packages/attestation/OIDC privileges and release creation receives contents:write. Concurrency serializes delivery and production releases. PR code never enters deployment jobs. No pull_request_target event is used. Branch protection should require all reusable check jobs. If GHCR is unavailable, main checks still run and publishing is explicitly skipped; release promotion then fails with a missing tested image rather than silently rebuilding.
