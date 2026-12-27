"""Install or verify a private Blender MCP bundle. Never starts a scene."""
import hashlib
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path("/workspace/ChenxiangTools")
BUNDLE = "Blender-MCP-5.3.1.zip"
ZIP_SHA = "aaacba521f9faa5e51ba1c16a5c0976e7380e96319c275bbcba00efb3e4b1d15"
EMBEDDED_SHA = "9118a66772b2c82d60b506a1aab98a233659fc233e1dae6837fdde813f04cccd"
ARCHIVE_SHA = "32949925325bb85ee4273ea4c05841aa7abad81c5549c1543409f6824bc182fe"
ARCHIVE = "blender-5.3.1-linux-x64.tar.xz"
COMMANDS = ("start", "selfcheck", "call", "stop")
RECEIPT = ".cloud-bundle-sha256"


def require(ok, detail):
    if not ok:
        raise RuntimeError(detail)


def check_digest(path, expected):
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    require(actual == expected, f"SHA-256 mismatch: {path.name}")


def run(root, *args):
    subprocess.run(args, cwd=root, check=True, stdin=subprocess.DEVNULL)


def preflight():
    require(sys.version_info >= (3, 11), "Python 3.11+ required")
    require(sys.platform == "linux" and os.uname().machine == "x86_64",
            "Requires a Linux x86_64 cloud workspace")
    for name in ("curl", "tar", "xz", "base64", "node", "npm", "openssl",
                 "xauth", "xdpyinfo", "import", "identify", "dpkg-deb",
                 "flock", "sha256sum", "bash", "mv"):
        require(shutil.which(name), f"Missing prerequisite: {name}")
    node = subprocess.check_output(["node", "--version"], text=True)
    require(int(node.removeprefix("v").split(".")[0]) >= 20, "Node.js >= 20 required")


def executables(root):
    for name in COMMANDS:
        path = root / name
        require(path.is_file() and os.access(path, os.X_OK), f"Missing executable: {name}")


def verify(root):
    require(root.is_dir() and not root.is_symlink(), "Refusing unknown destination")
    executables(root)
    if (root / RECEIPT).is_file():
        require((root / RECEIPT).read_text().strip() == ZIP_SHA, "Unrecognized bundle")
        run(root, "sha256sum", "--quiet", "-c", "audit/archive.sha256")
        run(root, "sha256sum", "--quiet", "-c", ".cloud-files.sha256")
    else:
        # Existing cloud image uses the embedded, locked payload, not the ZIP.
        require((root / ".payload").read_text().strip() == EMBEDDED_SHA,
                "Unknown installation. Preserving all files")
        require((root / ".installed").stat().st_size > 0, "Empty install manifest")
        run(root, "sha256sum", "--quiet", "-c", "program.sha256")
        run(root, "sha256sum", "--quiet", "-c", ".installed")
        for name in ("runtime/usr/bin/Xvfb", "blender-5.3.1-linux-x64/blender"):
            require(os.access(root / name, os.X_OK), f"Missing executable: {name}")
        run(root, "node", "--input-type=module", "-e",
            'import "@modelcontextprotocol/sdk/client/index.js";import "ajv"')


def unpack(source, stage):
    # Verify the exact input before interpreting any of its paths or scripts.
    check_digest(source, ZIP_SHA)
    with zipfile.ZipFile(source) as bundle:
        for item in bundle.infolist():
            path = Path(item.filename)
            mode = item.external_attr >> 16
            require(not path.is_absolute() and ".." not in path.parts
                    and not stat.S_ISLNK(mode), "Unsafe archive member")
            target = Path(bundle.extract(item, stage))
            if not item.is_dir():
                target.chmod(0o700 if mode & 0o111 else 0o600)
    roots = [p.parent for p in stage.rglob("install")
             if p.is_file() and (p.parent / "audit/archive.sha256").is_file()]
    require(len(roots) == 1, "Expected a single MCP installer with manifest")
    root = roots[0]
    run(root, "sha256sum", "-c", "audit/archive.sha256")
    for name in ("install", *COMMANDS):
        (root / name).chmod(0o700)
    return root


def provision(dest, source, archive=None):
    if dest.exists() or dest.is_symlink():
        verify(dest)
        print("Verified existing private installation. No files replaced.")
        return
    require(source.is_file(), f"Missing {BUNDLE}. Follow BUILD.md for private input.")
    with tempfile.TemporaryDirectory(prefix=".blender-build-", dir=dest.parent) as tmp:
        stage = Path(tmp)
        private_copy = stage / BUNDLE
        shutil.copyfile(source, private_copy)
        root = unpack(private_copy, stage / "bundle")
        if archive:
            shutil.copyfile(archive, root / ARCHIVE)
            check_digest(root / ARCHIVE, ARCHIVE_SHA)
        run(root, "./install", "--fresh-deps")
        executables(root)
        # Keep the receipt and hashes private. Exclude files created by later tasks.
        with (stage / "checksums").open("wb") as sums:
            subprocess.run(["bash", "-euc",
                            "set -o pipefail; find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum"],
                           cwd=root, stdout=sums, check=True)
        (stage / "checksums").replace(root / ".cloud-files.sha256")
        (root / RECEIPT).write_text(ZIP_SHA + "\n")
        verify(root)
        # Both paths are on the same filesystem. No merge or overwrite on races.
        run(dest.parent, "mv", "-Tn", "--", str(root), str(dest))
        require(not root.exists(), "Destination appeared concurrently. Left it untouched.")
    print("Installed private bundle. Run the live checks in BUILD.md before publishing.")


def main():
    os.umask(0o077)
    for key in ("NODE_OPTIONS", "NODE_PATH"):
        os.environ.pop(key, None)
    preflight()
    source = Path(os.environ.get("CX_MCP_ZIP", str(ROOT.parent / BUNDLE)))
    provision(ROOT, source, os.environ.get("CX_ARCHIVE"))


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, zipfile.BadZipFile, subprocess.CalledProcessError) as error:
        sys.exit(f"Blender MCP setup stopped: {error}")
