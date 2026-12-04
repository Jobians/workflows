#!/usr/bin/env python3
"""Usage: termux_archive.py <arch> <package> [<package> ...]

For each package, saves into archive/<package>/<version>/:
  - the package .deb
  - <package>_<version>_<arch>-deps.zip with the .deb of every dependency
    (current versions from the official repo) and a manifest.txt
"""
import hashlib
import os
import re
import sys
import tempfile
import urllib.request
import zipfile

BASE = "https://packages.termux.dev/apt/termux-main"


def load_index(arch):
    # Download the repo's package list and turn it into {name: fields}
    url = f"{BASE}/dists/stable/main/binary-{arch}/Packages"
    text = urllib.request.urlopen(url).read().decode()
    index = {}
    for block in text.split("\n\n"):
        fields = {}
        for line in block.splitlines():
            if line and not line[0].isspace() and ": " in line:
                key, value = line.split(": ", 1)
                fields[key] = value
        if "Package" in fields:
            index[fields["Package"]] = fields
    return index


def parse_depends(value):
    # "a (>= 1), b | c" -> [["a"], ["b", "c"]]
    groups = []
    for group in value.split(","):
        if group.strip():
            options = [re.sub(r"\(.*?\)", "", o).strip() for o in group.split("|")]
            groups.append(options)
    return groups


def resolve(index, name):
    # Follow Depends lines until no new packages show up
    seen = set()
    missing = []
    stack = [name]
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        for options in parse_depends(index[current].get("Depends", "")):
            if any(o in seen for o in options):
                continue
            choice = next((o for o in options if o in index), None)
            if choice:
                stack.append(choice)
            else:
                missing.append(options[0])
    seen.discard(name)
    return sorted(seen), missing


def download(fields, folder):
    # Download one .deb and check its SHA256 against the index
    url = f"{BASE}/{fields['Filename']}"
    path = os.path.join(folder, os.path.basename(fields["Filename"]))
    urllib.request.urlretrieve(url, path)
    digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
    if digest != fields["SHA256"]:
        raise RuntimeError(f"Checksum mismatch: {path}")
    return path


def archive(index, arch, name):
    fields = index[name]
    version = fields["Version"].replace(":", "-")
    out = os.path.join("archive", name, version)
    os.makedirs(out, exist_ok=True)

    deb = download(fields, out)
    print(f"{name} {fields['Version']}: {os.path.basename(deb)}")

    deps, missing = resolve(index, name)
    zip_path = os.path.join(out, f"{name}_{version}_{arch}-deps.zip")
    with tempfile.TemporaryDirectory() as tmp:
        manifest = []
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as z:
            for dep in deps:
                path = download(index[dep], tmp)
                z.write(path, os.path.basename(path))
                manifest.append(f"{dep} {index[dep]['Version']}")
            z.writestr("manifest.txt", "\n".join(manifest) + "\n")
    print(f"  dependencies: {len(deps)}")
    if missing:
        print(f"  not in repo (skipped): {', '.join(sorted(set(missing)))}")


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    arch, names = sys.argv[1], sys.argv[2:]
    index = load_index(arch)
    for name in names:
        if name not in index:
            print(f"{name}: not in repo index, skipped")
            continue
        archive(index, arch, name)


if __name__ == "__main__":
    main()
