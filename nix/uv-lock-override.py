"""Replace the version and the files of packages in a uv.lock (nix/uv-lock-overrides.json).

Usage: uv-lock-override.py UV_LOCK OVERRIDES_JSON

The image build runs this on the uv.lock of the pinned Hermes source, before uv2nix reads it.
Each override names the version that the lock must have now ("from"). If the lock has another
version, the script fails and changes nothing: then Hermes changed the package, and a person
must examine the override again.
"""

import json
import re
import sys
from pathlib import Path


def _file(entry: dict) -> str:
    return (f'{{ url = "{entry["url"]}", hash = "{entry["hash"]}", size = {entry["size"]}, '
            f'upload-time = "{entry["upload-time"]}" }}')


def apply(lock: str, override: dict) -> str:
    name, old = override["name"], override["from"]
    # One block: from its [[package]] header to the next header or the end of the file.
    pattern = re.compile(
        r'(?ms)^\[\[package\]\]\nname = "' + re.escape(name) + r'"\nversion = "' + re.escape(old)
        + r'"\n.*?(?=^\[\[package\]\]\n|\Z)')
    blocks = pattern.findall(lock)
    if len(blocks) != 1:
        raise SystemExit(f"uv-lock-override: the lock has {len(blocks)} blocks of {name} {old}, want 1")
    block = blocks[0]
    new = block.replace(f'version = "{old}"', f'version = "{override["to"]}"', 1)
    new, sdists = re.subn(r'(?m)^sdist = \{.*\}$', lambda _: f"sdist = {_file(override['sdist'])}", new)
    wheels = "wheels = [\n" + "".join(f"    {_file(w)},\n" for w in override["wheels"]) + "]"
    new, wheel_lists = re.subn(r'(?ms)^wheels = \[\n.*?^\]', lambda _: wheels, new)
    if sdists != 1 or wheel_lists != 1:
        raise SystemExit(f"uv-lock-override: {name} {old} has {sdists} sdist and {wheel_lists} wheels lines, want 1 and 1")
    return lock.replace(block, new, 1)


def main() -> None:
    lock_path, overrides_path = Path(sys.argv[1]), Path(sys.argv[2])
    lock = lock_path.read_text()
    for override in json.loads(overrides_path.read_text()):
        lock = apply(lock, override)
        print(f"uv-lock-override: {override['name']} {override['from']} -> {override['to']}")
    lock_path.write_text(lock)


if __name__ == "__main__":
    main()
