"""Rust TDMS decoding/statistics; Python file IO, worker orchestration, provenance/export."""
from pathlib import Path
from dataclasses import dataclass
from datetime import datetime
import ctypes as ct
import csv
import hashlib
import json
import re
import time
import uuid
import numpy as np

BASE = Path(__file__).resolve().parent
DLL = ct.CDLL(str(BASE / 'native' / 'average.dll'))
F64 = ct.POINTER(ct.c_double)
U64 = ct.POINTER(ct.c_uint64)
DLL.average_abi.restype = ct.c_uint32
if DLL.average_abi() != 2:
    raise RuntimeError('Rust DLL ABI 不匹配。')
DLL.average_parse.argtypes = [ct.c_void_p, ct.c_size_t, F64, F64, ct.c_size_t, F64, ct.c_void_p, ct.c_size_t]
DLL.average_accumulate.argtypes = [F64, F64, F64, F64, ct.c_size_t, ct.c_size_t]
DLL.average_hist.argtypes = [F64, ct.c_size_t, ct.c_double, ct.c_double, ct.c_size_t, ct.c_double, U64, U64]
for name in ('average_parse', 'average_accumulate', 'average_hist'):
    getattr(DLL, name).restype = ct.c_int


def ptr(array):
    return array.ctypes.data_as(F64)


def parse_bytes(raw):
    if not isinstance(raw, bytes) or len(raw) > 128_000_000:
        raise ValueError('只接受不超过 128 MB 的 TDMS 字节流。')
    x, y, fits = np.empty(80000), np.empty(80000), np.empty(8)
    error = ct.create_string_buffer(1024)
    code = DLL.average_parse(raw, len(raw), ptr(x), ptr(y), len(x), ptr(fits), error, len(error))
    if code != 80000:
        raise ValueError(error.value.decode('utf-8', errors='replace') or 'Rust TDMS decoding failed')
    return x, y, fits.reshape(2, 4)


def histogram(logs, lower=-2., upper=2., width=.05, shift=0.):
    if not all(np.isfinite(v) for v in (lower, upper, width, shift)) or width <= 0 or lower >= upper:
        raise ValueError('范围必须递增，箱宽须为正有限数。')
    ratio = (upper-lower)/width
    if not np.isfinite(ratio) or not 1 <= ratio <= 4000 or abs(ratio-round(ratio)) > 1e-7:
        raise ValueError('范围必须是箱宽的整数倍，总箱数 1–4000。')
    bins = round(ratio)
    logs = np.ascontiguousarray(logs, dtype=np.float64)
    if logs.ndim != 1:
        raise ValueError('对数斜率必须为一维数组。')
    counts, excluded = np.zeros(bins, dtype=np.uint64), np.zeros(3, dtype=np.uint64)
    if DLL.average_hist(ptr(logs), len(logs), lower, upper, bins, shift, counts.ctypes.data_as(U64), excluded.ctypes.data_as(U64)) != 1:
        raise ValueError('Rust histogram rejected invalid inputs')
    edges = np.linspace(lower, upper, bins+1)
    return dict(edges=edges, centers=(edges[:-1]+edges[1:])/2, counts=counts,
                undefined=int(excluded[0]), below=int(excluded[1]), above=int(excluded[2]))


@dataclass
class Batch:
    folder: Path
    files: list
    rows: list
    errors: list
    grid: np.ndarray
    mean: np.ndarray
    processed: int
    cancelled: bool
    elapsed: float

    @property
    def count(self): return len(self.rows)

    def logs(self, direction):
        return np.array([row['fits'][direction][3] for row in self.rows], dtype=float)


def run_batch(folder, cancel=None, progress=None):
    start = time.perf_counter()
    folder = Path(folder).resolve()
    files = sorted((p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == '.tdms'), key=lambda p:(p.name.casefold(), p.name))
    if not files:
        raise ValueError('该目录没有 TDMS 文件（不递归子目录）。')
    result = Batch(folder, [p.name for p in files], [], [], np.zeros(80000), np.zeros(80000), 0, False, 0.)
    for path in files:
        if cancel is not None and cancel.is_set():
            result.cancelled = True
            break
        record = dict(file=path.name)
        try:
            if path.stat().st_size > 128_000_000:
                raise ValueError('文件超过 128 MB 安全上限。')
            raw = path.read_bytes()
            record.update(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
            x, y, fits = parse_bytes(raw)
            if not np.isfinite(fits[:, :2]).all():
                raise ValueError('拟合窗口没有有效 X 变化或数值溢出。')
            code = DLL.average_accumulate(ptr(x), ptr(y), ptr(result.grid), ptr(result.mean), len(x), result.count)
            if code != 1:
                raise ValueError('Bias 网格与已纳入文件不一致；未插值、未强制对齐。')
            record['fits'] = fits.tolist()
            result.rows.append(record)
        except Exception as exc:
            record['error'] = str(exc)
            result.errors.append(record)
        result.processed += 1
        if progress:
            progress(result.processed, len(files), path.name, result.count, len(result.errors))
    result.elapsed = time.perf_counter()-start
    return result


def distributions(batch, lower, upper, width, shift):
    return [histogram(batch.logs(direction), lower, upper, width, shift) for direction in (0, 1)]


def safe_json(value):
    if isinstance(value, float) and not np.isfinite(value): return None
    if isinstance(value, dict): return {k:safe_json(v) for k,v in value.items()}
    if isinstance(value, list): return [safe_json(v) for v in value]
    return value


def export_data(batch, parent, name, settings):
    parent = Path(parent).resolve()
    if parent == batch.folder or batch.folder in parent.parents:
        raise ValueError('输出目录不能位于源数据目录内部。')
    name = name.strip()
    if not re.fullmatch(r'[\w\- ]{1,60}', name):
        raise ValueError('结果名限 1–60 个汉字、字母、数字、空格、下划线或短横线。')
    if not batch.count:
        raise ValueError('没有可导出的有效数据。')
    hist = distributions(batch, **settings)
    out = parent / f'{name}_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}'
    out.mkdir(parents=True, exist_ok=False)
    (out / 'INCOMPLETE.txt').write_text('导出未完成。', encoding='utf-8')
    with (out / 'fits.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['file', 'direction', 'fit_bias_low_V', 'fit_bias_high_V', 'slope_nA_per_V', 'G_nS', 'intercept_nA', 'r2', 'log10_G_nS', 'source_sha256'])
        for row in batch.rows:
            for direction, values in zip(('up','down'), row['fits']):
                slope, intercept, r2, log = values
                name = row['file']
                if name.startswith(('=', '+', '-', '@')): name = "'"+name
                writer.writerow([name,direction,-.1,.1,slope,slope,intercept,r2,log,row['sha256']])
    with (out / 'histogram.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['left','right','center','up_count','down_count'])
        writer.writerows(zip(hist[0]['edges'][:-1],hist[0]['edges'][1:],hist[0]['centers'],hist[0]['counts'],hist[1]['counts']))
    np.savetxt(out / 'mean_iv.csv', np.column_stack([np.arange(80000),batch.grid,batch.mean]), delimiter=',',
               header='source_index,bias_V,mean_current_nA', comments='')
    manifest = dict(application='IV Average — center-window conductance', source=str(batch.folder),
                    created=datetime.now().astimezone().isoformat(), input_files=batch.files,
                    input_total=len(batch.files), processed=batch.processed, included=batch.count,
                    cancelled=batch.cancelled, pending=len(batch.files)-batch.processed, failed=batch.errors,
                    elapsed_seconds=batch.elapsed, rows=batch.rows, settings=settings,
                    slope_fit_bias_window_V=[-.1,.1], mean_iv_bias_window='full_original_sweep',
                    hist_accounting=[{k:int(v) for k,v in h.items() if k in ('undefined','below','above')} for h in hist],
                    methods='Rust TDMS decode; each direction OLS with intercept using only measured Bias from -0.1 to +0.1 V. Pointwise arithmetic mean retains the full original sweep, equal file weights, same Bias grid within 1e-12. No smoothing/filtering or physical peak identification. Histograms left-inclusive/right-exclusive, last edge included.',
                    units='User-confirmed Bias V and Current nA. Slope nA/V has the same numerical value in nS; log10(G/nS) = log10(raw positive slope).',
                    original_comparison='Constants and mean loop recovered statically from second EXE. Not live LabVIEW output parity; extreme histogram edge semantics unverified.')
    (out / 'manifest.json').write_text(json.dumps(safe_json(manifest),ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    return out


def finish_export(out):
    hashes = {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in out.iterdir() if p.is_file() and p.name not in ('INCOMPLETE.txt','SHA256.json')}
    (out/'SHA256.json').write_text(json.dumps(hashes,indent=2),encoding='utf-8')
    (out/'INCOMPLETE.txt').unlink()
