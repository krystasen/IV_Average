//! Restricted, checked TDMS reader + OLS/averaging/histograms. No external crates.
//! Supports regular little-endian, unscaled float64 channels, metadata reuse,
//! contiguous/interleaved chunks. Unsupported layouts fail, never guessed.
use std::{slice, collections::BTreeMap};

struct Cursor<'a> { b: &'a [u8], i: usize }
impl<'a> Cursor<'a> {
    fn take(&mut self, n: usize) -> Result<&'a [u8], String> {
        let end = self.i.checked_add(n).ok_or("offset overflow")?;
        let v = self.b.get(self.i..end).ok_or("truncated TDMS metadata")?;
        self.i = end; Ok(v)
    }
    fn u32(&mut self) -> Result<u32, String> { Ok(u32::from_le_bytes(self.take(4)?.try_into().unwrap())) }
    fn u64(&mut self) -> Result<u64, String> { Ok(u64::from_le_bytes(self.take(8)?.try_into().unwrap())) }
    fn string(&mut self) -> Result<String, String> {
        let n = self.u32()? as usize;
        String::from_utf8(self.take(n)?.to_vec()).map_err(|_| "non-UTF8 TDMS path/property name".into())
    }
    fn property(&mut self) -> Result<(), String> {
        let name = self.string()?;
        if name.starts_with("NI_Scale") || name.starts_with("NI_Number_Of_Scales") {
            return Err("NI-scaled channel unsupported (must not silently ignore scaling)".into());
        }
        let t = self.u32()?;
        let size = match t { 1|5|0x21 => 1, 2|6 => 2, 3|7|9 => 4, 4|8|10 => 8, 11|0x44|0x08000d => 16,
                             0x20 => self.u32()? as usize, _ => return Err(format!("unsupported property type {t}")) };
        self.take(size)?; Ok(())
    }
}

#[derive(Clone)]
struct Raw { count: usize }

fn parse(data: &[u8]) -> Result<(Vec<f64>, Vec<f64>), String> {
    if data.len() > 128_000_000 { return Err("file exceeds 128 MB safety limit".into()); }
    let mut offset = 0usize;
    let mut known: BTreeMap<String, Raw> = BTreeMap::new();
    let mut order: Vec<String> = Vec::new();
    let mut samples: BTreeMap<String, Vec<f64>> = BTreeMap::new();
    while offset < data.len() {
        let mut lead = Cursor { b: data.get(offset..).ok_or("invalid segment")?, i: 0 };
        if lead.take(4)? != b"TDSm" { return Err("invalid TDMS segment signature".into()); }
        let toc = lead.u32()?;
        if toc & !0x2e != 0 { return Err(format!("unsupported TDMS flags 0x{toc:x} (DAQmx/big-endian not supported)")); }
        let version = lead.u32()?;
        if version != 4712 && version != 4713 { return Err("unsupported TDMS version".into()); }
        let next = lead.u64()?;
        let raw = lead.u64()?;
        let base = offset.checked_add(28).ok_or("segment overflow")?;
        // Unknown final-segment length can indicate an interrupted write: do not guess completeness.
        if next == u64::MAX { return Err("unfinalized TDMS segment length".into()); }
        let end = base.checked_add(usize::try_from(next).map_err(|_| "segment too large")?).ok_or("segment overflow")?;
        let raw_start = base.checked_add(usize::try_from(raw).map_err(|_| "raw offset too large")?).ok_or("raw overflow")?;
        if end > data.len() || raw_start > end || end <= offset { return Err("truncated/invalid segment offsets".into()); }
        if toc & 2 != 0 {
            let mut meta = Cursor { b: &data[base..raw_start], i: 0 };
            let n = meta.u32()? as usize;
            if n > 10000 { return Err("too many TDMS objects".into()); }
            if toc & 4 != 0 { order.clear(); }
            for _ in 0..n {
                let path = meta.string()?;
                let index_size = meta.u32()?;
                if index_size == u32::MAX {
                    order.retain(|p| p != &path);
                } else {
                    if index_size == 0 {
                        if !known.contains_key(&path) { return Err("raw index reuse without prior metadata".into()); }
                    } else {
                        if index_size != 20 { return Err("unsupported raw data index length".into()); }
                        let dtype = meta.u32()?;
                        let dims = meta.u32()?;
                        let count = usize::try_from(meta.u64()?).map_err(|_| "too many samples")?;
                        if dtype != 10 || dims != 1 || count == 0 || count > 80000 {
                            return Err("requires 1-D float64 raw data, 1..80000 samples per chunk".into());
                        }
                        known.insert(path.clone(), Raw { count });
                    }
                    if !order.contains(&path) { order.push(path.clone()); }
                }
                let properties = meta.u32()? as usize;
                if properties > 10000 { return Err("too many TDMS properties".into()); }
                for _ in 0..properties { meta.property()?; }
            }
            if meta.i != meta.b.len() { return Err("unparsed trailing metadata".into()); }
        } else if toc & 4 != 0 { return Err("new object list without metadata".into()); }
        if toc & 8 != 0 {
            if end==raw_start { offset=end; continue; } // Metadata-only segment may set raw-data flag.
            if order.is_empty() { return Err("raw data without channel metadata".into()); }
            let total: usize = order.iter().map(|p| known[p].count).sum();
            let chunk = total.checked_mul(8).ok_or("chunk overflow")?;
            if chunk == 0 || (end-raw_start) % chunk != 0 { return Err("partial raw data chunk".into()); }
            let interleaved = toc & 0x20 != 0;
            if interleaved && order.iter().any(|p| known[p].count != known[&order[0]].count) {
                return Err("interleaved channels must have equal lengths".into());
            }
            let mut cursor = raw_start;
            while cursor < end {
                let mut channel_offset=0;
                for (channel,p) in order.iter().enumerate() {
                    let count=known[p].count;
                    let target=samples.entry(p.clone()).or_default();
                    if target.len()+count>80000 { return Err("channel exceeds validated 80000-sample profile".into()); }
                    target.reserve(count);
                    for j in 0..count {
                        let pos=cursor+if interleaved {(j*order.len()+channel)*8} else {channel_offset+j*8};
                        let value=f64::from_le_bytes(data[pos..pos+8].try_into().unwrap());
                        if !value.is_finite() { return Err("non-finite sample (NaN/Inf)".into()); }
                        target.push(value);
                    }
                    channel_offset+=count*8;
                }
                cursor+=chunk;
            }
        } else if end != raw_start { return Err("bytes present without raw data flag".into()); }
        offset = end;
    }
    let pairs: Vec<_> = samples.keys().filter_map(|p| {
        let prefix = p.strip_suffix("/'Bias'")?;
        let other = format!("{prefix}/'Current'");
        if samples.contains_key(&other) { Some((p.clone(), other)) } else { None }
    }).collect();
    if pairs.len() != 1 { return Err("requires one unique same-group Bias/Current channel pair".into()); }
    let (a,b) = &pairs[0];
    let x = samples.remove(a).unwrap(); let y = samples.remove(b).unwrap();
    if x.len() != 80000 || y.len() != 80000 { return Err("legacy averaging requires 80000 paired samples".into()); }
    if x[..40001].windows(2).any(|w| w[1]<w[0]) || x[40000..].windows(2).any(|w| w[1]>w[0])
        || x[40000] <= x[0] || x[79999] >= x[40000] { return Err("requires rise-then-fall Bias sweep at index 40000".into()); }
    Ok((x,y))
}

// Reused verified OLS from first viewer, independent compiled copy (no runtime dependency).
fn fit(x: &[f64], y: &[f64]) -> [f64;4] {
    if x.len()<3 || x.iter().all(|a| *a==x[0]) { return [f64::NAN;4]; }
    if y.iter().all(|a| *a==y[0]) { return [0.0,y[0],f64::NAN,f64::NAN]; }
    let mx=x.iter().sum::<f64>()/x.len() as f64; let my=y.iter().sum::<f64>()/y.len() as f64;
    let (mut xx,mut xy,mut yy)=(0.0,0.0,0.0);
    for (&a,&b) in x.iter().zip(y) { let (dx,dy)=(a-mx,b-my); xx+=dx*dx; xy+=dx*dy; yy+=dy*dy; }
    let s=xy/xx; let intercept=my-s*mx;
    let residual=x.iter().zip(y).map(|(&a,&b)| (b-(s*a+intercept)).powi(2)).sum::<f64>();
    [s,intercept,if yy>0.0 {1.0-residual/yy} else {f64::NAN},if s>0.0 {s.log10()} else {f64::NAN}]
}

fn fit_center(x: &[f64], y: &[f64]) -> [f64;4] {
    const HALF_V: f64 = 0.1;
    let inside = |v: &f64| v.abs() <= HALF_V + 1e-12;
    let start = match x.iter().position(inside) { Some(i) => i, None => return [f64::NAN;4] };
    let end = x.iter().rposition(inside).unwrap() + 1;
    if end-start < 100 || x[start].min(x[end-1]) > -HALF_V + 1e-9
        || x[start].max(x[end-1]) < HALF_V - 1e-9 { return [f64::NAN;4]; }
    fit(&x[start..end], &y[start..end])
}

fn error(message: &str, out: *mut u8, cap: usize) -> i32 {
    if !out.is_null() && cap>0 { unsafe {
        let bytes=slice::from_raw_parts_mut(out,cap); bytes.fill(0);
        let n=message.len().min(cap-1); bytes[..n].copy_from_slice(&message.as_bytes()[..n]);
    }} -1
}

#[no_mangle] pub extern "C" fn average_abi() -> u32 { 2 }

// Caller owns valid distinct buffers: x/y each cap>=80000, fits>=8, err>=err_cap.
#[no_mangle]
pub unsafe extern "C" fn average_parse(raw:*const u8, len:usize, x:*mut f64,y:*mut f64,cap:usize,fits:*mut f64,err:*mut u8,err_cap:usize)->i32 {
    if raw.is_null() || x.is_null() || y.is_null() || fits.is_null() || cap<80000 || len>128_000_000 {
        return error("invalid native buffers/file size",err,err_cap);
    }
    match parse(slice::from_raw_parts(raw,len)) {
        Ok((vx,vy)) => {
            let a=fit_center(&vx[..40001],&vy[..40001]);
            let b=fit_center(&vx[40001..],&vy[40001..]);
            slice::from_raw_parts_mut(x,80000).copy_from_slice(&vx);
            slice::from_raw_parts_mut(y,80000).copy_from_slice(&vy);
            let result=slice::from_raw_parts_mut(fits,8); result[..4].copy_from_slice(&a); result[4..].copy_from_slice(&b);
            80000
        }, Err(message)=>error(&message,err,err_cap)
    }
}

// Running mean with grid validation. Validate whole file before mutating accumulator.
#[no_mangle]
pub unsafe extern "C" fn average_accumulate(x:*const f64,y:*const f64,grid:*mut f64,mean:*mut f64,n:usize,count:usize)->i32 {
    if x.is_null() || y.is_null() || grid.is_null() || mean.is_null() || n!=80000 { return -1; }
    let (x,y)=(slice::from_raw_parts(x,n),slice::from_raw_parts(y,n));
    let (grid,mean)=(slice::from_raw_parts_mut(grid,n),slice::from_raw_parts_mut(mean,n));
    if x.iter().chain(y).any(|v|!v.is_finite()) { return -1; }
    if count>0 && x.iter().zip(grid.iter()).any(|(a,b)| (a-b).abs()>1e-12) { return 0; }
    if count==0 { grid.copy_from_slice(x); mean.copy_from_slice(y); }
    else { for (a,b) in mean.iter_mut().zip(y) { *a+=(*b-*a)/(count+1) as f64; } }
    1
}

// Fits already contain log10(slope). Counts use [left,right), including final right edge.
#[no_mangle]
pub unsafe extern "C" fn average_hist(logs:*const f64,n:usize,lo:f64,hi:f64,bins:usize,shift:f64,counts:*mut u64,excluded:*mut u64)->i32 {
    if logs.is_null() || counts.is_null() || excluded.is_null() || n>10_000_000 || bins==0 || bins>4000
        || !lo.is_finite() || !hi.is_finite() || !shift.is_finite() || lo>=hi { return -1; }
    let counts=slice::from_raw_parts_mut(counts,bins); counts.fill(0);
    let excluded=slice::from_raw_parts_mut(excluded,3); excluded.fill(0);
    for &v in slice::from_raw_parts(logs,n) {
        let v=v+shift;
        if !v.is_finite() { excluded[0]+=1; } else if v<lo {excluded[1]+=1;} else if v>hi {excluded[2]+=1;}
        else { let index=(((v-lo)/(hi-lo)*bins as f64).floor() as usize).min(bins-1); counts[index]+=1; }
    } 1
}

#[cfg(test)] mod tests {
    use super::*;
    #[test] fn line_and_bad_files() {
        assert!((fit(&[-1.0,0.0,1.0],&[-1.9,0.1,2.1])[0]-2.0).abs()<1e-12);
        assert!(parse(b"bad").is_err()); assert!(parse(&[0u8;40]).is_err());
    }
    #[test] fn center_fit_ignores_end_artifacts() {
        let x: Vec<f64>=(0..40001).map(|i| i as f64 / 100000.0 - 0.2).collect();
        let y: Vec<f64>=x.iter().map(|v| 2.0*v+0.1+if v.abs()>0.1 { 4.0*v*v } else { 0.0 }).collect();
        let center=fit_center(&x,&y);
        assert!((center[0]-2.0).abs()<1e-10 && (center[1]-0.1).abs()<1e-10);
        assert!((fit(&x,&y)[0]-2.0).abs()>1e-3 || (fit(&x,&y)[1]-0.1).abs()>1e-3);
    }
    #[test] fn histogram_edges_and_accounting() {
        let logs=[-3.0,-2.0,-1.0,0.0,1.0,2.0,3.0,f64::NAN]; let mut bins=[0u64;4]; let mut extra=[0u64;3];
        assert_eq!(unsafe {average_hist(logs.as_ptr(),8,-2.0,2.0,4,0.0,bins.as_mut_ptr(),extra.as_mut_ptr())},1);
        assert_eq!(bins,[1,1,1,2]); assert_eq!(extra,[1,1,1]);
    }
}
