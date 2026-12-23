# CPU ML experiment image

Separate optional profile for CPython 3.12, Linux amd64. This is not the default
stdlib worker. All ten wheels (including runtime dependencies) are pinned by
version and SHA256 to official PyPI release metadata. These are deliberately
frozen compatible versions, not a claim to the latest release or a security audit.

NumPy 2.2.6; SciPy 1.15.3; scikit-learn 1.6.1; pandas 2.2.3.
No CUDA, PyTorch, TensorFlow, notebook server, compiler, or matplotlib is included.
The worker keeps one BLAS/OpenMP thread; per-job resource bounds are unchanged.

## Prepare, then build offline

From the repository root in PowerShell (only the first command needs internet):

```powershell
python python-app\tools\experiment_worker\ml_cpu\prepare.py --download --output output\ml-cpu-build-20261220
wsl -d Ubuntu -u root -- /usr/bin/env -i PATH=/usr/bin:/bin HOME=/nonexistent /usr/bin/docker --config=/nonexistent --host=unix:///var/run/docker.sock build --pull=false --network=none --tag ailabs/experiment-ml-cpu:20261220 /mnt/d/Projects/AI_labs/output/ml-cpu-build-20261220
```

Preparation sends only public package URL requests, never project files, credentials
or datasets. It downloads at most 100 MiB, checks exact sizes/hashes, refuses
redirects and existing mismatching wheels. It never runs pip on the host.
Rerun without `--download` to recheck the prepared wheelhouse. An incomplete
or mismatching directory is rejected, not silently overwritten.

The multi-stage build installs only binary wheels with `--no-index`,
`--require-hashes` and `--only-binary=:all:`. Wheels stay out of the final image.
No source builds, global packages, Docker settings, socket mounts, network-enabled
experiment mode, or host fallback are added. Fetch/build is a trusted maintenance
step, separate from model-authored code and explicit per-job approval.

After verifying the image, use its immutable `sha256:...` image ID in the review
UI/CLI, never the mutable tag. Do not claim installation from this recipe alone.
A fixed synthetic fit checks basic plumbing, not general ML correctness or quality.
Keep `output/` wheel caches and evidence out of public source commits.

Rebuilding reproduces the pinned dependency set, not necessarily the same image
ID on a different daemon. Inspect and test the resulting immutable ID before
adding it to the trusted catalogue; never replace a fixed digest with a tag.
