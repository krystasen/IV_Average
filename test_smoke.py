"""Run with a built native backend. Generates its own 80,000-point test sweep."""
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np
from nptdms import ChannelObject, TdmsWriter
from average_core import run_batch, distributions
from peak_core import fit_joint, DEFAULT

with TemporaryDirectory() as temp:
    folder = Path(temp)
    path = folder / "sample.tdms"
    bias = np.r_[np.linspace(-.2, .2, 40001), np.linspace(.2, -.2, 40001)[1:-1]]
    with TdmsWriter(path) as writer:
        writer.write_segment([ChannelObject("Sweep", "Bias", bias),
                              ChannelObject("Sweep", "Current", 2*bias + .01)])
    batch = run_batch(folder)
    assert batch.count == 1 and not batch.errors
    np.testing.assert_allclose(np.asarray(batch.rows[0]["fits"])[:, 0], [2, 2])
    hist = distributions(batch, -2, 2, .05, 0)
    assert [h["counts"].sum() for h in hist] == [1, 1]
    centers = hist[0]["centers"]
    counts = 3 + 30*np.exp(-.5*((centers-.3)/.15)**2)
    pair = [dict(centers=centers, counts=factor*counts) for factor in (.8, 1.2)]
    result = fit_joint(pair, DEFAULT, 0)
    assert result["converged"] and len(result["counts"]) == 160
    np.testing.assert_allclose(result["peaks"][0]["center"], .3, atol=1e-6)
print("OK")
