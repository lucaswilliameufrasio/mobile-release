import argparse
from pathlib import Path
import json
import plistlib
import runpy
import tempfile
import unittest
from unittest.mock import patch
import io
import os
import zipfile


verify = runpy.run_path(str(Path(__file__).with_name("verify-build.py")))
mirror = runpy.run_path(str(Path(__file__).with_name("fetch-maven.py")))
cache = runpy.run_path(str(Path(__file__).with_name("dependency-digest.py")))


class VerifyBuild(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.args = argparse.Namespace(platform="ios", app=root, number="42", primary=root / "first",
                                       repeat=root / "second", report=root / "evidence", inspect=True,
                                       sbom=True, provenance=True, check_archives=False)
        policy = {"workspaces": ["local"], "swiftLock": "Package.resolved",
                  "swiftPins": {"lib": "a" * 40},
                  "ios": {"identifier": "example.test", "usage": [], "embedded": []}}
        (root / "release-policy.json").write_text(json.dumps(policy))
        (root / "bun.lock").write_text('{"packages":{"a":["a@workspace:local"],},}')
        (root / "Package.resolved").write_text(json.dumps({"pins": [
            {"identity": "lib", "state": {"revision": "a" * 40}}]}))
        for directory in (self.args.primary, self.args.repeat):
            directory.mkdir()
            with zipfile.ZipFile(directory / "app.ipa", "w") as z:
                z.writestr("Payload/App.app/Info.plist", plistlib.dumps({
                    "CFBundleIdentifier": "example.test", "CFBundleVersion": "42"}))
                z.writestr("Payload/App.app/App", b"code")

    def test_report(self):
        verify["verify"](self.args)
        data = json.loads((self.args.report / "provenance.json").read_text())
        self.assertEqual(data["unsignedSha256"], data["repeatSha256"])
        self.assertIn("CycloneDX", (self.args.report / "sbom.cdx.json").read_text())

    def test_added_payload(self):
        with zipfile.ZipFile(self.args.repeat / "app.ipa", "a") as z:
            z.writestr("Payload/App.app/extra", b"extra")
        with self.assertRaisesRegex(ValueError, "reproducibility"):
            verify["verify"](self.args)

    def test_added_framework(self):
        with zipfile.ZipFile(self.args.primary / "app.ipa", "a") as z:
            z.writestr("Payload/App.app/Frameworks/extra.dylib", b"extra")
        with self.assertRaisesRegex(ValueError, "embedded"):
            verify["verify"](self.args)

    def test_unpinned_package(self):
        (self.args.app / "bun.lock").write_text('{"packages":{"a":["a@latest"]}}')
        with self.assertRaisesRegex(ValueError, "Unpinned"):
            verify["verify"](self.args)

    def test_native_no_package_manager(self):
        root = self.args.app
        clean = root / "native"
        clean.mkdir()
        policy = {"stack": "native", "swiftLock": None, "swiftPins": {}}
        self.assertEqual(verify["inventory"](clean, "ios", policy), ([], {}))
        with self.assertRaisesRegex(ValueError, "Swift dependencies"):
            verify["inventory"](root, "ios", policy)
        with self.assertRaisesRegex(ValueError, "Unknown build stack"):
            verify["inventory"](clean, "ios", dict(policy, stack="typo"))

    def test_stack_locks(self):
        for stack, name, text in [
            ("jirau", "Cargo.lock", '''
[[package]]
name = "local"
version = "1"
[[package]]
name = "example"
version = "1.0.0"
source = "registry+https://github.com/rust-lang/crates.io-index"
checksum = "HASH"
'''),
            ("flutter", "pubspec.lock", '''
packages:
  flutter:
    source: sdk
    description: flutter
  example:
    source: hosted
    version: "1.0.0"
    description: {name: example, url: "https://pub.dev", sha256: "HASH"}
''')]:
            with self.subTest(stack=stack):
                root = self.args.app / stack
                root.mkdir()
                path = root / name
                path.write_text(text.replace("HASH", "a" * 64))
                policy = {"stack": stack, "lockSha256": verify["digest"](path),
                          "swiftLock": None, "swiftPins": {}}
                components, files = verify["inventory"](root, "ios", policy)
                self.assertEqual(files, {name: policy["lockSha256"]})
                self.assertEqual([c["name"] for c in components], ["example"])
                self.assertEqual(components[0]["hashes"][0]["content"], "a" * 64)
                path.write_text(text)
                with self.assertRaisesRegex(ValueError, "lock mismatch"):
                    verify["inventory"](root, "ios", policy)
                policy["lockSha256"] = verify["digest"](path)
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    verify["inventory"](root, "ios", policy)

    def test_other_sources(self):
        with self.assertRaisesRegex(ValueError, "Cargo source"):
            list(verify["cargo_inventory"]('[[package]]\nsource = "git+https://example.org"'))
        with self.assertRaisesRegex(ValueError, "Pub source"):
            list(verify["pub_inventory"]("packages: {lib: {source: path, description: local}}"))
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            list(verify["pub_inventory"]("packages: {lib: {}, lib: {}}"))

    def test_registry_archive_drift(self):
        lib = verify["locked_library"]("lib", "1.0.0", verify["digest"](self.args.app / "bun.lock"))
        with patch("urllib.request.urlopen", return_value=io.BytesIO(b"unexpected")):
            with self.assertRaisesRegex(ValueError, "Registry checksum"):
                verify["check_archives"]("jirau", [lib])
        with self.assertRaisesRegex(ValueError, "coordinate"):
            verify["locked_library"]("../other", "1.0.0", "a" * 64)

    def test_abi_specific_libraries(self):
        policy = {"identifier": "example.test", "components": [], "permissions": [],
                  "executables": ["classes.dex"], "librariesByAbi": {"arm64-v8a": ["libcore.so"]}}
        xml = b'''<manifest xmlns:android="http://schemas.android.com/apk/res/android"
            package="example.test" android:versionCode="42"><application/></manifest>'''
        files = ["classes.dex", "lib/arm64-v8a/libcore.so"]
        with patch("subprocess.check_output", return_value=xml):
            verify["inspect"](Path("app.apk"), files, policy, "42")
            with self.assertRaisesRegex(ValueError, "Native libraries"):
                verify["inspect"](Path("app.apk"), files + ["lib/x86/libcore.so"], policy, "42")
            policy["apkLibrariesByAbi"] = {"arm64-v8a": ["libcore.so"], "mips": ["libjna.so"]}
            verify["inspect"](Path("app.apk"), files + ["lib/mips/libjna.so"], policy, "42")
            with patch.dict(os.environ, {"BUNDLETOOL": "tool.jar"}):
                bundle = ["base/dex/classes.dex", "base/lib/arm64-v8a/libcore.so"]
                verify["inspect"](Path("app.aab"), bundle, policy, "42")
                with self.assertRaisesRegex(ValueError, "Native libraries"):
                    verify["inspect"](Path("app.aab"), bundle + ["base/lib/mips/libjna.so"], policy, "42")

    def test_permission_change(self):
        xml = """<manifest xmlns:android="http://schemas.android.com/apk/res/android"
            package="example.test" android:versionCode="42">
            <uses-permission android:name="android.permission.RECORD_AUDIO"/>
            <application/></manifest>"""
        with self.assertRaisesRegex(ValueError, "permissions"):
            verify["check_manifest"](xml, {"identifier": "example.test", "permissions": []}, "42")

    def test_wrong_build(self):
        self.args.number = "41"
        with self.assertRaisesRegex(ValueError, "build number"):
            verify["verify"](self.args)

    def test_cache_drift(self):
        path = self.args.app / "bun.lock"
        before = cache["tree_hash"]([self.args.app])
        path.write_text("changed")
        self.assertNotEqual(before, cache["tree_hash"]([self.args.app]))

    def test_bad_maven_source(self):
        path = self.args.app / "verification.xml"
        path.write_text('<components><component group="com.example" name="lib" version="1">'
                        '<artifact name="../outside.jar"/></component></components>')
        with self.assertRaisesRegex(ValueError, "coordinate"):
            list(mirror["artifacts"](path))

    def test_maven_mismatch(self):
        previous = Path.cwd()
        self.addCleanup(os.chdir, previous)
        os.chdir(self.args.app)
        path = Path("com/example/lib/1/lib.jar")
        with patch.dict(mirror["fetch"].__globals__, {"urlopen": lambda *a, **kw: io.BytesIO(b"changed")}):
            with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
                mirror["fetch"]((path, "0" * 64))
        self.assertFalse(path.exists())

    def test_flutter_engine_origin(self):
        path = Path("io/flutter/flutter_embedding_release/1/lib.jar")
        previous = Path.cwd()
        self.addCleanup(os.chdir, previous)
        os.chdir(self.args.app)
        with patch.dict(mirror["fetch"].__globals__, {"urlopen": self.flutter_response}):
            mirror["fetch"]((path, verify["digest"](Path("bun.lock"))))
        self.assertEqual(path.read_bytes(), Path("bun.lock").read_bytes())

    def flutter_response(self, url, timeout):
        self.assertEqual(url, "https://storage.googleapis.com/download.flutter.io/"
                         "io/flutter/flutter_embedding_release/1/lib.jar")
        return io.BytesIO(Path("bun.lock").read_bytes())

    def test_maven_published_name(self):
        path = self.args.app / "verification.xml"
        checksum = "a" * 64
        path.write_text('<components><component group="com.example" name="lib-android" version="1">'
                        f'<artifact name="lib-release.aar"><sha256 value="{checksum}"/>'
                        '</artifact></component></components>')
        self.assertEqual(list(mirror["artifacts"](path)),
                         [(Path("com/example/lib-android/1/lib-android-1.aar"), checksum)])

    def test_kotlin_metadata_name(self):
        path = self.args.app / "verification.xml"
        checksum = "a" * 64
        path.write_text('<components><component group="org.test" name="lib" version="1">'
                        '<artifact name="lib-metadata-1-all.jar"><sha256 value="'
                        + checksum + '"/></artifact></component></components>')
        self.assertEqual(list(mirror["artifacts"](path)),
                         [(Path("org/test/lib/1/lib-1-all.jar"), checksum)])

    def test_plugin_marker_requires_matching_origin(self):
        previous = Path.cwd()
        self.addCleanup(os.chdir, previous)
        os.chdir(self.args.app)
        path = Path("org/example/example.gradle.plugin/1/marker.pom")
        data = Path("bun.lock").read_bytes()
        def download(url, timeout):
            return io.BytesIO(data if url.startswith("https://plugins.gradle.org/") else b"other")
        with patch.dict(mirror["fetch"].__globals__, {"urlopen": download}):
            with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
                mirror["fetch"]((path, "0" * 64))
            self.assertFalse(path.exists())
            mirror["fetch"]((path, verify["digest"](Path("bun.lock"))))
            self.assertEqual(path.read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
