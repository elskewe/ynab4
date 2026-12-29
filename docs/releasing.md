# Publishing ynab4 to PyPI and GitHub

## One-time setup

1. In GitHub, open **Settings → Environments** for `elskewe/ynab4` and create the `pypi` environment.
   Allow deployments from release tags such as `v0.1.0`.
   Required reviewers, if configured, must approve the upload.
2. In [PyPI publishing settings](https://pypi.org/manage/account/publishing/), add a pending GitHub Actions publisher for the first upload.
   For an existing project you manage, add the publisher in its **Publishing** settings.

   | Field | Value |
   | --- | --- |
   | PyPI project name | `ynab4` |
   | Owner | `elskewe` |
   | Repository | `ynab4` |
   | Workflow filename | `publish.yml` |
   | Environment | `pypi` |

3. In **Settings → Actions → General → Workflow permissions**, enable **Allow GitHub Actions to create and approve pull requests** and save.
   The `release-pr` job requests write access to contents and pull requests using the built-in `GITHUB_TOKEN`.
   You can keep the repository's default permissions read-only. [GitHub Actions settings](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository#preventing-github-actions-from-creating-or-approving-pull-requests)

The [pending publisher](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/) creates the project on the first successful upload.
The name must still be available at that point.

## Release a version

1. Write the release notes under `## [Unreleased]` in [CHANGELOG.md](../CHANGELOG.md).
   The first release already has notes for version `0.1.0`.
   The tag sets the version automatically.
2. Merge the changes into `main`.
   From a clean checkout, tag the current tip of `main` and push the tag.
   Replace `v0.1.0` with the matching version for later releases.

   ```sh
   git switch main
   git pull --ff-only origin main
   git tag -a v0.1.0 -m "Release 0.1.0"
   git push origin v0.1.0
   ```

3. Follow **Publish to PyPI and GitHub** in GitHub Actions.
   After publication, open the pull request from `release/v0.1.0` into `main`.
   If GitHub pauses the checks, select **Approve workflows to run** in the merge box.
   Review and merge the pull request before tagging the next version. [Workflow approvals](https://docs.github.com/en/actions/concepts/security/github_token#when-github_token-triggers-workflow-runs)

The [workflow](../.github/workflows/publish.yml) checks the `vMAJOR.MINOR.PATCH` tag and requires unreleased notes.
The test jobs run the standard suite against the tagged commit.
In parallel, the release build runs `uv version <version> --no-sync` to update `pyproject.toml` and `uv.lock` before building the wheel and source distribution.
Once both jobs succeed, the publish job uses [Trusted Publishing](https://docs.pypi.org/trusted-publishers/using-a-publisher/) to exchange a GitHub identity token for a short-lived PyPI upload token.

After PyPI accepts the upload, the workflow checks installation on Python 3.11 and opens the release pull request in parallel.
The pull request contains the build's `pyproject.toml`, `uv.lock` and updated changelog.
It moves the notes under a heading such as `## [0.1.0] - 2026-12-26` using the UTC date and leaves an empty `## [Unreleased]` section for the next release.
The first release links to its tag.
Later releases link to a comparison with the previous tag.
The tag points to the original source commit, so its checked-in version may be the previous release.

After PyPI accepts the upload, the `github-release` job publishes a GitHub release for the tag.
Its body contains the notes from the tagged commit’s `## [Unreleased]` section.
It attaches the same wheel and source distribution uploaded to PyPI.

If GitHub release creation fails after publication, check the tag’s release page and rerun only the `github-release` job if the release is missing.

If the pull request fails after publication, check the repository setting above and rerun only the `release-pr` job.
If the branch already exists, you can also open the pull request manually from `release/v0.1.0` into `main`.
