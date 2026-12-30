# DeDobi Laundry Scraper

Automated data collection for **De Dobi** laundry machine availability via Android UI automation. Polls the De Dobi app at regular intervals and logs washer/dryer status to CSV.

## Output Format

The scraper writes to `laundry_data_week.csv` with the following schema:

| Column        | Type     | Description                          |
|---------------|----------|--------------------------------------|
| `timestamp`   | datetime | Capture time (`YYYY-MM-DD HH:MM:SS`)|
| `machine_type`| string   | e.g. `Washer 14 Kg`, `Dryer 21 Kg`  |
| `available`   | int      | Number of available machines         |
| `in_use`      | int      | Number of machines currently in use  |

A separate `scraper.log` file is written alongside the script for progress tracking.

## Prerequisites

- **Android Studio** with a running emulator (tested with Google Pixel 9)
- **De Dobi** app installed on the emulator
- **ADB** accessible on `PATH`

## Environment Setup

Use a shell with [Mamba](https://mamba.readthedocs.io/) or [Micromamba](https://mamba.readthedocs.io/en/latest/user_guide/micromamba.html) available. If you installed only Micromamba, replace `mamba` with `micromamba` in every command. Install [uiautomator2](https://pypi.org/project/uiautomator2/) with pip inside the environment.

```bash
mamba create -n android -c conda-forge python=3.12 pandas tqdm pip
mamba activate android
python -m pip install uiautomator2
```

### Platform Notes

#### Arch Linux

```bash
sudo pacman -S android-tools   # provides adb
```

#### Windows 11

1. Install [Android Studio](https://developer.android.com/studio) and set up a Pixel 9 emulator.
2. Install [Miniforge](https://github.com/conda-forge/miniforge) (provides `mamba`).
3. Ensure `adb` is on your PATH (comes with Android Studio SDK Platform-Tools).
4. Run the environment setup commands above in a Miniforge prompt.

#### macOS

```bash
brew install --cask android-platform-tools   # provides adb
```

## Usage

1. Start the Android emulator and open the **De Dobi** app. If `adb devices` lists multiple devices, set `ANDROID_SERIAL` to the emulator's serial in this terminal. Leave De Dobi in front. The scraper selects the first branch using an unlabelled control on the right, so check the selected shop after startup.
2. Run the scraper:

```bash
mamba activate android
python DeDobi.py
```

Each successful capture appends rows to `laundry_data_week.csv` in the working directory. A progress bar is shown in the terminal. An interrupted write can leave an incomplete last row. The scraper stops if an existing file has an unexpected header or lacks a final newline. Check the file before resuming.

The scraper retries navigation before the next sample if it could not enter the shop or found no usable rows. Exit status 0 means every sample saved at least one row. Missed samples give status 1 and a count in `scraper.log`. Ctrl+C gives status 130.

### Configuration

Edit the top of `DeDobi.py` to adjust:

| Variable              | Default | Description                              |
|-----------------------|---------|------------------------------------------|
| `INTERVAL_SECONDS`    | 60      | Seconds between captures                 |
| `REFRESH_INTERVAL_MINS`| 10     | Minutes between page refreshes           |
| `TOTAL_STEPS`         | 500     | Total capture steps (~8.3 hrs at 60s)    |

For a full 24-hour run, set `TOTAL_STEPS = 1440`.

## Offline tests

Run `python -m unittest -v` from the repository with Python 3.12, pandas and tqdm. The tests use synthetic accessibility responses, a fake clock and temporary CSV files. They do not require an Android device or uiautomator2.
