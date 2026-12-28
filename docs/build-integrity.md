# Verify a native build before signing

This is optional. Existing `deploy` commands and release workflows do not
invoke these checks. The examples target a Bun app with a native Gradle
project or Xcode project. Adapt the inventory to other package managers.

## Set up the build

1. Review `bun.lock` and commit `release-policy.json` at the app root.
   [Example policy](https://github.com/lucaswilliameufrasio/puca/blob/master/release-policy.json).
   Record expected workspace paths, identifiers, permissions, components
   (type, name, exported flag and required permission), native libraries,
   ABIs, executable file paths, iOS usage keys, embedded code and background
   modes. Check each entry against product requirements. Do not automatically
   accept a new baseline from an unreviewed package.
2. For Android, compare wrapper and distribution checksums with
   [Gradle's published values](https://gradle.org/release-checksums/).
   Add `distributionSha256Sum` to the wrapper properties. On a trusted
   checkout run your release tasks with `--write-verification-metadata sha256`.
   Review the generated XML and independently check new hashes. Store the
   reviewed copy at `mavenLock`. For a release-only policy, copy it to
   `android/gradle/verification-metadata.xml` only in the build job.
   For iOS, resolve dependencies on a trusted Mac and commit `Package.resolved`.
   Record the relative path in `swiftLock` and each revision in `swiftPins`.
3. Check out a reviewed revision of this repository separately as `tools`.
   Run `python3 -I tools/scripts/verify-build.py android --app app` (or `ios`)
   before installation. Run `bun install --frozen-lockfile --ignore-scripts`
   in `app` with a fresh cache. For Android, run `fetch-maven.py` from an
   empty directory with the absolute path to the reviewed XML. This downloads
   only listed artifacts from Google, Maven Central or the plugin portal,
   checking SHA-256. Transfer that directory, the Gradle distribution and
   dependencies to the build jobs. Run `dependency-digest.py` with the same
   relative directory arguments before caching and after restoration. Pass the
   first digest as a job output and require an exact match. This covers file
   contents, executable flags and symbolic link targets. Validate the
   distribution again before use.
4. To isolate Android networking on disposable GitHub-hosted Linux runners,
   preinstall the SDK, NDK and CMake. Set `NUMBER`, `SOURCE_DATE_EPOCH`,
   `ANDROID_HOME` and `JAVA_HOME`. Invoke `bash tools/scripts/offline-linux.sh
   bash app/scripts/build.sh`. It creates a network namespace with only
   loopback, then runs the build as the original user with a minimal environment.
   Use `--offline --dependency-verification strict` and resolve plugins and
   libraries solely from the local mirror. This is network isolation, not a
   sandbox against privileged code on the host. Never pass release secrets.
   On Xcode use `-onlyUsePackageVersionsFromResolvedFile -skipPackageUpdates`.
   These flags constrain SwiftPM resolution but do not disable networking.
5. To require reproducibility, run two builds on separate clean runners
   with the same commit, tools, inputs, absolute build paths and version
   number. Upload each package set under a different name. Do not share
   compiled outputs or Gradle build caches. Pass both immutable artifact IDs
   from the same workflow run to the verifier.

## Gate the signer

```yaml
  verify:
    needs: [install, build, repeat]
    uses: lucaswilliameufrasio/mobile-release/.github/workflows/verify-build.yml@<commit>
    with:
      platform: ${{ inputs.platform }}
      number: ${{ needs.install.outputs.number }}
      primary: ${{ needs.build.outputs.artifact }}
      repeat: ${{ needs.repeat.outputs.artifact }}
      reproducible: true
      inspect: true
      sbom: true
      provenance: true
```

In the [isolated release](isolated-release.md) caller, set `needs: verify`
and `unsigned-artifact: ${{ needs.verify.outputs.artifact }}`. Never use
`always()` to bypass failed checks. No release environment belongs on the
verifier. The boolean options default to false. For one build, remove the
repeat dependency and input, and leave `reproducible` off.

* `inspect`: reads APK and AAB manifests separately with `apkanalyzer` and
  bundletool, or the IPA's Info.plist and bundle paths. Blocks policy drift.
  This is structural inspection; it cannot establish what executable code does.
* `reproducible`: compares SHA-256 for every uncompressed file by path.
  ZIP ordering, timestamps, compression and container metadata are outside
  the comparison. Executable bytes are compared exactly. A difference blocks
  signing even if caused by legitimate compiler changes.
* `sbom`: generates a CycloneDX JSON inventory of locked inputs, including
  tooling and optional packages. It can include packages absent from the
  final binary and omits system tools and SDKs.
* `provenance`: records commit, run, artifact IDs, policy, verifier, input and
  package digests. This is an unsigned record, not an independent attestation.

Download `evidence-*` from Actions within seven days. Treat it as public on
public repositories. Compare the commit and primary ID with the signing job
before approving. Identical builds can share a compromised dependency.
