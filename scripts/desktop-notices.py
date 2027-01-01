"""Build the third-party notices from the exact desktop build inputs."""

import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from concurrent.futures import ThreadPoolExecutor
from importlib import metadata
from pathlib import Path, PurePosixPath
from urllib.error import URLError
from urllib.parse import quote, urlparse
from urllib.request import urlopen

PYTHON_RELEASE = "20251209"
PYTHON_ARCHIVES = {
    "linux": (
        "cpython-3.12.12+20251209-x86_64-unknown-linux-gnu-pgo+lto-full.tar.zst",
        "04cdb50b60123ba5684ad064770d186993ae0de65f9861e2d7d67c9e9a88c5d4",
    ),
    "win32": (
        "cpython-3.12.12+20251209-x86_64-pc-windows-msvc-pgo-full.tar.zst",
        "9fd8c385f49d6a6a260a580daf23ff132227e5e4f0147f8fb2b2766b32251c6a",
    ),
}
RUST_LICENSES = {
    "LICENSE-MIT": "b71bd43a069ca0641a9ecfe585ca7b3c53b5cc1608f8b68321168698e28b5ea1",
    "LICENSE-APACHE": "62c7a1e35f56406896d7aa7ca52d0cc0d272ac022b5d2796e7d6905db8a3636a",
    "COPYRIGHT": "172020dbfd5b53a226dfde77616190a48dcff519b0bc0e6deb91a8450782c4af",
}
DOCUMENT_NAMES = (
    "LICENSE",
    "LICENCE",
    "COPYING",
    "COPYRIGHT",
    "NOTICE",
    "ACKNOWLEDGMENT",
    "ACKNOWLEDGEMENT",
)


def is_notice(path):
    name = path.name.upper()
    return any(name.startswith(value) for value in DOCUMENT_NAMES)


def download(url, expected):
    for attempt in range(3):
        try:
            with urlopen(url, timeout=45) as response:
                data = response.read()
            break
        except (URLError, TimeoutError):
            if attempt == 2:
                raise
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"Source archive checksum mismatch: {url}")
    return data


def copy_archive_notices(data, destination):
    copied = []
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        for member in archive:
            path = PurePosixPath(member.name)
            if not member.isfile() or not is_notice(path) or len(path.parts) < 2:
                continue
            relative = PurePosixPath(*path.parts[1:])
            if (
                path.is_absolute()
                or ".." in path.parts
                or "\\" in str(path)
                or ":" in str(path)
            ):
                raise ValueError(f"Invalid notice path: {member.name}")
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(member) as source, target.open("wb") as output:
                shutil.copyfileobj(source, output)
            copied.append(str(relative))
    return copied


def bundled_python(output):
    if sys.version_info[:3] != (3, 12, 12):
        raise ValueError(
            "Update desktop Python notice sources for the new Python version"
        )
    name, digest = PYTHON_ARCHIVES[sys.platform]
    release = f"https://github.com/astral-sh/python-build-standalone/releases/tag/{PYTHON_RELEASE}"
    url = release.replace("/tag/", "/download/") + "/" + quote(name)
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        source = work / name
        source.write_bytes(download(url, digest))
        subprocess.run(
            [
                "tar",
                "-xf",
                str(source),
                "-C",
                str(work),
                "python/PYTHON.json",
                "python/licenses",
            ],
            check=True,
        )
        shutil.copytree(work / "python/licenses", output / "CPython")
        build = work / "python/PYTHON.json"
        shutil.copyfile(build, output / "CPython/build.json")

    return f"CPython 3.12.12 and bundled libraries — {release} ({name})"


def wheel_notices(file_paths, modules, output):
    used = {Path(path).resolve() for path in file_paths}
    packages = metadata.packages_distributions()
    imported = {name for module in modules for name in packages.get(module, ())}
    entries = []
    sboms = []
    for wheel in sorted(
        metadata.distributions(), key=lambda item: item.name.casefold()
    ):
        files = wheel.files or ()
        if wheel.name.lower() == "homemon" or (
            wheel.name not in imported
            and not any(wheel.locate_file(path).resolve() in used for path in files)
        ):
            continue
        destination = output / f"{wheel.name}-{wheel.version}"
        license_files = [
            path for path in files if is_notice(path) or "licenses" in path.parts
        ]
        if not license_files:
            raise ValueError(
                f"Missing wheel license files for {wheel.name} {wheel.version}"
            )
        for path in sorted(license_files):
            relative = (
                Path(*path.parts[1:])
                if path.parts[0].endswith(".dist-info")
                else Path(*path.parts)
            )
            if ".." in relative.parts or relative.is_absolute():
                continue
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(wheel.locate_file(path), target)
        entries.append(
            f"{wheel.name} {wheel.version} — https://pypi.org/project/{wheel.name}/{wheel.version}/#files"
        )
        for path in files:
            if "sboms" in path.parts and path.suffix == ".json":
                target = destination / "sboms" / path.name
                target.parent.mkdir(exist_ok=True)
                shutil.copyfile(wheel.locate_file(path), target)
                sboms.append(target)
    expected = {"alembic", "fastapi", "starlette", "uvicorn", "certifi", "cryptography"}
    indexed = {entry.split(" ", 1)[0].casefold() for entry in entries}
    if not expected.issubset(indexed) or not sboms:
        raise ValueError("Desktop wheel inventory is incomplete")
    return entries, sboms


def wheel_native_sources(sboms, output):
    archives = {}
    for path in sboms:
        for item in json.loads(path.read_text(encoding="utf-8")).get("components", []):
            name, version = item["name"], item.get("version")
            purl = item.get("purl", "")
            if purl.startswith("pkg:cargo/"):
                if name in {"r-efi", "wit-bindgen-rt"}:
                    continue  # UEFI and WASI dependencies are not built for these desktop targets.
                if not item.get("hashes"):
                    continue  # Local workspace crates are covered by the owning wheel's license.
                url = f"https://static.crates.io/crates/{name}/{name}-{version}.crate"
            elif purl.startswith("pkg:generic/openssl@"):
                url = next(
                    ref["url"]
                    for ref in item["externalReferences"]
                    if ref["type"] == "distribution"
                )
                if urlparse(url).netloc != "github.com" or not urlparse(
                    url
                ).path.startswith("/openssl/openssl/releases/download/"):
                    raise ValueError(f"Unexpected OpenSSL source: {url}")
                name = "OpenSSL"
            else:
                continue
            if not re.fullmatch(r"[a-zA-Z0-9_.+-]+", f"{name}-{version}"):
                raise ValueError(f"Unexpected component identifier: {purl}")
            checksums = {value["alg"]: value["content"] for value in item["hashes"]}
            digest = checksums["SHA-256"]
            if url in archives and archives[url][2] != digest:
                raise ValueError(f"Conflicting wheel checksums for {url}")
            archives[url] = (name, version, digest)

    def fetch(item):
        url, (name, version, digest) = item
        licenses = copy_archive_notices(
            download(url, digest), output / f"{name}-{version}"
        )
        if not licenses:
            raise ValueError(f"Missing native dependency license in {url}")
        return f"{name} {version} — {url}"

    with ThreadPoolExecutor(max_workers=12) as executor:
        return sorted(executor.map(fetch, archives.items()))


def ubuntu_notices(binary_paths, output):
    entries = set()
    for path in {Path(value) for value in binary_paths}:
        if not path.is_relative_to("/usr/lib") and not path.is_relative_to("/lib"):
            continue
        # Ubuntu's dpkg can own the spelling with or without the usr-merge prefix.
        owner = None
        alternate = (
            Path("/usr") / path.relative_to("/")
            if path.is_relative_to("/lib")
            else Path("/") / path.relative_to("/usr")
        )
        for candidate in (path, alternate, path.resolve()):
            result = subprocess.run(
                ["dpkg-query", "-S", str(candidate)], capture_output=True, text=True
            )
            if result.returncode == 0:
                owner = result.stdout.strip().split(": ", 1)[0]
                break
        if not owner:
            raise ValueError(f"No Ubuntu copyright provenance for {path}")
        record = subprocess.check_output(
            [
                "dpkg-query",
                "-W",
                "-f=${binary:Package}\t${Version}\t${source:Package}\t${source:Version}",
                owner,
            ],
            text=True,
        )
        package, version, source, source_version = record.split("\t")
        base = package.split(":")[0]
        target = output / base / "copyright"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(Path("/usr/share/doc") / base / "copyright", target)
        entries.add(
            f"{base} {version} — https://launchpad.net/ubuntu/+source/{source}/{quote(source_version)}"
        )
    if entries:
        shutil.copytree(
            "/usr/share/common-licenses",
            output / "common-licenses",
            ignore=shutil.ignore_patterns("README"),
        )
    return sorted(entries)


def main():
    manifest = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    desktop = Path(sys.argv[2])
    output = desktop / "Third-party licenses"
    if output.exists():
        shutil.rmtree(output)
    output.mkdir(parents=True)
    root = Path(__file__).resolve().parent.parent
    shutil.copyfile(root / "LICENSE", desktop / "LICENSE")
    entries = [bundled_python(output)]
    wheels, sboms = wheel_notices(
        manifest["files"], manifest["modules"], output / "Python packages"
    )
    entries.extend(wheels)
    entries.extend(wheel_native_sources(sboms, output / "Native wheel dependencies"))
    rust = output / "Rust standard library"
    rust.mkdir()
    for name, digest in RUST_LICENSES.items():
        url = f"https://raw.githubusercontent.com/rust-lang/rust/1.100.1/{name}"
        (rust / name).write_bytes(download(url, digest))
    entries.append(
        "Rust standard library 1.100.0 and 1.100.1 — "
        "https://github.com/rust-lang/rust/tags"
    )
    if sys.platform == "linux":
        entries.extend(ubuntu_notices(manifest["binaries"], output / "Ubuntu packages"))

    notice = (
        "HomeMon desktop third-party notices\n\n"
        "The HomeMon source is under the MIT License in LICENSE.\n"
        "Third-party components have their own terms in Third-party licenses.\n"
        "Source archives are available from the versioned upstream locations below.\n"
        "Wheel SBOMs are included where provided by their publishers. Some upstream\n"
        "license sets also cover build-time or optional components.\n\n"
        "Generated executables use PyInstaller 6.17.0 under its bootloader exception.\n"
        "https://pyinstaller.org/en/v6.17.0/license.html\n\n"
        + "\n".join(entries)
        + "\n"
    )
    (desktop / "THIRD-PARTY-NOTICES.txt").write_text(notice, encoding="utf-8")


if __name__ == "__main__":
    main()
