#!/usr/bin/env python3
"""Puts the school's daily website folder in place, only if the school signed it (CPS, D-081).

On the computer with internet that updates the website:

    python upload.py school-website-2026-12-22.zip  C:\\school-site          # check, then copy into the folder
    python upload.py school-website-2026-12-22.zip  C:\\school-site --git    # ... then send it (a git folder)

It refuses a folder whose signature or any file does not match (changed on the way), replaces the website folder's
files with the new ones (files the new folder no longer has are removed; .git, CNAME and .nojekyll are kept), and with
--git saves and sends the change. It never reads anything from the school server.
"""
import hashlib
import io
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path, PurePosixPath

from watch import signature_ok

HERE = Path(__file__).resolve().parent
KEEP = {".git", "CNAME", ".nojekyll"}
LIMIT = 60 * 1024 * 1024


def read(zip_path: Path) -> dict:
    if zip_path.stat().st_size > LIMIT:
        raise SystemExit("the folder is too large")
    files = {}
    with zipfile.ZipFile(io.BytesIO(zip_path.read_bytes())) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            p = PurePosixPath(info.filename)
            if p.is_absolute() or ".." in p.parts or "\\" in info.filename:
                raise SystemExit(f"refused: unsafe path {info.filename}")
            files[str(p)] = z.read(info)
    return files


def verify(files: dict, conf: dict) -> list[str]:
    manifest, signature = files.get("guard/manifest.json"), files.get("guard/manifest.sig")
    if manifest is None or signature is None:
        return ["no signed list in the folder"]
    if not signature_ok(conf["public_key"], signature, manifest):
        return ["the folder is not signed by the school"]
    listed = json.loads(manifest)["files"]
    problems = [f"changed: {p}" for p, h in listed.items() if hashlib.sha256(files.get(p, b"")).hexdigest() != h]
    problems += [f"not listed: {p}" for p in files if p not in listed and not p.startswith("guard/")]
    return problems


def mirror(files: dict, target: Path):
    target.mkdir(parents=True, exist_ok=True)
    for child in target.iterdir():
        if child.name in KEEP:
            continue
        shutil.rmtree(child) if child.is_dir() else child.unlink()
    for path, data in files.items():
        out = target / path
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)


def main(argv) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    conf = json.loads((HERE / "school.json").read_text(encoding="utf-8"))
    files = read(Path(argv[0]))
    problems = verify(files, conf)
    if problems:
        for p in problems:
            print("REFUSED:", p)
        print("لم يُرفع شيء: الملف ليس كما أخرجته المدرسة. / nothing was put on the website")
        return 1
    target = Path(argv[1])
    mirror(files, target)
    made = json.loads(files["guard/manifest.json"])["made_at"]
    print(f"OK: {len(files)} files in {target} (made {made})")
    if "--git" in argv:
        subprocess.run(["git", "-C", str(target), "add", "-A"], check=True)
        if subprocess.run(["git", "-C", str(target), "diff", "--cached", "--quiet"]).returncode:
            subprocess.run(["git", "-C", str(target), "commit", "-q", "-m", f"School website {made}"], check=True)
            subprocess.run(["git", "-C", str(target), "push", "-q"], check=True)
            print("sent")
        else:
            print("nothing changed since the last update")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
