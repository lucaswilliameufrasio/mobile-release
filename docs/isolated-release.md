# Sign and publish on separate runners

Use [isolated-release.yml](../.github/workflows/isolated-release.yml) instead of
calling `deploy` on a runner that has built the app. This optional workflow
accepts prebuilt native packages. Existing CLI and reusable workflow callers
keep their current behavior. Only Play internal testing and TestFlight are
supported as upload destinations.

## Before the first run

Create these [protected environments](release-approval.md) in the app
repository. Restrict all four to the release branch, require approval and
disable bypass. Replace the shared credential layout in the
[first release guide](first-release.md) with the following:

| Environment | Only these credentials |
| --- | --- |
| `signed` | `MOBILE_RELEASE_ANDROID_KEYSTORE_BASE64`, `MOBILE_RELEASE_ANDROID_KEYSTORE_PASSWORD`, `MOBILE_RELEASE_ANDROID_KEY_ALIAS`, `MOBILE_RELEASE_ANDROID_KEY_PASSWORD` |
| `internal` | `MOBILE_RELEASE_GOOGLE_PLAY_JSON_BASE64` |
| `signed-ios` | `MOBILE_RELEASE_IOS_P12_BASE64`, `MOBILE_RELEASE_IOS_P12_PASSWORD`, `MOBILE_RELEASE_IOS_PROFILE_BASE64` and the variable `MOBILE_RELEASE_IOS_TEAM_ID` |
| `internal-ios` | `MOBILE_RELEASE_APP_STORE_PRIVATE_KEY_BASE64`, `MOBILE_RELEASE_APP_STORE_KEY_ID`, `MOBILE_RELEASE_APP_STORE_ISSUER_ID` |

Do not inherit caller secrets, duplicate keys at repository level or enable
automatic signing in the build job. Remove old duplicates after verifying
the migration. A release to `internal` requires two separate approvals.

For iOS, use a single app with the standard team prefix, no extensions,
custom entitlements or nested apps. In Xcode's account settings, select the
distribution team and manage certificates. Create an Apple Distribution
identity if needed. In Keychain Access → My Certificates, export that
identity **including its private key** as a password-protected `.p12`.
In Apple Developer → Certificates, Identifiers & Profiles → Profiles,
create an App Store Connect distribution profile for the same explicit
App ID and certificate. Download the `.mobileprovision`. Back up both
files securely. Using the guide's `send_file` function:

```bash
send_file signed-ios MOBILE_RELEASE_IOS_P12_BASE64 "$KEYS/distribution.p12"
send_file signed-ios MOBILE_RELEASE_IOS_PROFILE_BASE64 "$KEYS/app.mobileprovision"
```

Set the export password as an environment secret and Team ID as an
environment variable. Reissue the profile before expiration or after
changing certificates. The signing job checks the profile, identity and
bundle ID and signs embedded frameworks before the main executable.

## App workflow

1. Run [release security](release-security.md) on a trusted manual branch.
2. Install dependencies without lifecycle scripts on a fresh runner. Pass
   only public dependencies to the next job using an exact, run-specific
   cache key. Never cache credentials, signing tools or user directories.
3. Check out the same `github.sha` on a second runner. Restore dependencies
   and run required generation and build scripts **without a protected
   environment**. Assign a unique build number. Produce unsigned packages:
   Android `app.apk` (zipaligned) and `app.aab`, or iOS `app.ipa` containing
   `Payload/Name.app` built for generic iOS with `CODE_SIGNING_ALLOWED=NO`.
   Upload only these files, with no subdirectories, using `upload-artifact`
   and expose its `artifact-id` as the build job's `artifact` output.
4. Optionally [verify the unsigned packages](build-integrity.md) first and
   use the verifier's output as the artifact ID.
5. Add this job. Pin the workflow to a reviewed commit, replace the example
   identifier, and use fixed choices (`android`/`ios`, `signed`/`internal`).

```yaml
  distribute:
    needs: build
    permissions:
      contents: read
    uses: lucaswilliameufrasio/mobile-release/.github/workflows/isolated-release.yml@<commit>
    with:
      platform: ${{ inputs.platform }}
      environment: ${{ inputs.environment }}
      identifier: org.example.app
      unsigned-artifact: ${{ needs.build.outputs.artifact }}
      artifact-name: app-${{ inputs.platform }}-${{ github.run_attempt }}
```

Compare the commit, scan report and artifact ID before approving signature.
The signer downloads only the specified artifact of this run and checks the
download digest. It never checks out the app. The publisher runs separately,
using only the signer's artifact ID and the pinned shared Fastlane lanes.
The subprocess environment is allowlisted. The CLI's `release.toml`, build
hooks and app Fastfile are not loaded on either runner.

Signed downloads last seven days for `signed` and one day for `internal`.
On a public repository authenticated readers can also download intermediate
artifacts. Use a private repository if the app binaries must remain private.
Isolation prevents app scripts from inheriting the release keys. It does not
prove that a package is benign. Review changes to the workflow, tools and
dependencies. Verify the signed package on a device before wider distribution.
