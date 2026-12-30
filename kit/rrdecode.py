import json

def extract_chunks(html):
    chunks = []
    marker = 'streamController.enqueue('
    decoder = json.JSONDecoder()
    pos = 0
    while True:
        found = html.find(marker, pos)
        if found < 0:
            break
        start = found + len(marker)
        pos = start
        if start >= len(html) or html[start] != '"':
            continue
        value, end = decoder.raw_decode(html, start)
        if end < len(html) and html[end] == ')':
            chunks.append(value)
            pos = end + 1
            # Only the first chunk contains the initial loader data.
            break
    return chunks


def decode(arr, callback=None):
    memo = {}
    def hyd(i, depth=0):
        if isinstance(i, int) and i < 0:
            return { -1: None, -2: None, -3: float('nan'), -4: float('inf'), -5: None, -6: None, -7: None }.get(i)
        if not isinstance(i, int):
            return i
        if i in memo:
            return memo[i]
        v = arr[i]
        if isinstance(v, dict):
            out = {}
            memo[i] = out
            for k, vi in v.items():
                key = arr[int(k[1:])] if k.startswith('_') else k
                out[key] = hyd(vi)
            return out
        if isinstance(v, list):
            if v and isinstance(v[0], str) and v[0] in ('D','P','Y','E','R','S','Z'):
                return v
            out = []
            memo[i] = out
            for vi in v:
                out.append(hyd(vi))
            return out
        return v
    return callback(hyd) if callback else hyd(0)


def select(arr):
    # Decode only the parts needed for the feed to reduce memory use.
    def index_fields(i):
        if not isinstance(i, int) or i < 0 or not isinstance(arr[i], dict):
            return None
        out = {}
        for k, vi in arr[i].items():
            key = arr[int(k[1:])] if k.startswith('_') else k
            out[key] = vi
        return out

    root = index_fields(0)
    if root is None or 'loaderData' not in root:
        return decode(arr)
    loaders = index_fields(root['loaderData'])
    if loaders is None:
        return decode(arr)

    def build(hyd):
        selected = {}
        for name, idx in loaders.items():
            fields = index_fields(idx)
            if fields is None:
                continue
            part = {}
            if 'recommendedSortResults' in fields:
                part['recommendedSortResults'] = hyd(fields['recommendedSortResults'])
            if name == 'root' and 'pinnedStore' in fields:
                pinned = index_fields(fields['pinnedStore'])
                if pinned is not None:
                    part['pinnedStore'] = {k: hyd(pinned[k]) for k in ('pickup', 'delivery') if k in pinned}
                else:
                    part['pinnedStore'] = hyd(fields['pinnedStore'])
            selected[name] = part
        return selected

    selected = decode(arr, build)
    if 'root' not in selected:
        return decode(arr)
    return {'loaderData': selected}


def loader_data(html):
    chunks = extract_chunks(html)
    if not chunks:
        return None
    arr = json.loads(chunks.pop(0))
    return select(arr)
