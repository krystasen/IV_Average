//! Exploratory histogram peak detection and bounded damped least squares.
//! All pointers borrowed for one call; caller provides correctly sized buffers.
use std::slice;

#[no_mangle] pub extern "C" fn peaks_abi()->u32 {1}

#[no_mangle]
pub unsafe extern "C" fn peaks_detect(y:*const f64,n:usize,sigma:f64,prominence:f64,distance:usize,
                                      limit:usize,indices:*mut usize,smoothed:*mut f64)->i32 {
    if y.is_null() || indices.is_null() || smoothed.is_null() || n<3 || n>4000 || limit==0 || limit>6
        || !sigma.is_finite() || !(0.0..=10.0).contains(&sigma) || !prominence.is_finite() || prominence<0.0 {return -1;}
    let y=slice::from_raw_parts(y,n);
    if y.iter().any(|v|!v.is_finite() || *v<0.0) {return -1;}
    let smooth=slice::from_raw_parts_mut(smoothed,n);
    if sigma==0.0 {smooth.copy_from_slice(y);} else {
        let radius=(4.0*sigma).ceil() as isize;
        for i in 0..n {
            let (mut sum,mut weights)=(0.0,0.0);
            for j in -radius..=radius {
                let k=(i as isize+j).clamp(0,n as isize-1) as usize;
                let w=(-0.5*(j as f64/sigma).powi(2)).exp(); sum+=w*y[k]; weights+=w;
            } smooth[i]=sum/weights;
        }
    }
    let mut candidates=Vec::new(); let mut i=1;
    while i<n-1 {
        let mut end=i;
        while end+1<n && smooth[end+1]==smooth[i] {end+=1;}
        if end<n-1 && smooth[i]>smooth[i-1] && smooth[end]>smooth[end+1] {
            let mut left=smooth[i]; let mut right=smooth[i];
            for j in (0..i).rev() {if smooth[j]>smooth[i] {break;} left=left.min(smooth[j]);}
            for &v in &smooth[end+1..] {if v>smooth[i] {break;} right=right.min(v);}
            let p=smooth[i]-left.max(right);
            if p>=prominence && p>0.0 {candidates.push((p,(i+end)/2));}
        }
        i=end+1;
    }
    candidates.sort_by(|a,b| b.0.total_cmp(&a.0).then(a.1.cmp(&b.1)));
    let mut selected=Vec::<usize>::new();
    for (_,i) in candidates {
        if selected.iter().all(|&j| i.abs_diff(j)>=distance.max(1)) {selected.push(i);}
        if selected.len()==limit {break;}
    }
    selected.sort();
    slice::from_raw_parts_mut(indices,limit)[..selected.len()].copy_from_slice(&selected);
    selected.len() as i32
}

fn value_jac(x:f64,p:&[f64],model:u32,baseline:bool)->(f64,Vec<f64>) {
    let mut value=p[0]; let mut jac=vec![0.0;p.len()]; if baseline {jac[0]=1.0;}
    for k in (1..p.len()).step_by(3) {
        let (a,c,w)=(p[k],p[k+1],p[k+2]); let t=(x-c)/w;
        if model==0 {
            let q=(-0.5*t*t).exp(); value+=a*q;
            jac[k]=q; jac[k+1]=a*q*t/w; jac[k+2]=a*q*t*t/w;
        } else {
            let q=1.0/(1.0+t*t); value+=a*q;
            jac[k]=q; jac[k+1]=2.0*a*q*q*t/w; jac[k+2]=2.0*a*q*q*t*t/w;
        }
    } (value,jac)
}

fn objective(x:&[f64],y:&[f64],p:&[f64],model:u32,weighted:bool)->f64 {
    x.iter().zip(y).map(|(&x,&y)| {
        let r=y-value_jac(x,p,model,true).0;
        r*r/if weighted {y.max(1.0)} else {1.0}
    }).sum()
}

fn solve(mut a:Vec<Vec<f64>>,mut b:Vec<f64>)->Option<Vec<f64>> {
    let n=b.len();
    for i in 0..n {
        let pivot=(i..n).max_by(|&j,&k| a[j][i].abs().total_cmp(&a[k][i].abs()))?;
        if a[pivot][i].abs()<1e-18 {return None;}
        a.swap(i,pivot);b.swap(i,pivot);
        for j in i+1..n {
            let factor=a[j][i]/a[i][i];
            for k in i..n {a[j][k]-=factor*a[i][k];} b[j]-=factor*b[i];
        }
    }
    let mut solution=vec![0.0;n];
    for i in (0..n).rev() {
        solution[i]=(b[i]-(i+1..n).map(|j|a[i][j]*solution[j]).sum::<f64>())/a[i][i];
    }
    if solution.iter().all(|v|v.is_finite()) {Some(solution)} else {None}
}

// p/lo/hi length = 1+3*k: baseline, then height, center, sigma(Gauss)/gamma(Lorentz).
// status: 1 numerical stopping criterion, 0 iteration/damping limit, -1 invalid.
#[no_mangle]
pub unsafe extern "C" fn peaks_fit(x:*const f64,y:*const f64,n:usize,k:usize,model:u32,weighted:u32,
    baseline:u32,p:*mut f64,lo:*const f64,hi:*const f64,max_iter:usize,stats:*mut f64)->i32 {
    if x.is_null() || y.is_null() || p.is_null() || lo.is_null() || hi.is_null() || stats.is_null()
        || k==0 || k>6 || n<3*k+3 || n>8000 || model>1 || max_iter==0 || max_iter>1000 {return -1;}
    let (x,y)=(slice::from_raw_parts(x,n),slice::from_raw_parts(y,n));
    let m=1+3*k; let (lo,hi)=(slice::from_raw_parts(lo,m),slice::from_raw_parts(hi,m));
    let p=slice::from_raw_parts_mut(p,m);
    if x.iter().chain(y).chain(p.iter()).chain(lo).chain(hi).any(|v|!v.is_finite())
        // Equal x values are separate up/down observations in a joint fit.
        || y.iter().any(|v|*v<0.0) || x.windows(2).any(|w|w[0]>w[1])
        || lo.iter().zip(hi).any(|(a,b)|a>b) {return -1;}
    for i in 0..m {if p[i]<lo[i] || p[i]>hi[i] {return -1;}}
    if (3..m).step_by(3).any(|i|lo[i]<=0.0) {return -1;}
    let mut score=objective(x,y,p,model,weighted!=0); let mut lambda=1e-3;
    let mut converged=false;let mut iterations=0;
    for step in 0..max_iter {
        iterations=step+1;
        let mut a=vec![vec![0.0;m];m];let mut b=vec![0.0;m];
        for (&x,&y) in x.iter().zip(y) {
            let (prediction,jac)=value_jac(x,p,model,baseline!=0);
            let weight=if weighted!=0 {1.0/y.max(1.0)} else {1.0};
            for i in 0..m {
                if lo[i]==hi[i] {continue;}
                b[i]+=jac[i]*(y-prediction)*weight;
                for j in 0..m {if lo[j]!=hi[j] {a[i][j]+=jac[i]*jac[j]*weight;}}
            }
        }
        let projected_gradient=(0..m).filter(|&i| lo[i]!=hi[i] && !((p[i]<=lo[i] && b[i]<0.0)||(p[i]>=hi[i] && b[i]>0.0)))
            .map(|i|b[i].abs()).fold(0.0,f64::max);
        if projected_gradient<1e-7 {converged=true;break;}
        // Freeze outward-pointing active bounds; otherwise clamped baseline steps stall other peaks.
        for i in 0..m {
            if lo[i]==hi[i] || (p[i]<=lo[i] && b[i]<0.0) || (p[i]>=hi[i] && b[i]>0.0) {
                for j in 0..m {a[i][j]=0.0;a[j][i]=0.0;} a[i][i]=1.0;b[i]=0.0;
            }
        }
        for i in 0..m {a[i][i]+=lambda*(a[i][i]+1e-8);}
        let Some(delta)=solve(a,b) else {lambda*=10.0;continue;};
        let trial:Vec<f64>=(0..m).map(|i|(p[i]+delta[i]).clamp(lo[i],hi[i])).collect();
        let next=objective(x,y,&trial,model,weighted!=0);
        if next<score {
            let improvement=score-next;
            p.copy_from_slice(&trial);score=next;lambda=(lambda/3.0).max(1e-12);
            if improvement<1e-9*(1.0+score) {converged=true;break;}
        } else {lambda*=10.0;if lambda>1e14 {break;}}
    }
    let out=slice::from_raw_parts_mut(stats,4);
    out[0]=score;out[1]=iterations as f64;
    out[2]=objective(x,y,p,model,false);
    let mean=y.iter().sum::<f64>()/n as f64;
    let total=y.iter().map(|v|(v-mean).powi(2)).sum::<f64>();
    out[3]=if total>0.0 {1.0-out[2]/total} else {f64::NAN};
    if converged {1} else {0}
}

#[cfg(test)]mod tests {
    use super::*;
    #[test]fn known_gaussian(){
        let x:Vec<f64>=(0..100).map(|i|i as f64/25.0-2.0).collect();
        let y:Vec<f64>=x.iter().map(|v|3.0+20.0*(-0.5*((v-0.3)/0.25).powi(2)).exp()).collect();
        let mut p=[1.0,15.0,0.1,0.4];let lo=[0.0,0.0,-1.0,0.02];let hi=[10.0,100.0,1.0,1.0];let mut stats=[0.0;4];
        let code=unsafe{peaks_fit(x.as_ptr(),y.as_ptr(),100,1,0,0,1,p.as_mut_ptr(),lo.as_ptr(),hi.as_ptr(),300,stats.as_mut_ptr())};
        assert_eq!(code,1);for (a,b) in p.iter().zip([3.0,20.0,0.3,0.25]){assert!((a-b).abs()<1e-5);}
    }
    #[test]fn plateau_and_reject(){
        let y=[0.0,2.0,2.0,0.0,1.0,0.0];let mut indices=[0usize;6];let mut smooth=[0.0;6];
        assert_eq!(unsafe{peaks_detect(y.as_ptr(),6,0.0,0.5,1,6,indices.as_mut_ptr(),smooth.as_mut_ptr())},2);
        assert_eq!(&indices[..2],&[1,4]);
        assert_eq!(unsafe{peaks_detect(std::ptr::null(),6,0.0,0.5,1,6,indices.as_mut_ptr(),smooth.as_mut_ptr())},-1);
    }
}
