"""Download explicitly selected editorial illustrations; never crawl related images."""
import io, json, pathlib, urllib.request, time
from PIL import Image, ImageOps, UnidentifiedImageError
from concurrent.futures import ThreadPoolExecutor

root = pathlib.Path(__file__).resolve().parent.parent
manifest = json.loads((root / 'editorial/galleries.json').read_text(encoding='utf-8'))
direct = manifest.get('articles', {})
manifest['articles'] = {}
for file in manifest.get('files', []):
    manifest['articles'].update(json.loads((root / 'editorial' / file).read_text(encoding='utf-8')))
manifest['articles'].update(direct)
out = root / 'assets/images'
prov_path = out / 'gallery-provenance.json'
previous = json.loads(prov_path.read_text(encoding='utf-8')) if prov_path.exists() else {}
release_prov_path = out / 'provenance.json'
if release_prov_path.exists():
    previous.update(json.loads(release_prov_path.read_text(encoding='utf-8')))
extra_files = {extra: json.loads(extra.read_text(encoding='utf-8')) for extra in out.glob('gallery-provenance-*.json')}
for entries in extra_files.values():
    previous.update(entries)

def open_photo(data):
    try:
        return Image.open(io.BytesIO(data))
    except UnidentifiedImageError:
        # Some Photoshop APP13 blocks contain malformed IPTC metadata.
        # Retry without that block, preserving EXIF and compressed pixels.
        if not data.startswith(bytes.fromhex('ffd8')):
            raise
        pos = 2
        while pos + 4 <= len(data) and data[pos] == 255:
            marker = data[pos+1]
            size = int.from_bytes(data[pos+2:pos+4], 'big')
            end = pos + 2 + size
            if marker in (218, 217) or size < 2 or end > len(data):
                break
            if marker == 237 and data[pos+4:end].startswith(b'Photoshop 3.0'):
                return Image.open(io.BytesIO(data[:pos] + data[end:]))
            pos = end
        raise


def prepare(item):
    image_id = item['id']
    if previous.get(image_id, {}).get('url') == item['url'] and all((out / f'{image_id}-{w}.webp').exists() for w in (640,1440)):
        entry = {**previous[image_id], **item}
        base_path = out / f'{image_id}-1440.webp'
        target_path = out / f'{image_id}-1080.webp'
        if not target_path.exists():
            with Image.open(base_path) as base:
                target = base.copy()
                if target.width > 1080:
                    target = target.resize((1080, round(target.height * 1080 / target.width)), Image.Resampling.LANCZOS)
                target.save(target_path, 'WEBP', quality=94, method=6)
        sizes = {}
        for width in (640, 1080, 1440):
            with Image.open(out / f'{image_id}-{width}.webp') as local:
                sizes[str(width)] = [local.width, local.height]
        entry['sizes'] = sizes
        if 'width' not in entry or 'height' not in entry:
            with Image.open(out / f'{image_id}-1440.webp') as local:
                entry['width'], entry['height'] = local.width, local.height
        return image_id, entry
    for attempt in range(3):
        try:
            request = urllib.request.Request(item['url'], headers={'User-Agent':'Mozilla/5.0', 'Referer':item['source']})
            with urllib.request.urlopen(request, timeout=45) as response:
                data = response.read()
            im = ImageOps.exif_transpose(open_photo(data)).convert('RGB')
            if min(im.size) < 200:
                raise ValueError('Image too small: ' + image_id)
            sizes = {}
            for width in (640,1080,1440):
                target = im.copy()
                if target.width > width:
                    target = target.resize((width,round(target.height*width/target.width)), Image.Resampling.LANCZOS)
                target.save(out / f'{image_id}-{width}.webp','WEBP',quality=94,method=6)
                sizes[str(width)] = list(target.size)
            print(image_id, im.size, flush=True)
            return image_id, {**item,'width':im.width,'height':im.height,'sizes':sizes}
        except Exception:
            if attempt == 2: raise
            time.sleep(2)

items = list({item['id']: item for item in [*[{**item, 'id': image_id} for image_id, item in previous.items() if item.get('url')], *[i for gallery in manifest['articles'].values() for i in gallery], *manifest.get('covers', [])]}.values())
with ThreadPoolExecutor(max_workers=4) as pool:
    result = dict(pool.map(prepare,items))
extra_ids = {image_id for entries in extra_files.values() for image_id in entries}
base_result = {key: value for key, value in result.items() if key not in extra_ids}
if not prov_path.exists() or json.loads(prov_path.read_text(encoding='utf-8')) != base_result:
    prov_path.write_text(json.dumps(base_result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
for extra, entries in extra_files.items():
    updated = {key: result[key] for key in entries if key in result}
    if entries != updated:
        extra.write_text(json.dumps(updated,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print(f'Prepared {len(result)} gallery images.')
