"""Sign or deliver fixed packages on a fresh runner without an app checkout."""
import base64
import datetime
import hashlib
import os
from pathlib import Path
import plistlib
import re
import secrets
import stat
import subprocess
import sys
import tempfile
import zipfile


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def secret(name):
    value = os.getenv("MOBILE_RELEASE_" + name)
    require(value, "Missing MOBILE_RELEASE_" + name)
    return value


def materialize(name, path):
    path.write_bytes(base64.b64decode(secret(name + "_BASE64"), validate=True))
    return path


def run(*args, extra=None, cwd=None, data=None):
    # Never forward the runner's control files, token, app secrets or tool options.
    env = {name: os.environ[name] for name in (
        "PATH", "HOME", "TMPDIR", "JAVA_HOME", "LANG", "LC_ALL", "GEM_HOME", "GEM_PATH"
    ) if name in os.environ}
    env.update(extra or {})
    return subprocess.check_output(args, env=env, cwd=cwd, input=data)


def check_zip(path):
    with zipfile.ZipFile(path) as archive:
        seen = set()
        size = 0
        for entry in archive.infolist():
            name = entry.filename.rstrip("/")
            # Android keeps case-sensitive resource names; only IPA is extracted on macOS.
            key = name.casefold() if path.suffix == ".ipa" else name
            size += entry.file_size
            require(size <= 2**31 and "\\" not in name and
                    all(part not in ("", ".", "..") for part in name.split("/")) and
                    not stat.S_ISLNK(entry.external_attr >> 16) and key not in seen,
                    "Unsafe or duplicate archive entry")
            seen.add(key)
            require(not re.fullmatch(r"meta-inf/[^/]+\.(sf|rsa|dsa|ec)", name.lower()),
                    "Expected unsigned input")


def android(work, source, output, identifier):
    tools = Path(os.environ["ANDROID_HOME"]) / "build-tools/36.0.0"
    bundle = source / "app.aab"
    apk = source / "app.apk"
    check_zip(bundle)
    check_zip(apk)
    package = run("java", "-jar", os.environ["BUNDLETOOL"], "dump", "manifest",
                  f"--bundle={bundle}", "--xpath=/manifest/@package").decode().strip()
    apk_id = run(tools / "aapt2", "dump", "packagename", apk).decode().strip()
    require(package == apk_id == identifier, "Unexpected Android application ID")
    run(tools / "zipalign", "-c", "-P", "16", "4", apk)
    alias = secret("ANDROID_KEY_ALIAS")
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", alias), "Unsupported key alias")
    store = materialize("ANDROID_KEYSTORE", work / "upload.jks")
    passwords = {"STORE_PASS": secret("ANDROID_KEYSTORE_PASSWORD"),
                 "KEY_PASS": secret("ANDROID_KEY_PASSWORD")}
    aab_out = output / "app.aab"
    apk_out = output / "app.apk"
    run("jarsigner", "-keystore", store, "-storepass:env", "STORE_PASS",
        "-keypass:env", "KEY_PASS", "-signedjar", aab_out, bundle, alias, extra=passwords)
    run(tools / "apksigner", "sign", "--ks", store, "--ks-key-alias", alias,
        "--ks-pass", "env:STORE_PASS", "--key-pass", "env:KEY_PASS",
        "--v4-signing-enabled", "false", "--out", apk_out, apk, extra=passwords)
    run(tools / "apksigner", "verify", apk_out)
    verification = run("jarsigner", "-J-Duser.language=en", "-verify", aab_out)
    require(b"jar verified." in verification, "Invalid AAB signature")


def unpack_app(ipa, work, identifier):
    check_zip(ipa)
    with zipfile.ZipFile(ipa) as archive:
        archive.extractall(work)
    apps = list((work / "Payload").iterdir())
    require(len(apps) == 1 and apps[0].suffix == ".app", "Expected one iOS application")
    app = apps[0]
    require(not any(p.suffix in (".appex", ".app", ".xpc") for p in app.rglob("*")),
            "Extensions need separate provisioning")
    info = plistlib.loads((app / "Info.plist").read_bytes())
    require(info["CFBundleIdentifier"] == identifier, "Unexpected iOS bundle ID")
    # Zip extraction deliberately drops executable bits. Restore only Mach-O files.
    for path in app.rglob("*"):
        if path.is_file():
            with path.open("rb") as stream:
                if stream.read(4) in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"):
                    path.chmod(0o755)
    return app


def sign_app(app, output, identity, keychain, entitlements):
    def sign(path, *options):
        selection = ["--keychain", keychain] if keychain else []
        run("codesign", "--force", "--sign", identity, *selection,
            "--timestamp=none", *options, path)

    frameworks = app / "Frameworks"
    if frameworks.exists():
        for path in frameworks.iterdir():
            require(path.suffix in (".framework", ".dylib"), "Unexpected embedded code")
            sign(path)
    sign(app, "--entitlements", entitlements, "--generate-entitlement-der")
    run("codesign", "--verify", "--deep", "--strict", app)
    run("ditto", "-c", "-k", "--norsrc", "--keepParent", app.parent, output / "app.ipa")


def ios(work, source, output, identifier):
    app = unpack_app(source / "app.ipa", work, identifier)
    team = secret("IOS_TEAM_ID")
    profile = materialize("IOS_PROFILE", app / "embedded.mobileprovision")
    props = plistlib.loads(run("security", "cms", "-D", "-i", profile))
    rights = props["Entitlements"]
    app_id = f"{team}.{identifier}"
    require(props["TeamIdentifier"] == [team] and rights["application-identifier"] == app_id
            and not rights.get("get-task-allow") and not props.get("ProvisionedDevices")
            and not props.get("ProvisionsAllDevices")
            and props["ExpirationDate"].replace(tzinfo=datetime.timezone.utc) >
            datetime.datetime.now(datetime.timezone.utc), "Expected a matching App Store profile")
    entitlements = work / "entitlements.plist"
    entitlements.write_bytes(plistlib.dumps({
        "application-identifier": app_id, "com.apple.developer.team-identifier": team,
        "get-task-allow": False, "keychain-access-groups": [app_id],
        "beta-reports-active": rights.get("beta-reports-active", False),
    }))
    cert = materialize("IOS_P12", work / "distribution.p12")
    # Rewrap for security import without putting the actual password in argv.
    password_input = (secret("IOS_P12_PASSWORD") + "\n").encode()
    try:
        pem = run("openssl", "pkcs12", "-in", cert, "-nodes", "-passin", "stdin",
                  data=password_input)
    except subprocess.CalledProcessError:
        pem = run("openssl", "pkcs12", "-legacy", "-in", cert, "-nodes", "-passin",
                  "stdin", data=password_input)
    transient = work / "import.p12"
    run("openssl", "pkcs12", "-export", "-legacy", "-out", transient, "-passout", "pass:", data=pem)
    keychain = work / "sign.keychain-db"
    password = secrets.token_hex(32)
    run("security", "create-keychain", "-p", password, keychain)
    try:
        run("security", "unlock-keychain", "-p", password, keychain)
        run("security", "import", transient, "-k", keychain, "-P", "", "-T", "/usr/bin/codesign")
        run("security", "set-key-partition-list", "-S", "apple-tool:,apple:", "-s", "-k", password, keychain)
        identities = run("security", "find-identity", "-v", "-p", "codesigning", keychain).decode()
        valid = [hashlib.sha1(c).hexdigest().upper() for c in props["DeveloperCertificates"]]
        matches = [fingerprint for fingerprint in valid if fingerprint in identities]
        require(len(matches) == 1, "No unique distribution identity matching profile")
        sign_app(app, output, matches[0], keychain, entitlements)
    finally:
        run("security", "delete-keychain", keychain)


def publish(platform, work, source, identifier):
    assets = Path(__file__).resolve().parents[1] / "internal/fastlane/assets"
    env = {"CI": "true", "FASTLANE_SKIP_UPDATE_CHECK": "1", "FASTLANE_OPT_OUT_USAGE": "1",
           "BUNDLE_FROZEN": "true"}
    if platform == "android":
        env.update(MOBILE_RELEASE_GOOGLE_PLAY_JSON_PATH=str(materialize("GOOGLE_PLAY_JSON", work / "play.json")),
                   MOBILE_RELEASE_ANDROID_PACKAGE_NAME=identifier,
                   MOBILE_RELEASE_ANDROID_AAB_PATH=str(source / "app.aab"),
                   MOBILE_RELEASE_ANDROID_TRACK="internal")
        lane = "play"
    else:
        env.update(MOBILE_RELEASE_APP_STORE_PRIVATE_KEY_PATH=str(materialize("APP_STORE_PRIVATE_KEY", work / "key.p8")),
                   MOBILE_RELEASE_APP_STORE_KEY_ID=secret("APP_STORE_KEY_ID"),
                   MOBILE_RELEASE_APP_STORE_ISSUER_ID=secret("APP_STORE_ISSUER_ID"),
                   MOBILE_RELEASE_IOS_IPA_PATH=str(source / "app.ipa"))
        lane = "testflight"
    run("bundle", "exec", "fastlane", platform, lane, cwd=assets, extra=env)


def main(stage, platform, identifier):
    require(platform in ("android", "ios") and stage in ("sign", "publish"), "Invalid operation")
    require(re.fullmatch(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+", identifier), "Invalid app ID")
    source = Path("incoming").resolve()
    expected = {"app.apk", "app.aab"} if platform == "android" else {"app.ipa"}
    require({p.name for p in source.iterdir()} == expected and
            all(p.is_file() and not p.is_symlink() for p in source.iterdir()), "Unexpected artifact")
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        if stage == "publish":
            publish(platform, work, source, identifier)
            return
        output = Path("signed").absolute()
        output.mkdir()
        signer = android if platform == "android" else ios
        signer(work, source, output, identifier)


if __name__ == "__main__":
    main(*sys.argv[1:])
