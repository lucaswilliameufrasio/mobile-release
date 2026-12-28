import base64
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

spec = importlib.util.spec_from_file_location("release", Path(__file__).with_name("isolated-release.py"))
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class IsolatedRelease(unittest.TestCase):
    def test_env_is_allowlisted(self):
        with patch.dict(os.environ, {"GITHUB_ENV": "not-allowed", "MOBILE_RELEASE_GOOGLE_PLAY_JSON_BASE64": "dummy"}):
            values = release.run("env", extra={"STORE_PASS": "fixture"})
            self.assertNotIn(b"GITHUB_ENV", values)
            self.assertNotIn(b"MOBILE_RELEASE_", values)
            self.assertIn(b"STORE_PASS=fixture", values)

    def test_unsafe_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("../key", "META-INF/KEY.RSA", "/Payload/app"):
                path = Path(tmp) / "app.zip"
                with zipfile.ZipFile(path, "w") as z:
                    z.writestr(name, b"fixture")
                with self.assertRaises(SystemExit):
                    release.check_zip(path)

    def test_android_resources_are_case_sensitive(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "app.apk"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("res/1N.xml", b"1")
                z.writestr("res/1n.xml", b"2")
            release.check_zip(path)
            with self.assertRaises(SystemExit):
                release.check_zip(path.rename(path.with_suffix(".ipa")))

    def test_internal_only(self):
        dummy = base64.b64encode(b"fixture").decode()
        with patch.dict(os.environ, {
            "MOBILE_RELEASE_GOOGLE_PLAY_JSON_BASE64": dummy,
            "MOBILE_RELEASE_APP_STORE_PRIVATE_KEY_BASE64": dummy,
            "MOBILE_RELEASE_APP_STORE_KEY_ID": "key",
            "MOBILE_RELEASE_APP_STORE_ISSUER_ID": "issuer",
            "MOBILE_RELEASE_ANDROID_KEYSTORE_PASSWORD": "unused",
        }), tempfile.TemporaryDirectory() as tmp:
            for platform, lane in [("android", "play"), ("ios", "testflight")]:
                with patch.object(subprocess, "check_output") as upload:
                    release.publish(platform, Path(tmp), Path(tmp), "org.example.app")
                    args, kwargs = upload.call_args
                    self.assertEqual(args[0], ("bundle", "exec", "fastlane", platform, lane))
                    env = kwargs["env"]
                    self.assertNotIn("MOBILE_RELEASE_ANDROID_KEYSTORE_PASSWORD", env)
                    if platform == "android":
                        self.assertEqual(env["MOBILE_RELEASE_ANDROID_TRACK"], "internal")
                        self.assertNotIn("MOBILE_RELEASE_APP_STORE_KEY_ID", env)
                    else:
                        self.assertNotIn("MOBILE_RELEASE_GOOGLE_PLAY_JSON_PATH", env)
                    self.assertFalse(any(key.endswith("_BASE64") for key in env))


if __name__ == "__main__":
    unittest.main()
