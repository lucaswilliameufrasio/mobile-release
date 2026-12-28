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
                                       sbom=True, provenance=True)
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

    def test_maven_published_name(self):
        path = self.args.app / "verification.xml"
        checksum = "a" * 64
        path.write_text('<components><component group="com.example" name="lib-android" version="1">'
                        f'<artifact name="lib-release.aar"><sha256 value="{checksum}"/>'
                        '</artifact></component></components>')
        self.assertEqual(list(mirror["artifacts"](path)),
                         [(Path("com/example/lib-android/1/lib-android-1.aar"), checksum)])


if __name__ == "__main__":
    unittest.main()
