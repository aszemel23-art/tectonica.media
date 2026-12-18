"""Stage published files, keeping one copy of each identical gallery size."""
import hashlib
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
from io import BytesIO
from PIL import Image

root = pathlib.Path(__file__).resolve().parents[1]
output = pathlib.Path(sys.argv[1]).resolve()
if output == root or output.exists():
    raise SystemExit("Pages staging needs a fresh output directory")
tracked = {
    pathlib.PurePosixPath(p.decode())
    for p in subprocess.check_output(["git", "ls-files", "-z"], cwd=root).split(b"\0")
    if p
}
# Preserve prior visible tree, including archive; repository plumbing never ships.
site = {p for p in tracked if not p.parts[0].startswith(".") or p.parts[0] in {".nojekyll", ".well-known"}}
# The build already exports public photos to assets/images. Keep the
# original working copies in Git without duplicating them in Pages.
site = {p for p in site if p.parts[:2] not in {
    ("editorial", "media-source"), ("editorial", "media"),
    ("editorial", "source-images"), ("editorial", "press"),
}}
if not {pathlib.PurePosixPath("index.html"), pathlib.PurePosixPath("daily/index.html")} <= site:
    raise SystemExit("Pages input is missing a core page")

def digest(path):
    with (root / path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").digest()

aliases = {}
saved = 0
for short in sorted(site):
    if short.parent.as_posix() != "assets/images" or not short.name.startswith("gallery-") or not short.name.endswith("-1080.webp"):
        continue
    large = short.with_name(short.name.removesuffix("-1080.webp") + "-1440.webp")
    if large not in site:
        continue
    short_size = (root / short).stat().st_size
    if short_size == (root / large).stat().st_size and digest(short) == digest(large):
        aliases[short.name.encode()] = large.name.encode()
        saved += short_size

# Matches the complete image filename in URL, srcset, JSON and JS strings.
pattern = re.compile(rb"(?<![A-Za-z0-9._-])(?:" + b"|".join(map(re.escape, sorted(aliases))) + rb")(?![A-Za-z0-9._-])") if aliases else None
text_types = {".html", ".xml", ".json", ".js", ".mjs", ".css", ".svg", ".txt", ".webmanifest", ".md"}
rewrites = 0
for path in sorted(site):
    if path.parent.as_posix() == "assets/images" and path.name.encode() in aliases:
        continue
    src, dst = root / path, output / path
    if src.is_symlink() or not src.is_file():
        raise SystemExit(f"Unexpected Pages file: {path}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    if pattern and path.suffix in text_types:
        data, n = pattern.subn(lambda m: aliases[m.group()], src.read_bytes())
        dst.write_bytes(data)
        rewrites += n
    else:
        shutil.copyfile(src, dst)

# Bound the uncompressed deployment, including file headers and tar padding.
tar_payload = 0
for p in output.rglob("*"):
    tar_payload += len(tarfile.TarInfo(p.relative_to(output).as_posix()).tobuf())
    if p.is_file():
        tar_payload += ((p.stat().st_size + 511) // 512) * 512
if tar_payload + 10240 >= 1_000_000_000:
    # Keep every URL, pixel dimension and original in Git. Optimise the
    # intermediate display sizes first, stopping as soon as the package fits.
    for suffix, quality in (("-1080.webp", 78), ("-640.webp", 72), ("-1440.webp", 78), ("-640.webp", 66), ("-1080.webp", 74), ("-1440.webp", 74)):
        files = sorted((output / "assets/images").glob("*" + suffix),
                       key=lambda file: file.stat().st_size, reverse=True)
        for file in files:
            if tar_payload < 975_000_000:
                break
            old_size = file.stat().st_size
            with Image.open(root / file.relative_to(output)) as im:
                if getattr(im, "is_animated", False):
                    continue
                encoded = BytesIO()
                im.save(encoded, "WEBP", quality=quality, method=4)
            data = encoded.getvalue()
            if len(data) < old_size:
                file.write_bytes(data)
                tar_payload -= ((old_size + 511)//512 - (len(data) + 511)//512) * 512
        if tar_payload < 975_000_000:
            break
print(f"Pages: {len(aliases)} duplicate gallery images omitted; {saved:,} image bytes saved; {rewrites} links updated; ~{tar_payload:,} tar bytes")
if tar_payload + 10240 >= 1_000_000_000:
    raise SystemExit("Pages staged site reached 1 GB; the previous deployment was not replaced")
