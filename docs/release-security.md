# Check a commit before approving a release

Pin a commit containing these inputs (they are absent from v2.6.0).
All three switches are independent and off by default. For example, add
these fields to `with` in the [reusable workflow example](release-approval.md#optional-isolation-by-platform):

```yaml
scoped-secrets: true
security-scan: true
ai-review: false
```

For a custom release job, call the scan separately, without `secrets: inherit`:

```yaml
jobs:
  security:
    permissions:
      contents: read
    uses: lucaswilliameufrasio/mobile-release/.github/workflows/release-security.yml@<commit>
    with:
      security-scan: true
  release:
    needs: security
    # Keep the protected environment on this job only.
    # Checkout ref: ${{ github.sha }} with persist-credentials: false.
```

Use a trusted manual release branch. Never use this example to release an
untrusted PR. Review changes to both the caller and the pinned scanner.
Configure environment approval separately. Only approve after comparing the
SHA in the run summary with the intended release. A changed workflow could
omit the check entirely. Neither switch protects other workflows or direct
local uploads.

## Automated checks

The scan job uses a read-only checkout token, no release environment and no
store keys. It reads committed files, including hidden files, without installing
app dependencies. It rejects submodules and symbolic links. The summary lists
counts and up to 20 finding identifiers per tool; investigate locally. A failed
installation, missing tool, timeout, invalid result or finding blocks the job.

| Tool | Blocking policy |
| --- | --- |
| Gitleaks | Findings in this snapshot, without Git history |
| Zizmor | High severity workflow findings, offline |
| Semgrep | [Local rules](../scripts/release-rules.yml) for environment dumps, credential output and shell downloads, including Gradle and Xcode scripts |
| OSV-Scanner | Any reported vulnerability in recognized dependencies; requires supported inputs and network access |

OSV sends dependency metadata to external services. Review that constraint
before opting in for a private project. Unlocked native dependencies, downloaded
code, binaries and runtime behavior are not comprehensively covered. A passing
scan cannot establish that a build is safe. Inspect install hooks, native
build phases, lockfile changes, pinned actions and Fastlane manually.

To run locally, install the scanner versions listed in
[release-security.yml](../.github/workflows/release-security.yml) on `PATH`.
From the app checkout with a trusted sibling `mobile-release` checkout:

```bash
python3 -I ../mobile-release/scripts/security-scan.py . "$(git rev-parse HEAD)"
```

The scan reads only the commit, ignoring uncommitted edits. To exercise
failure handling and the vulnerable dependency fixture, run
`python3 -B ../mobile-release/scripts/test-security-scan.py`.

## Optional local AI review

`ai-review: true` checks a **maintainer attestation** in a GitHub repository
variable. It never runs a model on the GitHub runner. Anyone able to edit
that variable can attest; this is not a signed proof. Keep access restricted.

1. From a trusted, clean app checkout, run the automated checks first.
   Ensure Cururu and OpenCode are installed. Set `RELEASE_LOCAL_CHECK` to
   the absolute path of your local repository checker or adapter. It must
   accept `check --no-fetch .` and exit nonzero on unsafe content. The local command
   sends Cururu chunks to the configured external model provider. Run it
   only if that provider is authorized for the source. Do not include secrets.
2. Run `python3 -I ../mobile-release/scripts/review-release.py`. It checks
   the repository locally, prepares committed source with Cururu and asks OpenCode
   to review each chunk with tools denied. An incomplete response or a
   suspected risk stops the review. Inspect warnings and omissions manually.
3. Only after reviewing all results, copy the exact printed 40-character SHA
   into **Settings → Secrets and variables → Actions → Variables** as
   `MOBILE_RELEASE_AI_REVIEW_SHA`. A different or missing SHA blocks release.
   Changing the variable affects future runs; start a new run after setting it.

No review is automatically published or approved. To require both checks,
enable both inputs. A blocked check requires investigation and a new run.
