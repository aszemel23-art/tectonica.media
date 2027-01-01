"""Stage published files, omitting unused or identical responsive variants."""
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

# Editorial inputs stay in the repository. Public pages use assets/images.
site = {p for p in site if p.parts[0] != "editorial"}
# Inside galleries the full image is also the viewer source. Drop only
# smaller candidates with a matching full fallback in the same srcset.
candidate = re.compile(rb'(/assets/images/gallery-[a-zA-Z0-9._-]+)-(640|1080)\.webp [0-9]+w, *')
def compact(match):
    value = match.group()
    return candidate.sub(lambda m: b'' if m[1]+b'-1440.webp ' in value else m[0], value)

def page_data(path):
    data = (root / path).read_bytes()
    if path.suffix == ".html":
        data = re.sub(rb'srcset="[^"]+"', compact, data)
    return data

# Responsive markup lists actual file names. Keep the 1440 fallback
# unconditionally (also used by the viewer), and every referenced size.
text_types = {".html",".xml",".json",".js",".mjs",".css",".svg",".txt",".webmanifest",".md"}
references = set()
for page in site:
    if page.suffix in text_types and page.parts[0] not in {"editorial","scripts"}:
        references.update(re.findall(rb"[A-Za-z0-9._-]+[.]webp", page_data(page)))
aliases = {}
saved = 0
for short in sorted(site):
    if short.parent.as_posix() != "assets/images" or not short.name.endswith(("-1080.webp","-640.webp")):
        continue
    large = short.with_name(short.name.rsplit("-",1)[0] + "-1440.webp")
    if large not in site:
        continue
    unused = short.name.encode() not in references
    if unused or ((root / short).stat().st_size == (root / large).stat().st_size and
                  (root / short).read_bytes() == (root / large).read_bytes()):
        aliases[short.name.encode()] = large.name.encode()
        saved += (root / short).stat().st_size
# Non-public manifests can still mention a skipped variant.
pattern = re.compile(rb"(?<![A-Za-z0-9._-])[A-Za-z0-9._-]+[.]webp(?![A-Za-z0-9._-])")
rewrites = 0
def replace_variant(match):
    global rewrites
    if match.group() in aliases:
        rewrites += 1
        return aliases[match.group()]
    return match.group()

for path in sorted(site):
    if path.parent.as_posix() == "assets/images" and path.name.encode() in aliases:
        continue
    src, dst = root / path, output / path
    if src.is_symlink() or not src.is_file():
        raise SystemExit(f"Unexpected Pages file: {path}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    if pattern and path.suffix in text_types:
        data = pattern.sub(replace_variant, page_data(path))
        dst.write_bytes(data)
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
    for suffix, quality in (("-640.webp", 66), ("-1080.webp", 74), ("-1440.webp", 74), ("-640.webp", 61), ("-1080.webp", 68), ("-1440.webp", 71), ("-1440.webp", 67), ("-1440.webp", 64)):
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
print(f"Pages: {len(aliases)} unused or identical responsive variants omitted; {saved:,} image bytes saved; {rewrites} links updated; ~{tar_payload:,} tar bytes")
if tar_payload + 10240 >= 1_000_000_000:
    raise SystemExit("Pages staged site reached 1 GB; the previous deployment was not replaced")
