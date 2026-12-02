"""Exploratory peak models in log-conductance coordinates. Rust detection and fitting."""
from pathlib import Path
import ctypes as ct
import csv
import json
import numpy as np

BASE=Path(__file__).resolve().parent
DLL=ct.CDLL(str(BASE/'native/peaks.dll'))
F64=ct.POINTER(ct.c_double)
SIZE=ct.POINTER(ct.c_size_t)
DLL.peaks_abi.restype=ct.c_uint32
if DLL.peaks_abi()!=1: raise RuntimeError('Peak DLL ABI mismatch')
DLL.peaks_detect.argtypes=[F64,ct.c_size_t,ct.c_double,ct.c_double,ct.c_size_t,ct.c_size_t,SIZE,F64]
DLL.peaks_detect.restype=ct.c_int
DLL.peaks_fit.argtypes=[F64,F64,ct.c_size_t,ct.c_size_t,ct.c_uint32,ct.c_uint32,ct.c_uint32,F64,F64,F64,ct.c_size_t,F64]
DLL.peaks_fit.restype=ct.c_int

DEFAULT=dict(algorithm='smooth',model='gaussian',count=0,prominence=12.,distance=4,sigma=1.2,
             lower=None,upper=None,centers=[],motion=.3,baseline=True,weighted=False)


def ptr(a): return a.ctypes.data_as(F64)


def validate(config):
    c={**DEFAULT,**config}
    if c['algorithm'] not in ('smooth','local','manual') or c['model'] not in ('gaussian','lorentzian'):
        raise ValueError('未知寻峰算法或峰型。')
    for key,lo,hi in [('count',0,6),('distance',1,1000)]:
        if not isinstance(c[key],(int,np.integer)) or not lo<=c[key]<=hi: raise ValueError(f'{key} 必须为 {lo}–{hi} 整数。')
    for key,lo,hi in [('prominence',0,100),('sigma',0,10),('motion',0,100)]:
        if not np.isfinite(c[key]) or not lo<=c[key]<=hi: raise ValueError(f'{key} 超出有效范围。')
    if c['algorithm']=='smooth' and c['sigma']<=0: raise ValueError('平滑寻峰的 sigma 必须大于零。')
    for key in ('lower','upper'):
        if c[key] is not None and not np.isfinite(c[key]): raise ValueError('拟合范围须为有限数或留空。')
    if c['lower'] is not None and c['upper'] is not None and c['lower']>=c['upper']: raise ValueError('拟合范围下限必须小于上限。')
    if len(c['centers'])>6 or any(not np.isfinite(v) for v in c['centers']): raise ValueError('最多 6 个有限峰中心。')
    return c


def evaluate(x,p,model):
    x=np.asarray(x,dtype=float); p=np.asarray(p,dtype=float)
    components=[]
    for height,center,width in p[1:].reshape(-1,3):
        t=(x-center)/width
        components.append(height*np.exp(-.5*t*t) if model=='gaussian' else height/(1+t*t))
    return p[0]+np.sum(components,axis=0),components


def fit_histogram(hist,config,shift=0.):
    c=validate(config)
    if not np.isfinite(shift): raise ValueError('无效单位平移。')
    x=np.asarray(hist['centers'],dtype=float); y=np.asarray(hist['counts'],dtype=float)
    if x.ndim!=1 or y.shape!=x.shape or not np.isfinite(x).all() or not np.isfinite(y).all() or np.any(y<0):
        raise ValueError('拟合输入必须是一维有限、非负计数。')
    observations=np.asarray(hist.get('observations',y[:,None]),dtype=float)
    if observations.ndim!=2 or observations.shape[0]!=len(x) or observations.shape[1] not in (1,2) or not np.isfinite(observations).all() or np.any(observations<0):
        raise ValueError('各方向散点必须为相同箱网格上的有限非负计数。')
    lower=c['lower']+shift if c['lower'] is not None else -np.inf
    upper=c['upper']+shift if c['upper'] is not None else np.inf
    mask=(x>=lower)&(x<=upper)
    x=np.ascontiguousarray(x[mask]);y=np.ascontiguousarray(y[mask])
    # Mean counts seed the detector only; every original observation enters the Rust objective.
    fit_x=np.ascontiguousarray(np.repeat(x,observations.shape[1]))
    fit_y=np.ascontiguousarray(observations[mask].reshape(-1))
    result=dict(config=c,shift=shift,model=c['model'],status='no_peaks',warnings=[],peaks=[],converged=False,
                x=fit_x.tolist(),counts=fit_y.tolist(),detection_x=x.tolist(),
                detected_centers=[],initial_centers=[],prediction=[],residual=[])
    if observations.shape[1]==2:
        result.update(fit_scope='joint_up_down',directions=['up','down']*len(x))
    if len(x)<6: raise ValueError('拟合范围内至少需要 6 个箱。')
    if np.any(np.diff(x)<=0): raise ValueError('箱中心必须严格递增。')
    dx=float(np.median(np.diff(x)))
    if not np.allclose(np.diff(x),dx,rtol=1e-7,atol=1e-12): raise ValueError('需要等间距直方图。')
    if y.max()==0:
        result['warnings']=['范围内没有计数，未拟合。']; return result
    smooth=np.empty_like(y); indices=np.zeros(6,dtype=np.uintp)
    code=DLL.peaks_detect(ptr(y),len(y),c['sigma'] if c['algorithm']=='smooth' else 0.,
                          y.max()*c['prominence']/100,c['distance'],6,indices.ctypes.data_as(SIZE),ptr(smooth))
    if code<0: raise ValueError('Rust 寻峰输入无效。')
    candidates=indices[:code].astype(int)
    result['detected_centers']=x[candidates].tolist()
    result['detection_curve']=smooth.tolist()
    if c['algorithm']=='manual':
        seeds=np.array(sorted(v+shift for v in c['centers']),dtype=float)
        if len(seeds)==0: raise ValueError('请输入或点击指定至少一个峰中心。')
        if np.any(seeds<x[0]) or np.any(seeds>x[-1]) or np.any(np.diff(seeds)<dx*.5):
            raise ValueError('峰中心必须在拟合箱中心范围内，且至少相隔半个箱宽。')
        if c['count'] and c['count']!=len(seeds): raise ValueError('手动峰中心数量与指定峰数不一致。')
    else:
        if c['count'] and code<c['count']:
            raise ValueError(f'仅找到 {code} 个候选峰，少于指定的 {c["count"]} 个；请降低突出度/间距或手动指定。')
        # Detector returns strongest-prominence separated peaks, then sorted by location.
        if c['count'] and code>c['count']:
            # Re-run at desired limit to preserve prominence (not peak height) ranking.
            code=DLL.peaks_detect(ptr(y),len(y),c['sigma'] if c['algorithm']=='smooth' else 0.,
                                 y.max()*c['prominence']/100,c['distance'],c['count'],indices.ctypes.data_as(SIZE),ptr(smooth))
            candidates=indices[:code].astype(int)
        seeds=x[candidates]
        if not len(seeds):
            result['warnings']=['未发现满足条件的内部峰；可调整参数或手动指定。'];return result
    k=len(seeds);result['initial_centers']=seeds.tolist()
    if len(x)<3*k+3: raise ValueError(f'{k} 个峰至少需要 {3*k+3} 个拟合箱，请减少峰数或扩大范围。')
    ymin=float(y.min());ymax=float(y.max());span=float(x[-1]-x[0]);wmin=dx*.5;wmax=span*.5
    p=[ymin if c['baseline'] else 0.];lo=[0.];hi=[ymax if c['baseline'] else 0.]
    for i,center in enumerate(seeds):
        idx=int(np.argmin(abs(x-center)))
        height=max(y[idx]-p[0],ymax*.05)
        half=p[0]+height/2; a=idx;b=idx
        while a>0 and smooth[a]>half: a-=1
        while b<len(x)-1 and smooth[b]>half: b+=1
        width=(x[b]-x[a])/(2.354820045 if c['model']=='gaussian' else 2.)
        left=max(x[0],center-c['motion'],(center+seeds[i-1])/2 if i else x[0])
        right=min(x[-1],center+c['motion'],(center+seeds[i+1])/2 if i<k-1 else x[-1])
        p.extend([height,center,float(np.clip(width,wmin*1.01,wmax*.99))])
        lo.extend([0.,left,wmin]);hi.extend([ymax*3,right,wmax])
    p=np.array(p,dtype=float);lo=np.array(lo,dtype=float);hi=np.array(hi,dtype=float);stats=np.zeros(4)
    initial=p.copy()
    code=DLL.peaks_fit(ptr(fit_x),ptr(fit_y),len(fit_x),k,int(c['model']=='lorentzian'),int(c['weighted']),int(c['baseline']),
                       ptr(p),ptr(lo),ptr(hi),400,ptr(stats))
    if code<0: raise ValueError('Rust 拟合参数无效。')
    prediction,components=evaluate(fit_x,p,c['model'])
    result.update(status='fit',converged=bool(code),parameters=p.tolist(),initial_parameters=initial.tolist(),
                  lower_bounds=lo.tolist(),upper_bounds=hi.tolist(),prediction=prediction.tolist(),
                  residual=(fit_y-prediction).tolist(),baseline=float(p[0]),objective=float(stats[0]),iterations=int(stats[1]),
                  rmse=float(np.sqrt(stats[2]/len(fit_x))),r2=float(stats[3]) if np.isfinite(stats[3]) else None)
    if not code: result['warnings'].append('未达到收敛停止条件；当前仅为最佳尝试结果。')
    for i,(height,center,width) in enumerate(p[1:].reshape(-1,3)):
        peak=dict(index=i+1,height=float(height),center=float(center),width=float(width),
                  fwhm=float(width*(2.354820045 if c['model']=='gaussian' else 2.)),
                  center_G_nS=float(10.**(center-shift)) if -300<center-shift<300 else None)
        result['peaks'].append(peak)
        for j in (1+3*i,2+3*i,3+3*i):
            if hi[j]>lo[j] and min(abs(p[j]-lo[j]),abs(p[j]-hi[j]))<1e-4*max(hi[j]-lo[j],1):
                result['warnings'].append(f'峰 {i+1} 的参数触及边界，可能欠约束或需调整初始位置/范围。');break
    if len(x)<10*k: result['warnings'].append('相对峰数而言拟合箱数偏少，需警惕过拟合。')
    result['warnings'].append('数学分量数不等于已证实的物理电导峰数；未估计参数置信区间。')
    return result


def fit_joint(hist,config,shift):
    try:
        if len(hist)!=2: raise ValueError('联合拟合需要升扫、降扫两组散点。')
        up,down=hist
        if not np.array_equal(up['centers'],down['centers']): raise ValueError('升降扫的箱中心必须一致。')
        observations=np.column_stack([up['counts'],down['counts']]).astype(float)
        return fit_histogram(dict(centers=up['centers'],counts=observations.mean(axis=1),observations=observations),config,shift)
    except ValueError as exc:
        return dict(status='error',warnings=[str(exc)],config=config,shift=shift,peaks=[],converged=False,fit_scope='joint_up_down')


def export_peaks(out,result,config,histogram_settings):
    payload=dict(schema_version=2,fit_scope='joint_up_down',config=config,histogram_settings=histogram_settings,result=result,
                 slope_fit_bias_window_V=[-.1,.1],
                 method='One shared model fitted jointly to ALL unsmoothed up/down scatter observations, including zero-count bins. Rust bounded damped nonlinear least squares; each point weighted equally by default or individually by 1/max(count,1). Mean bin counts used ONLY for initial peak detection, optionally Gaussian-smoothed; counts are NOT summed.',
                 caution='Exploratory log-domain Gaussian/Lorentzian components, not verified physical peak count. center_G_nS is exponentiated log-center, not necessarily the linear-domain mode. No confidence intervals.')
    (out/'peak_fit.json').write_text(json.dumps(payload,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    with (out/'peaks.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.writer(stream)
        writer.writerow(['fit_scope','component','model','center_log_axis','center_G_nS','height_counts','width_sigma_or_gamma','FWHM_log_axis','baseline_counts','R2','RMSE','converged'])
        for p in result['peaks']:
            writer.writerow(['joint_up_down',p['index'],result['model'],p['center'],p['center_G_nS'],p['height'],p['width'],p['fwhm'],result['baseline'],result['r2'],result['rmse'],result['converged']])
    with (out/'peak_curves.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.writer(stream);writer.writerow(['direction','x_log_axis','original_count','fit_count','residual',*[f'component_{i+1}' for i in range(6)]])
        if result['status']=='fit':
            _,parts=evaluate(result['x'],result['parameters'],result['model'])
            for i,x in enumerate(result['x']):
                writer.writerow([result['directions'][i],x,result['counts'][i],result['prediction'][i],result['residual'][i],*[part[i] for part in parts],*['']*(6-len(parts))])
