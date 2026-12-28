# Approving releases on GitHub Actions

Store keys in CI let anyone who can run the workflow publish the app. This
page adds a person's approval before the job starts and before it can read the
keys. It uses GitHub environments, not a feature of the CLI.

For signing keys and the first store upload, see the [first release guide](first-release.md).
To inspect a commit before the approval prompt, see [release security](release-security.md).

## Optional isolation by platform

The reusable workflow defaults to `scoped-secrets: false`. To opt in, pin
a commit that declares this input (v2.6.0 predates it). Create environments
such as `signed-android`, `signed-ios`, `internal-android` and `internal-ios`
**before** running the workflow. Give each only the keys needed for that
destination and platform. Keep Play access out of `signed-android`.
Use fixed choices for the two inputs. Omit `secrets: inherit` and remove
duplicate repository or organization grants after verifying the migration.

```yaml
jobs:
  release:
    uses: lucaswilliameufrasio/mobile-release/.github/workflows/reusable-release.yml@<commit>
    with:
      environment: ${{ inputs.environment }}
      platform: ${{ inputs.platform }}
      github-environment: ${{ format('{0}-{1}', inputs.environment, inputs.platform) }}
      scoped-secrets: true
      mobile-release-version: v2.6.0
```

This mode rejects `all`. Setup steps receive no release credentials through
the job environment. The CLI step gets the selected platform's credentials
plus Firebase and Expo if configured. For iOS match, a separate step checks
the repository URL and the SSH agent receives the deploy key. Use a read-only
deploy key. Approval is independent: to require it, follow the steps below
for **every** environment, including signing, and disable administrator bypass.

Review the commit, workflow and dependencies before approving. Steps share a
runner, and the CLI's child processes (including prepare scripts) can inherit
its credentials. Run dependency installation separately when possible.
If adding artifact uploads, allow only expected APK, AAB or IPA paths; never
upload the entire output directory. Inspect packages for embedded credentials
before making them public.

## What your plan allows

| Repository | Approval in GitHub | Use |
| --- | --- | --- |
| Public, any plan | Required reviewers | [Required reviewers](#required-reviewers) |
| Private, GitHub Enterprise | Required reviewers | [Required reviewers](#required-reviewers) |
| Private, GitHub Pro or Team | Not available on environments | [Approval by pull request](#approval-by-pull-request) |
| Private, GitHub Free | Not available | [Release from your machine](#release-from-your-machine) |

Plans change: check
[deployments and environments](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments)
and [protected branches](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches).

An environment in `release.toml` and a GitHub environment are different
things. Give both the same name to keep them easy to match.

## Required reviewers

The examples protect `production` and allow releases only from `main`.

### 1. Create the environment

In the repository: **Settings > Environments > New environment**, turn on
**Required reviewers**, add who approves, and under **Deployment branches and
tags** allow only `main`. Or with the GitHub CLI, as a repository admin:

```bash
REPO=owner/app
REVIEWER_ID=$(gh api users/REVIEWER_LOGIN --jq .id)

gh api -X PUT "repos/$REPO/environments/production" --input - <<JSON
{
  "prevent_self_review": false,
  "reviewers": [{ "type": "User", "id": $REVIEWER_ID }],
  "deployment_branch_policy": { "protected_branches": false, "custom_branch_policies": true }
}
JSON
gh api -X POST "repos/$REPO/environments/production/deployment-branch-policies" \
  -f name=main -f type=branch
```

- **Working alone:** keep `prevent_self_review` as `false`, or nobody can
  approve your releases. The approval still stops accidental runs.
- **In a team:** set it to `true`, so whoever starts a release can't approve
  it. Up to six people or teams can be listed; one approval is enough.
- **Administrators can skip the approval** by default. To prevent it, turn off
  **Allow administrators to bypass configured protection rules** in the
  environment's settings.

### 2. Put the keys in the environment

Only a job that was approved can read an environment's secrets. The command
asks for the value, so it stays out of the shell history:

```bash
gh secret set MOBILE_RELEASE_ANDROID_KEYSTORE_PASSWORD --repo "$REPO" --env production
base64 < upload.jks | tr -d '\n' | gh secret set MOBILE_RELEASE_ANDROID_KEYSTORE_BASE64 --repo "$REPO" --env production
```

The names are in the [README](../README.md#ci). If the same keys exist as
repository secrets, **delete those**: any job can read them without approval.

### 3. Point the workflow at it

With the reusable workflow, pass `github-environment`. It needs v2.6.0
or later:

```yaml
jobs:
  release:
    uses: lucaswilliameufrasio/mobile-release/.github/workflows/reusable-release.yml@<commit> # <version>
    with:
      environment: ${{ inputs.environment }}
      github-environment: ${{ inputs.environment }}
      platform: ${{ inputs.platform }}
    secrets: inherit
```

`mobile-release adopt -workflow` does not add this line, because GitHub creates
a missing environment **without protection**. Create the environment first.

In a workflow of your own, set it on the job that runs the CLI:

```yaml
jobs:
  release:
    environment: ${{ inputs.environment }}
```

### 4. Check that it stops

Do this before adding the keys. Start a release and look at its state:

```bash
gh workflow run release.yml --repo "$REPO" -f environment=production -f platform=android
gh run list --repo "$REPO" --workflow release.yml --limit 1
```

It must show `waiting`. If it is already running, the environment's name or
rules are wrong: cancel it with `gh run cancel <id>`.

To approve, open the run and choose **Review deployments > Approve and
deploy**. Without an answer in 30 days, the run fails.

## Approval by pull request

GitHub Pro and Team have no required reviewers for private repositories, but
they have protected branches and can restrict an environment to a branch. The
approval becomes the review of a pull request:

1. Create a `release` branch and protect it: require a pull request with at
   least one approval, and apply the rule to administrators.
2. Create the environment as above, without `reviewers`, allowing only the
   `release` branch.
3. Put the keys in the environment and set `github-environment` in the
   workflow.
4. To release, open a pull request to `release`, have it approved and merged,
   and run the workflow on that branch:

   ```bash
   gh workflow run release.yml --ref release -f environment=production -f platform=android
   ```

Runs from any other branch can't use the environment or read its keys. After
the merge, anyone with write access can start the release. An author can't
approve their own pull request, so this path needs two people.

## Release from your machine

In a private repository on GitHub Free, nothing in GitHub can enforce an
approval: anyone with write access can use the repository's secrets. Keep the
store keys out of GitHub and release locally:

```bash
mobile-release setup -env production
mobile-release deploy -env production
```

Environments that publish to a store ask you to type the environment's name
before going on. That avoids mistakes, but it is not a second person's
approval.

## What approval does not cover

- `-yes` skips the CLI's own confirmation. In CI, the GitHub environment is the
  only barrier.
- Artifacts uploaded by a workflow in a public repository can be downloaded by
  anyone signed in to GitHub.
- Approving means trusting the commit: whoever changes the workflow or the
  build scripts on the allowed branch decides what runs with the keys.
