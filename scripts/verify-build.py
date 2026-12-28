"""Inspect unsigned packages on a fresh runner. Never execute code from the app."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import stat
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def exact(actual, expected, what):
    different = set(actual) ^ set(expected)
    if different:
        print(f"{what}: {len(different)} differences", file=sys.stderr)
        for item in sorted(different)[:8]:
            print("  " + re.sub(r"[^a-zA-Z0-9./_ -]", "-", str(item))[:180],
                  file=sys.stderr)
        raise ValueError(what)


def locked_library(name, version, checksum):
    require(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_-]+", name) and
            isinstance(version, str) and re.fullmatch(r"\d+\.\d+\.\d+[-+.\w]*", version),
            "Invalid registry coordinate")
    require(isinstance(checksum, str) and re.fullmatch("[a-f0-9]{64}", checksum),
            "Missing dependency SHA-256")
    return {"type": "library", "name": name, "version": version,
            "hashes": [{"alg": "SHA-256", "content": checksum}]}


def check_archives(stack, components):
    from urllib.request import urlopen

    require(stack in ("flutter", "jirau"), "Registry check requires Flutter or Jirau")
    for component in components:
        if "group" in component or not component.get("hashes"):
            continue  # Maven and SwiftPM have separate verification paths.
        name, version = component["name"], component["version"]
        if stack == "flutter":
            url = f"https://pub.dev/api/archives/{name}-{version}.tar.gz"
        else:
            url = f"https://static.crates.io/crates/{name}/{name}-{version}.crate"
        checksum = hashlib.sha256()
        with urlopen(url, timeout=60) as archive:
            while chunk := archive.read(1024 * 1024):
                checksum.update(chunk)
        require(checksum.hexdigest() == component["hashes"][0]["content"],
                f"Registry checksum mismatch: {name}-{version}")


def cargo_inventory(text):
    import tomllib

    packages = tomllib.loads(text)["package"]
    require(packages, "Empty Cargo lock")
    for package in packages:
        if "source" not in package:
            require("checksum" not in package, "Invalid local Cargo package")
            continue  # Workspace/path crates must be reviewed with the source.
        require(package["source"] == "registry+https://github.com/rust-lang/crates.io-index",
                "Unsupported Cargo source")
        yield locked_library(package["name"], package["version"], package.get("checksum"))


def pub_inventory(text):
    import yaml

    class LockLoader(yaml.SafeLoader):
        def construct_mapping(self, node, deep=False):
            mapping = super().construct_mapping(node, deep)
            require(len(mapping) == len(node.value), "Duplicate Pub lock key")
            return mapping

    packages = yaml.load(text, Loader=LockLoader)["packages"]
    require(isinstance(packages, dict) and packages, "Empty Pub lock")
    for name, entry in packages.items():
        desc = entry["description"]
        if entry["source"] == "sdk":
            require(desc == "flutter", "Unexpected Pub SDK")
            continue
        require(entry["source"] == "hosted" and desc["url"] == "https://pub.dev"
                and desc["name"] == name, "Unsupported Pub source")
        yield locked_library(name, entry["version"], desc.get("sha256"))


def bun_inventory(text, policy):
    # Bun's text lock permits trailing commas. Preserve commas inside JSON strings.
    text = re.sub(r'"(?:\\.|[^"\\])*"|,(?=\s*[\]}])',
                  lambda match: "" if match[0] == "," else match[0], text)
    packages = json.loads(text)["packages"]
    require(packages, "Empty Bun lock")
    seen = set()
    for entry in packages.values():
        name, version = entry[0].rsplit("@", 1)
        if version.startswith("workspace:"):
            require(version[10:] in policy["workspaces"], "Unexpected workspace")
            continue
        require(re.fullmatch(r"\d+\.\d+\.\d+[-+.\w]*", version) and
                entry[-1].startswith("sha512-"), "Unpinned Bun package")
        checksum = base64.b64decode(entry[-1][7:], validate=True)
        require(len(checksum) == 64, "Invalid Bun integrity")
        if (name, version, checksum) not in seen:
            yield {"type": "library", "name": name, "version": version,
                   "hashes": [{"alg": "SHA-512", "content": checksum.hex()}]}
            seen.add((name, version, checksum))


def inventory(root, platform, policy):
    components = []
    files = {}

    def load(filename):
        path = root / filename
        require(path.resolve().is_relative_to(root.resolve()) and not path.is_symlink(), "Invalid lock path")
        files[filename] = digest(path)
        return path.read_text()

    stack = policy.get("stack", "nitroui")
    require(stack in ("nitroui", "flutter", "jirau", "native"), "Unknown build stack")
    if stack == "nitroui":
        components.extend(bun_inventory(load("bun.lock"), policy))
    elif stack in ("flutter", "jirau"):
        lock, parse = (("pubspec.lock", pub_inventory) if stack == "flutter"
                       else ("Cargo.lock", cargo_inventory))
        text = load(lock)
        require(files[lock] == policy["lockSha256"], "Dependency lock mismatch")
        components.extend(parse(text))
    if platform == "ios":
        if policy["swiftLock"] is None:
            require(stack != "nitroui" and policy["swiftPins"] == {}
                    and not any(root.rglob("Package.resolved")), "Unexpected Swift dependencies")
            return components, files
        pins = json.loads(load(policy["swiftLock"]))["pins"]
        expected = policy["swiftPins"]
        exact([p["identity"] for p in pins], expected, "Swift packages")
        for pin in pins:
            require(pin["state"]["revision"] == expected[pin["identity"]] and
                    re.fullmatch("[a-f0-9]{40}", pin["state"]["revision"]), "Swift revision mismatch")
            components.append({"type": "library", "name": pin["identity"],
                               "version": pin["state"]["revision"]})
    else:
        android = policy.get("androidRoot", "android")
        require(android in (".", "android"), "Invalid Android project root")
        wrapper = str(Path(android) / "gradle/wrapper/gradle-wrapper.jar")
        require(not (root / wrapper).is_symlink() and
                (root / wrapper).resolve().is_relative_to(root.resolve()), "Invalid wrapper path")
        files[wrapper] = digest(root / wrapper)
        require(files[wrapper] == policy["wrapperSha256"], "Unexpected Gradle wrapper")
        props = load(wrapper.removesuffix(".jar") + ".properties")
        require([line for line in props.splitlines() if line.startswith("distributionSha256Sum=")]
                == ["distributionSha256Sum=" + policy["distributionSha256"]], "Unpinned Gradle distribution")
        xml = ET.fromstring(load(policy["mavenLock"]))
        modules = xml.findall(".//{*}component")
        require(modules, "Empty Gradle verification metadata")
        for module in modules:
            group, name, version = (module.attrib[k] for k in ("group", "name", "version"))
            require(not re.search(r"\+|SNAPSHOT|latest\.|[\[\](,)]", version), "Dynamic Maven version")
            for artifact in module.findall("{*}artifact"):
                checksums = artifact.findall("{*}sha256")
                require(len(checksums) == 1 and re.fullmatch("[a-f0-9]{64}", checksums[0].attrib["value"]),
                        "Missing Maven checksum")
                components.append({"type": "library", "group": group, "name": artifact.attrib["name"],
                                   "version": version, "hashes": [{"alg": "SHA-256",
                                   "content": checksums[0].attrib["value"]}]})
    return components, files


def contents(path):
    # Ignore ZIP ordering, compression and timestamps, never executable bytes.
    hashes = {}
    total = 0
    with zipfile.ZipFile(path) as archive:
        for item in archive.infolist():
            name = item.filename
            total += item.file_size
            require(total <= 2**31 and not stat.S_ISLNK(item.external_attr >> 16)
                    and name not in hashes and "\\" not in name and not name.startswith("/")
                    and ".." not in name.split("/"), "Unsafe package")
            if not item.is_dir():
                hashes[name] = hashlib.sha256(archive.read(item)).hexdigest()
    require(hashes, "Empty package")
    return hashes


def check_manifest(xml, policy, number):
    ns = "{http://schemas.android.com/apk/res/android}"
    root = ET.fromstring(xml)
    require(root.get("package") == policy["identifier"] and root.get(ns + "versionCode") == number,
            "Unexpected Android package or build number")
    permissions = [e.attrib[ns + "name"] for e in root if e.tag.startswith("uses-permission")]
    exact(permissions, policy["permissions"], "Android permissions")
    app = root.find("application")
    require(app is not None and app.get(ns + "debuggable", "false") == "false", "Debuggable/missing app")
    components = []
    for node in app:
        if node.tag in ("activity", "activity-alias", "service", "provider", "receiver"):
            components.append(":".join([node.tag, node.attrib[ns + "name"],
                                        node.get(ns + "exported", ""), node.get(ns + "permission", "")]))
    exact(components, policy["components"], "Android components")


def inspect(path, entries, policy, number):
    if path.suffix == ".ipa":
        plists = [p for p in entries if re.fullmatch(r"Payload/[^/]+\.app/Info.plist", p)]
        require(len(plists) == 1, "Expected a single app")
        with zipfile.ZipFile(path) as archive:
            info = plistlib.loads(archive.read(plists[0]))
        require(info["CFBundleIdentifier"] == policy["identifier"] and
                str(info["CFBundleVersion"]) == number, "Unexpected iOS app or build number")
        exact([k for k in info if "UsageDescription" in k], policy["usage"], "iOS privacy keys")
        exact(info.get("UIBackgroundModes", []), policy.get("backgroundModes", []), "Background modes")
        embedded = {p for name in entries for p in name.split("/")[2:]
                    if p.endswith((".framework", ".dylib", ".appex", ".app", ".xpc"))}
        exact(embedded, policy["embedded"], "iOS embedded code")
        return
    if path.suffix == ".apk":
        command = ["apkanalyzer", "manifest", "print", path]
        prefix = ""
    else:
        command = ["java", "-jar", os.environ["BUNDLETOOL"], "dump", "manifest", f"--bundle={path}"]
        prefix = "base/"
        require(not any(k.endswith("/manifest/AndroidManifest.xml") and not k.startswith(prefix)
                        for k in entries), "Unexpected feature module")
    check_manifest(subprocess.check_output(command, timeout=90), policy, number)
    libraries = {k for k in entries if k.endswith(".so")}
    if "librariesByAbi" in policy or "apkLibrariesByAbi" in policy:
        require("abis" not in policy and "libraries" not in policy, "Ambiguous library policy")
        by_abi = policy["librariesByAbi"]
        if path.suffix == ".apk":
            by_abi = policy.get("apkLibrariesByAbi", by_abi)
    else:
        by_abi = dict.fromkeys(policy["abis"], policy["libraries"])
    expected = {f"{prefix}lib/{abi}/{lib}" for abi, names in by_abi.items() for lib in names}
    exact(libraries, expected, "Native libraries")
    exact([k for k in entries if k.endswith((".dex", ".js", ".jar", ".apk"))],
          [prefix + ("dex/" if prefix and k.endswith(".dex") else "") + k
           for k in policy["executables"]],
          "Android executable files")


def write(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def verify(args):
    policy = json.loads((args.app / "release-policy.json").read_text())
    components, locks = inventory(args.app, args.platform, policy)
    if args.check_archives:
        check_archives(policy.get("stack"), components)
    if not args.primary:
        require(not (args.repeat or args.inspect or args.sbom or args.provenance),
                "Package validation requires primary input")
        print(f"Checked {len(components)} dependency entries")
        return
    require(args.number and args.number.isdigit(), "Missing build number")
    names = ["app.ipa"] if args.platform == "ios" else ["app.aab", "app.apk"]
    outputs = {}
    comparisons = {}
    for directory in (args.primary, args.repeat):
        if directory:
            exact([p.name for p in directory.iterdir()], names, "Artifact files")
    for name in names:
        path = args.primary / name
        require(path.is_file() and not path.is_symlink(), "Invalid package")
        data = contents(path)
        if args.inspect:
            inspect(path, data, policy[args.platform], args.number)
        outputs[name] = digest(path)
        if args.repeat:
            other = args.repeat / name
            copy = contents(other)
            exact(data.items(), copy.items(), f"{name} reproducibility")
            comparisons[name] = digest(other)
    args.report.mkdir(exist_ok=True)
    if args.sbom:
        write(args.report / "sbom.cdx.json", {"bomFormat": "CycloneDX", "specVersion": "1.5",
                                             "version": 1, "components": components})
    if args.provenance:
        write(args.report / "provenance.json", {
            "repository": os.getenv("GITHUB_REPOSITORY"), "commit": os.getenv("GITHUB_SHA"),
            "run": os.getenv("GITHUB_RUN_ID"), "attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
            "platform": args.platform, "buildNumber": args.number,
            "artifact": os.getenv("PRIMARY"), "repeatArtifact": os.getenv("REPEAT"),
            "verifierSha256": digest(Path(__file__)),
            "policySha256": digest(args.app / "release-policy.json"), "inputsSha256": locks,
            "inspected": args.inspect, "registryArchivesChecked": args.check_archives,
            "unsignedSha256": outputs, "repeatSha256": comparisons,
        })
    print(f"Inspected: {args.inspect}; matched repeat: {bool(args.repeat)}; dependencies: {len(components)}")
    for name, checksum in outputs.items():
        print(f"- {name}: `{checksum}`")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("platform", choices=("android", "ios"))
    parser.add_argument("--app", type=Path, default=Path("."))
    parser.add_argument("--primary", type=Path)
    parser.add_argument("--repeat", type=Path)
    parser.add_argument("--number")
    parser.add_argument("--report", type=Path, default=Path("evidence"))
    for flag in ("inspect", "sbom", "provenance", "check-archives"):
        parser.add_argument("--" + flag, action="store_true")
    verify(parser.parse_args())
