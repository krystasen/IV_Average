"""Independent IV Average desktop. Tk owns UI; worker owns batch IO/native compute."""
from pathlib import Path
import argparse
import ctypes
import sys
import queue
import threading
import time
import copy
import json
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import numpy as np
import matplotlib
matplotlib.use('TkAgg')
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from average_core import run_batch, distributions, export_data, finish_export
from peak_core import DEFAULT as PEAK_DEFAULT, fit_joint, evaluate, export_peaks


BASE = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve().parent
matplotlib.rcParams.update({'font.family':['Microsoft YaHei','DejaVu Sans'], 'axes.unicode_minus':False,
                            'font.size':9, 'path.simplify':False})
UP, DOWN = '#257796', '#d16b48'
BG, INK, MUTED = '#f4f6f8', '#182d3a', '#607888'


class AverageApp(tk.Tk):
    def __init__(self):
        ctypes.windll.user32.SetProcessDPIAware()
        super().__init__()
        self.title('IV Average · 升降扫电导分布')
        self.geometry('1500x1020')
        self.minsize(1180, 900)
        self.configure(bg=BG)
        self.batch = None
        self.worker = None
        self.cancel_event = threading.Event()
        self.messages = queue.Queue()
        self.closing = False
        self.hist = None
        self.applied_settings = None
        self.peak_config=copy.deepcopy(PEAK_DEFAULT)
        self.peak_result=None
        self.peak_key=None
        self.auto_peaks=tk.BooleanVar(value=True)
        self.path_var = tk.StringVar(value='选择含 TDMS 的文件夹')
        self.status = tk.StringVar(value='就绪')
        self.result_name = tk.StringVar(value='Results')
        self.lower = tk.StringVar(value='-2')
        self.upper = tk.StringVar(value='2')
        self.width = tk.StringVar(value='0.05')
        self.cards = {key:tk.StringVar(value='—') for key in ('files','up','down','elapsed')}
        self.caption = tk.StringVar(value='')
        self.summary = tk.StringVar(value='')
        self.mean_mode = tk.StringVar(value='均值 I–V')
        style = ttk.Style(self)
        style.theme_use('clam')
        style.configure('.',font=('Microsoft YaHei',10),background=BG,foreground=INK)
        style.configure('TFrame',background=BG)
        style.configure('TLabel',background=BG)
        style.configure('Muted.TLabel',foreground=MUTED)
        style.configure('TButton',background='white',foreground=INK,bordercolor='#dfe6eb',lightcolor='white',darkcolor='white',padding=(12,8),borderwidth=1,focuscolor=UP,focusthickness=2)
        style.map('TButton',background=[('pressed','#d9e8f3'),('active','#eaf1f6')],foreground=[('disabled','#99a8b1')],bordercolor=[('focus',UP)])
        style.configure('Primary.TButton',background=UP,foreground='white',bordercolor=UP,lightcolor=UP,darkcolor=UP)
        style.map('Primary.TButton',background=[('disabled','#d5e0e6'),('pressed','#185267'),('active','#328ba9')],foreground=[('disabled','#8c9da7'),('!disabled','white')])
        style.configure('Small.TButton',padding=(9,5),font=('Microsoft YaHei',9))
        for name in ('TEntry','TCombobox'):
            style.configure(name,fieldbackground='white',background='white',bordercolor='#dfe6eb',lightcolor='white',darkcolor='white',padding=6)
        style.map('TCombobox',fieldbackground=[('readonly','white')],selectbackground=[('readonly','white')],selectforeground=[('readonly',INK)])
        style.configure('Horizontal.TProgressbar',background=UP,troughcolor='#e0e7ec',borderwidth=0)
        header = tk.Frame(self,bg='#142d3c',padx=24,pady=12)
        header.pack(fill='x')
        tk.Label(header,text='IV Average',bg='#142d3c',fg='white',font=('Segoe UI',21,'bold')).pack(side='left')
        tk.Label(header,text=' /  中心 ±0.1 V 电导分布',bg='#142d3c',fg='#adc3d2',font=('Microsoft YaHei',11)).pack(side='left',padx=12)
        tk.Label(header,text='Rust  ENGINE',bg='#234252',fg='#c9e1ed',padx=10,pady=4,font=('Segoe UI',9,'bold')).pack(side='right')

        footer = ttk.Frame(self,padding=(24,8))
        footer.pack(side='bottom',fill='x')
        ttk.Label(footer,textvariable=self.status,style='Muted.TLabel',wraplength=900,font=('Microsoft YaHei',9)).pack(side='left')
        ttk.Label(footer,text='原始分布 · 未平滑',style='Muted.TLabel',font=('Microsoft YaHei',9)).pack(side='right')
        actions = ttk.Frame(self,padding=(24,12,24,6))
        actions.pack(fill='x')
        self.open_button = ttk.Button(actions,text='打开文件夹',style='Primary.TButton',command=lambda:self.guard(self.choose_folder))
        self.open_button.pack(side='left')
        ttk.Label(actions,textvariable=self.path_var,style='Muted.TLabel',width=65).pack(side='left',padx=12,fill='x',expand=True)
        self.cancel_button = ttk.Button(actions,text='取消导入',command=self.cancel_import,state='disabled')
        self.cancel_button.pack(side='left',padx=6)
        self.export_button = ttk.Button(actions,text='导出结果',command=lambda:self.guard(self.export),state='disabled')
        self.export_button.pack(side='left')
        self.progress = ttk.Progressbar(self,mode='determinate')
        self.progress.pack(fill='x',padx=24,pady=(0,8))

        stats = ttk.Frame(self,padding=(24,0,24,8))
        stats.pack(fill='x')
        for i,(key,label) in enumerate([('files','纳入 / 文件总数'),('up','升扫 · 箱内样本'),('down','降扫 · 箱内样本'),('elapsed','导入与统计')]):
            card=tk.Frame(stats,bg='white',padx=16,pady=7,highlightbackground='#e2e9ed',highlightthickness=1)
            card.grid(row=0,column=i,sticky='nsew',padx=(0,10) if i<3 else 0)
            stats.columnconfigure(i,weight=1,uniform='stat')
            tk.Label(card,text=label,bg='white',fg=MUTED,font=('Microsoft YaHei',9)).pack(anchor='w')
            tk.Label(card,textvariable=self.cards[key],bg='white',fg=UP if key=='up' else DOWN if key=='down' else INK,font=('Segoe UI',20,'bold')).pack(anchor='w')

        config=ttk.Frame(self,padding=(24,0,24,6))
        config.pack(fill='x')
        ttk.Label(config,text='分布轴 log₁₀(G/nS)',style='Muted.TLabel').pack(side='left',padx=(0,12))
        self.entries=[]
        for label,var in [('从',self.lower),('到',self.upper),('箱宽',self.width)]:
            ttk.Label(config,text=label,style='Muted.TLabel').pack(side='left',padx=(0,5))
            entry=ttk.Entry(config,textvariable=var,width=6)
            entry.pack(side='left',padx=(0,10))
            entry.bind('<Return>',lambda event:self.guard(self.replot))
            self.entries.append(entry)
        self.replot_button=ttk.Button(config,text='更新分箱',style='Small.TButton',command=lambda:self.guard(self.replot))
        self.replot_button.pack(side='left')
        self.reset_button=ttk.Button(config,text='默认',style='Small.TButton',command=self.reset_bins)
        self.reset_button.pack(side='left',padx=6)
        ttk.Label(config,text='结果名',style='Muted.TLabel').pack(side='left',padx=(14,6))
        ttk.Entry(config,textvariable=self.result_name,width=14).pack(side='left')
        ttk.Button(config,text='方法 / 日志',style='Small.TButton',command=self.show_details).pack(side='right')

        ttk.Label(self,textvariable=self.summary,style='Muted.TLabel',font=('Microsoft YaHei',9),padding=(24,0,24,4),wraplength=1400).pack(fill='x')
        plot_frame=ttk.Frame(self,padding=(18,0,18,0))
        plot_frame.pack(fill='both',expand=True)
        controls=ttk.Frame(plot_frame,padding=(6,5))
        controls.pack(side='bottom',fill='x')
        self.mean_combo=ttk.Combobox(controls,textvariable=self.mean_mode,values=['均值 I–V','仅升扫均值','仅降扫均值'],state='readonly',width=12)
        self.mean_combo.pack(side='right')
        self.mean_combo.bind('<<ComboboxSelected>>',lambda event:self.guard(self.replot))
        self.peak_button=ttk.Button(controls,text='寻峰 / 拟合…',style='Primary.TButton',command=lambda:self.guard(self.open_peaks))
        self.peak_button.pack(side='right',padx=10)
        self.peak_check=ttk.Checkbutton(controls,text='自动寻峰拟合',variable=self.auto_peaks,command=lambda:self.guard(self.replot))
        self.peak_check.pack(side='right',padx=6)
        self.figure=Figure(figsize=(12,7),dpi=100,layout='constrained',facecolor='white')
        self.axes=self.figure.subplots(2,2).flatten()
        self.canvas=FigureCanvasTkAgg(self.figure,master=plot_frame)
        widget=self.canvas.get_tk_widget()
        widget.bind('<Map>',lambda event:widget.after_idle(lambda:widget.event_generate('<Configure>',width=widget.winfo_width(),height=widget.winfo_height())),add='+')
        self.toolbar=NavigationToolbar2Tk(self.canvas,plot_frame,pack_toolbar=False)
        self.canvas.mpl_connect('button_press_event',self.inspect_bin)
        for text,callback in [('复位',self.toolbar.home),('平移',self.toolbar.pan),('缩放',self.toolbar.zoom),('保存图片',self.toolbar.save_figure)]:
            ttk.Button(controls,text=text,style='Small.TButton',command=callback).pack(side='left',padx=(0,6))
        widget.pack(fill='both',expand=True)
        self.prepare_axes()
        self.axes[0].text(.5,.5,'打开文件夹，自动生成统计图',transform=self.axes[0].transAxes,ha='center',color=MUTED)
        self.after_id=self.after(50,self.poll)
        self.protocol('WM_DELETE_WINDOW',self.close)

    def guard(self, callback):
        try: return callback()
        except Exception as exc:
            self.status.set(str(exc))
            messagebox.showerror('操作失败',str(exc),parent=self)

    def choose_folder(self):
        path=filedialog.askdirectory(parent=self,title='选择 TDMS 文件夹',initialdir=BASE.parent)
        if path: self.start_import(path)

    def busy(self, value):
        state='disabled' if value else 'normal'
        for button in (self.open_button,self.replot_button,self.reset_button): button.configure(state=state)
        self.export_button.configure(state='normal' if not value and self.batch and self.batch.count else 'disabled')
        self.cancel_button.configure(state='normal' if value else 'disabled')
        self.mean_combo.configure(state='disabled' if value else 'readonly')
        for entry in self.entries: entry.configure(state=state)
        self.peak_button.configure(state=state)
        self.peak_check.configure(state=state)

    def start_import(self, folder):
        if self.worker and self.worker.is_alive():
            raise ValueError('请先等待当前导入结束或取消。')
        folder=Path(folder).resolve()
        if not folder.is_dir(): raise ValueError('数据目录不存在。')
        self.batch=None; self.hist=None; self.applied_settings=None
        self.peak_result=None;self.peak_key=None
        self.cancel_event.clear()
        self.path_var.set(str(folder))
        self.progress.configure(value=0,maximum=1)
        for var in self.cards.values(): var.set('—')
        self.summary.set('')
        self.prepare_axes(); self.canvas.draw_idle()
        self.status.set('正在读取…')
        self.busy(True)
        def work():
            last=0.
            def progress(done,total,name,included,failed):
                nonlocal last
                now=time.monotonic()
                if now-last>.075 or done==total:
                    self.messages.put(('progress',(done,total,name,included,failed)))
                    last=now
            try:
                batch=run_batch(folder,self.cancel_event,progress)
                self.messages.put(('done',batch))
            except Exception as exc: self.messages.put(('error',str(exc)))
        self.worker=threading.Thread(target=work,name='iv-average-import',daemon=True)
        self.worker.start()

    def cancel_import(self):
        self.cancel_event.set()
        self.status.set('正在取消，保留已完成的部分并明确标记。')

    def poll(self):
        while True:
            try: kind,value=self.messages.get_nowait()
            except queue.Empty: break
            if kind=='progress':
                done,total,name,included,failed=value
                self.progress.configure(value=done,maximum=total)
                self.status.set(f'{done:,} / {total:,}  ·  {name}  ·  失败 {failed}')
            elif kind=='done':
                self.worker.join()  # done message is the worker's final action; no UI calls in worker.
                self.batch=value
                self.busy(False)
                self.progress.configure(value=value.processed,maximum=len(value.files))
                self.cards['files'].set(f'{value.count:,} / {len(value.files):,}')
                self.cards['elapsed'].set(f'{value.elapsed:.2f} s')
                self.guard(self.replot)
                self.status.set(('已取消 · 部分结果' if value.cancelled else '导入完成')+f'  ·  失败 {len(value.errors)}')
            elif kind=='error':
                self.worker.join()
                self.busy(False)
                self.status.set('导入失败：'+value)
        if self.closing:
            if not self.worker or not self.worker.is_alive():
                self.destroy(); return
        self.after_id=self.after(50,self.poll)

    def settings(self):
        return dict(lower=float(self.lower.get()),upper=float(self.upper.get()),width=float(self.width.get()),shift=0.)

    def reset_bins(self):
        self.lower.set('-2'); self.upper.set('2'); self.width.set('0.05')
        self.guard(self.replot)

    def prepare_axes(self):
        for ax in self.axes:
            ax.clear(); ax.set_facecolor('white')
            ax.spines[['top','right']].set_visible(False)
            for edge in ('left','bottom'): ax.spines[edge].set_color('#d9e3e9')
            ax.tick_params(colors=MUTED,labelsize=8,length=0,pad=5)
            ax.grid(axis='y',color='#e5edf1',linewidth=.6)
            ax.set_axisbelow(True)
        for ax,title in zip(self.axes,['平均 I–V','升降扫分布对比','升扫直方图','降扫直方图']):
            ax.set_title(title,loc='left',fontsize=11,color=INK,pad=10)

    def replot(self):
        if self.worker and self.worker.is_alive(): return
        if not self.batch or not self.batch.count:
            if self.batch: self.summary.set('没有有效数据；请打开“方法 / 日志”查看原因。')
            return
        settings=self.settings()
        hist=distributions(self.batch,**settings)  # Validate before replacing current figure.
        self.hist=hist; self.applied_settings=settings
        self.prepare_axes()
        x,y=self.batch.grid,self.batch.mean
        for direction,color,sl,label in [(0,UP,slice(0,40001),'升扫'),(1,DOWN,slice(40000,80000),'降扫')]:
            if self.mean_mode.get()=='仅升扫均值' and direction==1: continue
            if self.mean_mode.get()=='仅降扫均值' and direction==0: continue
            self.axes[0].plot(x[sl],y[sl],color=color,lw=.8,label=label)
        self.axes[0].axvspan(-.1,.1,color=UP,alpha=.07)
        self.axes[0].set_xlabel('Sample Bias (V)',fontsize=9)
        self.axes[0].set_ylabel('Mean current (nA)',fontsize=9)
        self.axes[0].legend(frameon=False,fontsize=8)
        self.axes[0].set_title(f'平均 I–V  ·  n = {self.batch.count:,}',loc='left',fontsize=11,color=INK)
        xlabel='log₁₀(G / nS)'
        for i,(h,color,label) in enumerate(zip(hist,[UP,DOWN],['升扫','降扫'])):
            self.axes[1].scatter(h['centers'],h['counts'],s=15,color=color,label=label,alpha=.85,linewidths=0)
            ax=self.axes[i+2]
            if len(h['counts']) >= 512:
                ax.stairs(h['counts'], h['edges'], fill=True, color=color, alpha=.78, linewidth=0)
            else:
                ax.bar(h['centers'],h['counts'],width=settings['width']*.9,color=color,alpha=.78,linewidth=0)
            ax.set_title(label+f'直方图  ·  n = {int(h["counts"].sum()):,}',loc='left',fontsize=11,color=INK)
            self.cards['up' if i==0 else 'down'].set(f'{int(h["counts"].sum()):,}')
        for ax in self.axes[1:]:
            ax.set_xlabel(xlabel,fontsize=9); ax.set_ylabel('Counts',fontsize=9)
            ax.set_xlim(settings['lower'],settings['upper'])
            ax.set_ylim(bottom=0)
        self.axes[1].legend(frameon=False,fontsize=8)
        up,down=hist
        prefix='已取消：仅部分结果  ·  ' if self.batch.cancelled else ''
        self.summary.set(prefix+f'斜率拟合：中心 −0.1～+0.1 V    非正/无定义：升 {up["undefined"]} · 降 {down["undefined"]}    范围外：升 {up["below"]+up["above"]} · 降 {down["below"]+down["above"]}    文件失败：{len(self.batch.errors)}')
        if self.auto_peaks.get():
            key=(id(self.batch),json.dumps(settings,sort_keys=True),json.dumps(self.peak_config,sort_keys=True))
            if key!=self.peak_key:
                self.peak_result=fit_joint(hist,self.peak_config,settings['shift']);self.peak_key=key
            result=self.peak_result
            if result['status']=='fit':
                grid=np.linspace(result['x'][0],result['x'][-1],500)
                curve,_=evaluate(grid,result['parameters'],result['model'])
                self.axes[1].plot(grid,curve,color=INK,lw=1.7,ls='-' if result['converged'] else '--',label='联合拟合')
                self.axes[1].legend(frameon=False,fontsize=8)
                label=str(len(result['peaks']))+('' if result['converged'] else '(未收敛)')
            else:label='无峰' if result['status']=='no_peaks' else '参数需调整'
            self.summary.set(self.summary.get()+f'    联合拟合：{label} 个分量（探索性）')
        else:
            self.peak_result=None;self.peak_key=None
        self.toolbar.update(); self.canvas.draw_idle()

    def open_peaks(self):
        if self.worker and self.worker.is_alive():raise ValueError('请先等待导入完成。')
        if not self.hist:raise ValueError('请先导入有效数据。')
        self.auto_peaks.set(True);self.replot()
        from peak_dialog import PeakDialog
        return PeakDialog(self)

    def show_details(self):
        dialog=tk.Toplevel(self); dialog.title('方法与导入日志'); dialog.geometry('850x570')
        box=tk.Text(dialog,wrap='word',font=('Microsoft YaHei',10),padx=18,pady=18)
        box.pack(fill='both',expand=True)
        method=('Rust 解析 TDMS、OLS、逐点均值和直方图。\n'
                '电导拟合：升扫和降扫各自只使用实测 Bias −0.1～+0.1 V 的点；两端的 I–t 干扰不进入斜率、散点、直方图或寻峰。\n'
                '均值：所有成功且 Bias 网格一致的文件等权逐点平均；不自动按 Good/R² 筛选，不插值。\n'
                '直方图：默认 -2 到 2，共 80 箱，箱宽 0.05；左闭右开，末箱含右端。散点是箱中心与计数，不是独立文件散点。\n'
                '单位：用户于 2026-09-26 更正 Bias 为 V、Current 为 nA；斜率 nA/V 数值即 nS，对数横轴是 log10(G/nS)。\n'
                '负/零斜率或无定义值不取对数，单独计数；上下界外也单独计数。不会把直方图局部波动直接认定为物理电导峰。\n'
                '仅支持经验证的 80000 点先升后降、规则小端 float64 TDMS；DAQmx、缩放、未完整写入等会报错。\n'
                '取消后显示和导出的均为已完成部分；不会伪装为完整结果。原始文件从不改写。\n'
                '原版依据：第二 EXE 提取的拟合、分箱常量和累加/除法逻辑；尚未在 LabVIEW 中逐项动态对照。\n')
        box.insert('end',method)
        box.insert('end','\n寻峰拟合：原始局部峰 / 平滑辅助定位 / 手动位置；高斯或洛伦兹数学模型，升降扫全部散点共同拟合一套参数。\n'
                         '自动峰数最多 6；范围边界不自动视为峰，可手动指定。两方向平均箱计数仅用于定位种子；拟合包含两方向每个原始散点（含零计数），不相加计数。\n'
                         '计数权重是 1/max(Count,1) 的加权最小二乘，不是 Poisson 最大似然。多峰拟合存在局部最优；需检查残差、边界警告及箱宽敏感性。\n'
                         '分量中心、宽度在 log 横轴上定义，10^中心换算 nS 不等同于线性分布众数；不输出未经估计的置信区间。\n')
        if self.batch:
            box.insert('end',f'\n总数 {len(self.batch.files)}；处理 {self.batch.processed}；纳入 {self.batch.count}；失败 {len(self.batch.errors)}；取消 {self.batch.cancelled}\n')
            for record in self.batch.errors: box.insert('end',record['file']+': '+record['error']+'\n')
        box.configure(state='disabled')

    def inspect_bin(self,event):
        if not self.hist or event.xdata is None or event.inaxes not in self.axes[1:] or self.toolbar.mode:
            return
        edges=self.hist[0]['edges']
        if event.xdata<edges[0] or event.xdata>edges[-1]: return
        index=min(len(edges)-2,max(0,int(np.searchsorted(edges,event.xdata,side='right')-1)))
        up,down=self.hist
        self.status.set(f'箱 [{edges[index]:.3f}, {edges[index+1]:.3f}{"]" if index==len(edges)-2 else ")"}'
                        f'  ·  中心 {up["centers"][index]:.3f}  ·  升扫 {up["counts"][index]}  ·  降扫 {down["counts"][index]}')

    def export(self,parent=None):
        if self.worker and self.worker.is_alive(): raise ValueError('请等待导入结束或取消。')
        if not self.batch or not self.batch.count: raise ValueError('没有可导出数据。')
        if parent is None:
            parent=filedialog.askdirectory(parent=self,title='选择结果输出父目录',initialdir=BASE / 'outputs' if (BASE/'outputs').exists() else BASE)
        if not parent: return
        self.replot()
        out=export_data(self.batch,parent,self.result_name.get(),self.applied_settings)
        self.figure.savefig(out/'overview.png',dpi=180)
        self.figure.savefig(out/'overview.svg')
        self.canvas.draw()
        if self.auto_peaks.get():
            export_peaks(out,self.peak_result,self.peak_config,self.applied_settings)
        finish_export(out)
        self.status.set('已导出：'+str(out))
        return out

    def close(self):
        if self.worker and self.worker.is_alive():
            self.closing=True; self.cancel_event.set(); self.status.set('等待当前文件处理完成后退出…')
        else:
            self.after_cancel(self.after_id); self.destroy()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description='Independent IV Average')
    parser.add_argument('folder',nargs='?')
    args=parser.parse_args()
    app=AverageApp()
    if args.folder: app.after(100,lambda:app.guard(lambda:app.start_import(args.folder)))
    app.mainloop()
