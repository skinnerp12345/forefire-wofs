# 1. Installing ForeFire on macOS

ForeFire is a C++ program with Python bindings (`pyforefire`). There is no
ready-made download for Macs, so you compile it from source. The kit provides
a script that does this. Expect about 15 minutes in total, most of it
waiting for downloads.

Tested on macOS 26 (Apple Silicon) with Python 3.12, using both a native
arm64 conda env and an Intel (x86_64, Rosetta) one.

## 1.1 Prerequisites (one time)

1. **Apple command-line tools** provide the C++ compiler and git:
   ```bash
   xcode-select --install      # if it says "already installed", you're fine
   ```
2. **Conda.** We recommend [Miniforge](https://github.com/conda-forge/miniforge),
   because it uses the `conda-forge` channel by default:
   ```bash
   # Apple Silicon:
   curl -LO https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-MacOSX-arm64.sh
   bash Miniforge3-MacOSX-arm64.sh       # accept the defaults, then open a NEW terminal
   ```
   If you already have Anaconda or Miniconda, that works too; the
   `environment.yml` file selects conda-forge itself.

## 1.2 Get the code

```bash
git clone --recursive https://github.com/skinnerp12345/forefire-wofs.git
cd forefire-wofs
```

`--recursive` matters. ForeFire's source lives in `external/forefire` as a
**git submodule**: a link to a specific version (commit `0c0fa26`) of the
official ForeFire repository. If you forgot `--recursive`, that folder is
empty. Fix it with:

```bash
git submodule update --init
```

## 1.3 Create the Python environment

```bash
conda env create -f environment.yml     # ~5 minutes
conda activate ffkit
```

You must run `conda activate ffkit` in **every new terminal** before using
the kit. Your prompt shows `(ffkit)` when it's active.

`environment.yml` installs:
- the tools to compile ForeFire: `cmake`, plus the NetCDF C and C++ libraries
  that ForeFire uses to read `data.nc`;
- the Python packages the kit uses.

All of them come from conda-forge, so every library is built for the same CPU
architecture.

## 1.4 Compile ForeFire

```bash
bash tools/build_forefire_macos.sh      # ~3 minutes
```

The script runs these steps (each is commented in the script):

1. **Sanity checks.** It confirms you're on macOS, that a conda env other
   than `base` is active, that the submodule is present, that a C++
   compiler exists, and that NetCDF-C++ is installed.
2. **Build.** It runs `pip install external/forefire` with
   `NETCDF_HOME=$CONDA_PREFIX`. This makes ForeFire's CMake build use the
   env's NetCDF libraries, and it installs the `pyforefire` package plus a
   `forefire` command-line program into the env.
3. **rpath fix.** The build doesn't record where the NetCDF libraries live.
   Without the fix, `import pyforefire` fails with
   `Library not loaded: @rpath/libnetcdf...`. The script runs
   `install_name_tool -add_rpath $CONDA_PREFIX/lib` on both binaries, then
   re-signs them (`codesign`), because macOS refuses to load a binary whose
   signature no longer matches.
4. **Import test.** It ends by printing `pyforefire OK: ...`.

## 1.5 Install the kit and check it

```bash
pip install -e .        # installs the ffkit-* commands ("-e" = edits to ffkit/ take effect immediately)
ffkit-check
```

`ffkit-check` builds a 3 × 3 km synthetic grass field and blows an 8 m/s
**west** wind across it for 20 minutes. It passes only if the fire's centre
moved **east**:

```
ok   pyforefire imports
ok   ForeFire ran 20 simulated minutes (status CLEAN)
     perimeter centroid moved dx=+354 m (east), dy=-14 m (north)
ok   fire spread downwind (east) with a west wind

ALL CHECKS PASSED -- ForeFire is installed and working.
```

`pytest` runs the full test suite. Expect 32 tests passing.

## 1.6 Things NOT to do

- **Don't use Homebrew's `netcdf`/`netcdf-cxx`** (ForeFire's own
  `install-forefire-osx.sh` does). Homebrew's libraries can mix badly with
  conda's: an Intel conda env plus arm64 Homebrew libraries fails to link,
  and two copies of NetCDF/HDF5 can conflict at run time. Everything should
  come from conda-forge.
- **Don't set `DYLD_LIBRARY_PATH`** (for example in `~/.zshrc`) to "fix"
  library errors. It makes every program search conda's libraries first and
  breaks `rasterio`'s bundled GDAL (we saw a `libiconv` symbol error). The
  rpath fix above is the targeted solution.
- **Don't run the build from the `base` env.** The script refuses to.

## 1.7 Troubleshooting

| symptom | cause | fix |
|---|---|---|
| `external/forefire is empty` | cloned without `--recursive` | `git submodule update --init` |
| `no conda env active` / you're in `base` | forgot to activate | `conda activate ffkit` |
| `no C++ compiler` | Xcode command-line tools missing | `xcode-select --install` |
| `NetCDF not found (NETCDF_CXX_INCLUDE_DIR is missing)` during build | `netcdf-cxx4` not in the env | `conda env update -f environment.yml`, then re-run the build |
| `ImportError: ... Library not loaded: @rpath/libnetcdf...` | rpath step skipped or failed | re-run `bash tools/build_forefire_macos.sh` |
| `Killed: 9` when importing pyforefire | binary modified but not re-signed | `codesign --force --sign - $CONDA_PREFIX/lib/python3.12/site-packages/pyforefire/*.so` |
| `ffkit-check: command not found` | kit not installed, or wrong env | `conda activate ffkit && pip install -e .` |
| `ffkit-check` says the fire did not move downwind | wind isn't reaching the model | do not edit `worker.py`'s wind lines; see [issue 1](06_known_issues.md#issue-1-the-wind-trigger-command-does-nothing) |
| a warning `numpy.ndarray size changed` | harmless; a binary-compatibility notice from numpy | ignore |

## 1.8 Updating later

```bash
cd forefire-wofs
git pull
git submodule update            # only matters if the pinned ForeFire version changed
bash tools/build_forefire_macos.sh   # only needed if external/forefire changed
```
