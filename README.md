# IV Average

批量读取同一目录下的 I–V TDMS 文件，绘制平均 I–V 曲线、升降扫分布散点和直方图，并对两组散点进行联合寻峰拟合。

**[下载 Windows x64 便携版 ZIP](https://github.com/krystasen/IV_Average/releases/latest/download/IV_Average-Windows-x64.zip)** · [所有版本](https://github.com/krystasen/IV_Average/releases)

完整解压 ZIP 到可写目录，保留 `_internal`，双击 `IV_Average.exe`。运行环境和 Rust 数值库均已包含，可离线运行。首次公开版在 Windows 11 x64 验证，EXE 尚未签名。

## 使用

打开含 TDMS 文件的文件夹后，软件读取数据并计算四张图。点击“寻峰 / 拟合…”可调整峰型、峰数和初始位置。“导出结果”可保存图像、逐文件斜率、直方图计数和联合拟合残差。峰分量为统计拟合结果。

此版本的 Rust 读取器支持规则小端 float64 Bias / Current、80,000 点先升后降的扫描，共用 Bias 网格。电导拟合使用中心 ±0.1 V。图中横轴为 V、电流为 nA，斜率数值为 nS。

## 从源码运行与打包

在 Windows x64 安装带 Tk 的 CPython 3.12、PowerShell 7 和 Rust GNU 工具链。在仓库根目录执行：

```powershell
rustup toolchain install stable-x86_64-pc-windows-gnu
$compiler = rustup which --toolchain stable-x86_64-pc-windows-gnu rustc
pwsh -File native/build.ps1 -Rustc $compiler
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe test_smoke.py
.\start.cmd
```

Rust 构建脚本也会运行数值单元测试。生成便携发布包：

```powershell
.\.venv\Scripts\python.exe -m pip install "PyInstaller==6.22.3"
pwsh -File build_portable.ps1 -Python .\.venv\Scripts\python.exe -OutputRoot .\release
```
