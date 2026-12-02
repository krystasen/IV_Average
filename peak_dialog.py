"""Joint up/down peak workbench: one model, editable seeds, per-observation residuals."""
import copy
import tkinter as tk
from tkinter import ttk,messagebox
import numpy as np
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg,NavigationToolbar2Tk
from peak_core import DEFAULT,validate,evaluate

ALGORITHMS={'平滑辅助寻峰':'smooth','原始局部峰':'local','手动峰中心':'manual'}
MODELS={'高斯 Gaussian':'gaussian','洛伦兹 Lorentzian':'lorentzian'}


class PeakDialog(tk.Toplevel):
    def __init__(self,parent):
        super().__init__(parent)
        self.parent=parent
        self.title('寻峰与拟合 · IV Average')
        self.geometry('1320x940');self.minsize(1180,900)
        self.configure(bg='#f4f6f8');self.transient(parent);self.grab_set()
        self.vars={key:tk.StringVar() for key in ('algorithm','model','count','lower','upper','prominence','distance','sigma','centers','motion')}
        self.baseline=tk.BooleanVar();self.weighted=tk.BooleanVar()
        self.status=tk.StringVar()
        header=tk.Frame(self,bg='#142d3c',padx=22,pady=12);header.pack(fill='x')
        tk.Label(header,text='Peak Studio',font=('Segoe UI',19,'bold'),bg='#142d3c',fg='white').pack(side='left')
        tk.Label(header,text='探索性分解 · 非物理峰数判定',font=('Microsoft YaHei',10),bg='#142d3c',fg='#bfd1db').pack(side='right')
        footer=ttk.Frame(self,padding=(20,10));footer.pack(side='bottom',fill='x')
        ttk.Label(footer,textvariable=self.status,wraplength=1100,font=('Microsoft YaHei',9)).pack(anchor='w')
        body=ttk.Frame(self,padding=16);body.pack(fill='both',expand=True)
        sidebar=ttk.Frame(body,width=330,padding=(0,0,12,0));sidebar.pack(side='left',fill='y');sidebar.pack_propagate(False)
        actions=ttk.Frame(sidebar);actions.pack(side='bottom',fill='x',pady=(8,0))
        self.apply_button=ttk.Button(actions,text='寻峰并拟合',style='Primary.TButton',command=self.apply)
        self.apply_button.pack(fill='x',pady=(0,5))
        ttk.Button(actions,text='恢复默认参数',command=self.reset).pack(fill='x')
        scroll=tk.Canvas(sidebar,bg='#f4f6f8',highlightthickness=0,width=294)
        scrollbar=ttk.Scrollbar(sidebar,orient='vertical',command=scroll.yview)
        scrollbar.pack(side='right',fill='y');scroll.pack(side='left',fill='both',expand=True)
        scroll.configure(yscrollcommand=scrollbar.set)
        side=ttk.Frame(scroll)
        content=scroll.create_window((0,0),window=side,anchor='nw')
        side.bind('<Configure>',lambda event:scroll.configure(scrollregion=scroll.bbox('all')))
        scroll.bind('<Configure>',lambda event:scroll.itemconfigure(content,width=event.width))
        ttk.Label(side,text='数据与模型',font=('Microsoft YaHei',12,'bold')).pack(anchor='w',pady=(0,10))
        ttk.Label(side,text='升扫 + 降扫 · 全部散点联合拟合',font=('Microsoft YaHei',9)).pack(anchor='w',pady=(0,12))
        fields=[('algorithm','寻峰算法',list(ALGORITHMS)),('model','拟合峰型',list(MODELS)),
                ('count','峰数',['自动（最多6）','1','2','3','4','5','6']),
                ('lower','拟合下限',None),('upper','拟合上限',None),
                ('prominence','最小突出度 %',None),('distance','最小间距 / 箱',None),('sigma','寻峰平滑 σ / 箱',None),
                ('motion','中心可移动 ±',None)]
        grid=ttk.Frame(side);grid.pack(fill='x')
        grid.columnconfigure(1,weight=1)
        for row,(key,label,options) in enumerate(fields):
            ttk.Label(grid,text=label,font=('Microsoft YaHei',9)).grid(row=row,column=0,sticky='w',padx=(0,8),pady=4)
            widget=ttk.Combobox(grid,textvariable=self.vars[key],values=options,state='readonly',width=16) if options else ttk.Entry(grid,textvariable=self.vars[key],width=16)
            widget.grid(row=row,column=1,sticky='ew',pady=4)
        ttk.Label(side,text='手动峰中心（逗号分隔）',font=('Microsoft YaHei',9)).pack(anchor='w',pady=(12,4))
        self.center_entry=ttk.Entry(side,textvariable=self.vars['centers'])
        self.center_entry.pack(fill='x')
        ttk.Label(side,text='点击右侧图添加；输入值为当前横轴。\n中心可移动设为 0 可固定位置。',font=('Microsoft YaHei',8),foreground='#607888').pack(anchor='w',pady=5)
        ttk.Checkbutton(side,text='拟合常数背景',variable=self.baseline).pack(anchor='w',pady=3)
        ttk.Checkbutton(side,text='计数权重 1/max(Count,1)',variable=self.weighted).pack(anchor='w',pady=3)
        ttk.Label(side,text='均值/平滑仅用于定位；拟合全部散点。\n升降扫计数不相加，共用一套峰参数。',font=('Microsoft YaHei',8),foreground='#607888').pack(anchor='w',pady=12)
        right=ttk.Frame(body);right.pack(side='right',fill='both',expand=True)
        self.tree=ttk.Treeview(right,columns=('n','center','g','height','fwhm'),show='headings',height=5)
        for key,label,width in [('n','分量',45),('center','中心 / 当前log轴',140),('g','10^中心换算 nS',140),('height','高度 / Counts',120),('fwhm','FWHM / log轴',140)]:
            self.tree.heading(key,text=label);self.tree.column(key,width=width,anchor='center')
        self.tree.pack(side='bottom',fill='x',pady=(8,0))
        self.figure=Figure(figsize=(8,6),dpi=100,layout='constrained',facecolor='white')
        self.ax,self.resid=self.figure.subplots(2,1,gridspec_kw={'height_ratios':[3,1]})
        self.canvas=FigureCanvasTkAgg(self.figure,master=right)
        widget=self.canvas.get_tk_widget()
        widget.bind('<Map>',lambda event:widget.after_idle(lambda:widget.event_generate('<Configure>',width=widget.winfo_width(),height=widget.winfo_height())),add='+')
        self.toolbar=NavigationToolbar2Tk(self.canvas,right,pack_toolbar=False)
        nav=ttk.Frame(right);nav.pack(side='bottom',fill='x')
        for text,fn in [('复位',self.toolbar.home),('缩放',self.toolbar.zoom),('保存图',self.toolbar.save_figure)]:
            ttk.Button(nav,text=text,style='Small.TButton',command=fn).pack(side='left',padx=(0,5))
        widget.pack(fill='both',expand=True)
        self.canvas.mpl_connect('button_press_event',self.click)
        self.seed_lines=[]
        self.load()

    def load_config(self,c):
        shift=self.parent.applied_settings['shift']
        self.vars['algorithm'].set(next(k for k,v in ALGORITHMS.items() if v==c['algorithm']))
        self.vars['model'].set(next(k for k,v in MODELS.items() if v==c['model']))
        self.vars['count'].set(str(c['count']) if c['count'] else '自动（最多6）')
        for key in ('lower','upper'):self.vars[key].set('' if c[key] is None else f'{c[key]+shift:g}')
        for key in ('prominence','distance','sigma','motion'):self.vars[key].set(str(c[key]))
        self.vars['centers'].set(', '.join(f'{v+shift:.5g}' for v in c['centers']))
        self.baseline.set(c['baseline']);self.weighted.set(c['weighted'])

    def load(self):
        self.load_config(self.parent.peak_config);self.draw()

    def reset(self):self.load_config(copy.deepcopy(DEFAULT))

    def read_config(self):
        shift=self.parent.applied_settings['shift'];v={k:var.get().strip() for k,var in self.vars.items()}
        c=dict(algorithm=ALGORITHMS[v['algorithm']],model=MODELS[v['model']],count=0 if v['count'].startswith('自动') else int(v['count']),
               lower=float(v['lower'])-shift if v['lower'] else None,upper=float(v['upper'])-shift if v['upper'] else None,
               prominence=float(v['prominence']),distance=int(v['distance']),sigma=float(v['sigma']),motion=float(v['motion']),
               centers=[float(s.strip())-shift for s in v['centers'].replace('，',',').split(',') if s.strip()],
               baseline=self.baseline.get(),weighted=self.weighted.get())
        return validate(c)

    def apply(self):
        try:
            c=self.read_config()
            self.parent.peak_config=c
            self.parent.auto_peaks.set(True)
            self.parent.replot();self.draw()
        except Exception as exc:messagebox.showerror('参数错误',str(exc),parent=self)

    def click(self,event):
        if event.inaxes!=self.ax or event.xdata is None or self.toolbar.mode or event.button!=1:return
        try:
            values=[float(s) for s in self.vars['centers'].get().replace('，',',').split(',') if s.strip()]
        except ValueError:values=[]
        if len(values)>=6:
            self.status.set('最多 6 个手动中心；请编辑输入框删除不需要的位置。');return
        values.append(event.xdata);values.sort()
        self.vars['centers'].set(', '.join(f'{v:.5g}' for v in values))
        self.vars['algorithm'].set('手动峰中心');self.vars['count'].set('自动（最多6）')
        self.seed_lines.append(self.ax.axvline(event.xdata,color='#d18b20',ls=':',lw=1))
        self.status.set('位置已加入输入框；点击“寻峰并拟合”应用。')
        self.canvas.draw_idle()

    def draw(self):
        self.ax.clear();self.resid.clear();self.seed_lines=[];self.tree.delete(*self.tree.get_children())
        for h,color,label in zip(self.parent.hist,['#257796','#d16b48'],['升扫','降扫']):
            self.ax.scatter(h['centers'],h['counts'],s=23,color=color,label=label,alpha=.8)
        result=self.parent.peak_result
        if result and result['status']=='fit':
            grid=np.linspace(result['x'][0],result['x'][-1],600)
            prediction,parts=evaluate(grid,result['parameters'],result['model'])
            self.ax.plot(grid,prediction,color='#173b52',lw=1.8,label='联合拟合' if result['converged'] else '联合拟合（未收敛）')
            for i,part in enumerate(parts):self.ax.plot(grid,part+result['baseline'],ls='--',lw=1,label=f'分量 {i+1} + 背景')
            self.resid.axhline(0,color='#8395a1',lw=.8)
            for direction,color,label in [('up','#257796','升扫'),('down','#d16b48','降扫')]:
                mask=np.array(result['directions'])==direction
                self.resid.scatter(np.array(result['x'])[mask],np.array(result['residual'])[mask],s=12,color=color,label=label)
            for p in result['peaks']:
                self.tree.insert('','end',values=(p['index'],f'{p["center"]:.5g}',f'{p["center_G_nS"]:.5g}' if p['center_G_nS'] is not None else '—',f'{p["height"]:.4g}',f'{p["fwhm"]:.4g}'))
            r2='—' if result['r2'] is None else f'{result["r2"]:.4f}'
            self.status.set(f'联合拟合 · {len(result["counts"])} 个散点 · {len(result["peaks"])} 个数学分量 · R² {r2} · RMSE {result["rmse"]:.3g} · '+('已收敛' if result['converged'] else '未收敛')+'\n'+'；'.join(result['warnings']))
        elif result:self.status.set('；'.join(result['warnings']))
        else:self.status.set('点击“寻峰并拟合”开始。')
        self.ax.set_title('升扫 + 降扫 · 联合峰模型分解',loc='left',fontsize=12)
        self.ax.set_ylabel('Counts');self.resid.set_ylabel('残差')
        self.resid.set_xlabel('log₁₀(G / nS)')
        self.ax.legend(frameon=False,fontsize=8)
        for ax in (self.ax,self.resid):
            ax.spines[['top','right']].set_visible(False);ax.grid(axis='y',color='#e5edf1',lw=.6)
            ax.set_xlim(h['edges'][0],h['edges'][-1])
        self.ax.set_ylim(bottom=0)
        self.toolbar.update();self.canvas.draw_idle()
