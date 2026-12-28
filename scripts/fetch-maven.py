"""Materialize a reviewed Gradle SHA-256 inventory without evaluating build scripts."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen
import xml.etree.ElementTree as ET


def artifacts(path):
    for component in ET.parse(path).findall(".//{*}component"):
        group, name, version = (component.attrib[k] for k in ("group", "name", "version"))
        for artifact in component.findall("{*}artifact"):
            filename = artifact.attrib["name"]
            parts = [*group.split("."), name, version, filename]
            if not all(re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9+_.-]*", part) for part in parts):
                raise ValueError("Invalid Maven coordinate")
            hashes = artifact.findall("{*}sha256")
            if len(hashes) != 1 or not re.fullmatch("[a-f0-9]{64}", hashes[0].attrib["value"]):
                raise ValueError(f"Expected a single SHA-256 for {filename}")
            # Gradle module metadata may rename the downloaded AAR in its local cache.
            if filename.endswith(".aar") and not filename.startswith(f"{name}-{version}"):
                parts[-1] = f"{name}-{version}.aar"
            if filename == f"{name}-metadata-{version}-all.jar":
                parts[-1] = f"{name}-{version}-all.jar"
            yield Path(*parts), hashes[0].attrib["value"]


def fetch(item):
    path, expected = item
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == expected:
        return
    google = "https://dl.google.com/dl/android/maven2/"
    central = "https://repo.maven.apache.org/maven2/"
    origins = [central, google]
    if path.parts[0] == "androidx" or path.parts[:2] == ("com", "android") or path.parts[:3] in (
            ("com", "google", "android"), ("com", "google", "firebase")):
        origins.reverse()
    origins.append("https://plugins.gradle.org/m2/")
    if path.parts[:2] == ("io", "flutter"):
        origins = ["https://storage.googleapis.com/download.flutter.io/"]
    path.parent.mkdir(parents=True, exist_ok=True)
    mismatch = False
    for origin in origins:
        for attempt in range(3):
            try:
                with urlopen(origin + path.as_posix(), timeout=90) as response:
                    data = response.read()
                if hashlib.sha256(data).hexdigest() != expected:
                    # Plugin marker POMs may differ between Central and the portal.
                    if path.name.endswith(".pom") and path.parts[-3].endswith(".gradle.plugin"):
                        mismatch = True
                        break
                    raise ValueError(f"Checksum mismatch: {path}")
                path.write_bytes(data)
                return
            except (URLError, TimeoutError) as error:
                if isinstance(error, HTTPError) and error.code == 404:
                    break
                if attempt == 2:
                    raise
                time.sleep(2 ** attempt)
    if mismatch:
        raise ValueError(f"Checksum mismatch: {path}")
    raise ValueError(f"Missing artifact: {path}")


if __name__ == "__main__":
    files = list(artifacts(sys.argv[1]))
    if not files:
        raise ValueError("Empty Maven inventory")
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(fetch, files))
    print(f"Verified {len(files)} Maven files")
