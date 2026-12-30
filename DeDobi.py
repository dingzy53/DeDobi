import uiautomator2 as u2
import time
import math
import pandas as pd
from datetime import datetime
import re
import os
import stat
import sys
import logging
from tqdm import tqdm

# ==========================================
# Logging Configuration
# ==========================================
LOG_FILENAME = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scraper.log")
logger = logging.getLogger(__name__)

def output_opener(path, flags):
    """Append only to regular files with a single name, including on platforms without O_NOFOLLOW."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        pass
    else:
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
            raise OSError(f"Refusing linked or special output file: {path}")
    fd = os.open(path, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0), 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
            raise OSError(f"Refusing linked or special output file: {path}")
        return fd
    except BaseException:
        os.close(fd)
        raise

# ==========================================
# Core Configuration Parameters
# ==========================================
APP_PACKAGE = "com.amosys.dedobi"
CSV_FILENAME = "laundry_data_week.csv"

INTERVAL_SECONDS = 60          # Capture interval in seconds
REFRESH_INTERVAL_MINS = 10     # Refresh the shop page every 10 minutes

# ==========================================
# Testing vs Production Switch
# ==========================================
# For a 10-minute test, change TOTAL_STEPS to 10
# For a full 24-hour run, keep TOTAL_STEPS at 1440 (24 hours * 60 minutes)
TOTAL_STEPS = 500             

def init_device():
    """Initialize and connect to the Android device/emulator."""
    try:
        print("Initializing connection to the emulator...")
        d = u2.connect()
        model = getattr(d, 'device_info', {}).get('model') or d.info.get('productName', 'Unknown')
        print(f"✅ Successfully connected to device: {model}")
        return d
    except Exception as e:
        print(f"❌ Connection failed. Ensure the emulator is running or check 'adb devices'. Error: {e}")
        sys.exit(1)

def in_foreground(d):
    return (d.app_current() or {}).get('package') == APP_PACKAGE

def ensure_app_foreground(d):
    """Ensure the target App is running in the foreground and wake up the screen."""
    if not d.info.get('screenOn'):
        d.screen_on()
        
    if not in_foreground(d):
        tqdm.write(f"⚠️ App is not in the foreground. Relaunching {APP_PACKAGE}...")
        d.app_start(APP_PACKAGE)
        time.sleep(5) # Give the App ample time to load
        return in_foreground(d)
    return True

def refresh_and_enter_shop(d):
    """Navigate back to the list page and dynamically find/click the first branch's arrow icon, then scroll."""
    tqdm.write("🔄 Refreshing the shop page to prevent stale data...")
    
    # 1. Go back only from the machine page. A fresh launch can already be on the list.
    if not ensure_app_foreground(d):
        return False
    if d(packageName=APP_PACKAGE, descriptionContains="Kg").exists:
        if not in_foreground(d):
            return False
        d.press("back")
        time.sleep(3)
    if not in_foreground(d):
        return False
        
    # 2. Dynamically look for the first right-pointing arrow
    tqdm.write("📡 Locking onto the target branch arrow...")
    target_clicked = False
    width = d.info.get('displayWidth') or d.window_size()[0]
    
    # Iterate through all clickable View elements on the screen
    for elem in d(packageName=APP_PACKAGE, clickable=True, className="android.view.View"):
        info = elem.info
        # The arrow ends in the rightmost sixth of the display (900 px on a 1080 px screen).
        if not info.get('text') and not info.get('contentDescription'):
            bounds = info.get('visibleBounds') or info.get('bounds') or {}
            if width * 5 / 6 < bounds.get('right', 0) <= width:
                if not in_foreground(d):
                    return False
                tqdm.write("🎯 Successfully locked onto the first branch arrow. Executing click!")
                elem.click()
                target_clicked = True
                break # Exit loop immediately after clicking the first valid arrow
                
    if target_clicked:
        time.sleep(4)  # Wait for the new page to load
        
        # 3. Swipe to reveal lazily loaded elements (Scroll down half screen)
        tqdm.write("📜 Scrolling down to ensure all machines are visible...")
        # d.swipe(start_x, start_y, end_x, end_y)
        # Coordinates are relative (0.0 to 1.0). 
        # Swipe from bottom-middle (0.7) to top-middle (0.3) to scroll the page down.
        if not in_foreground(d):
            return False
        d.swipe(0.5, 0.7, 0.5, 0.3)
        time.sleep(2)  # Wait for the swipe animation to settle
        
        return True
    else:
        tqdm.write("⚠️ Failed to find the arrow via underlying properties. Restarting App...")
        d.app_start(APP_PACKAGE)
        time.sleep(5)
        return False

def parse_machine(description):
    """Read a machine name followed by two counts. Unlabelled counts use the original order."""
    if not isinstance(description, str):
        return None
    lines = [line.strip() for line in description.splitlines() if line.strip()]
    if len(lines) < 3 or 'Kg' not in lines[0]:
        return None
    # Reject formula prefixes before exporting app-provided text for spreadsheet use.
    if lines[0][0] in '=+-@＝＋－＠\ufeff':
        return None

    counts = []
    labels = []
    for line in lines[1:3]:
        numbers = re.findall(r'\d+', line)
        if len(numbers) != 1 or re.search(r'[-−.]\d', line):
            return None
        counts.append(int(numbers[0]))
        available = re.search(r'\bavailable\b', line, re.I)
        in_use = re.search(r'\bin[\s-]*use\b', line, re.I)
        if available and in_use:
            return None
        labels.append('available' if available else 'in_use' if in_use else None)

    if labels[0] and labels[0] == labels[1]:
        return None
    if labels[0] == 'in_use' or labels[1] == 'available':
        counts.reverse()
    return lines[0], counts[0], counts[1]

def capture_data(d):
    """Core data capture logic extracting Flutter Node Descriptions."""
    if not ensure_app_foreground(d):
        return 0
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    
    data_records = []
    # Find accessibility nodes containing "Kg"
    machines = d(packageName=APP_PACKAGE, descriptionContains="Kg")
    
    if not machines.exists:
        tqdm.write(f"[{timestamp}] ❌ Machine data not found. Still loading or page error...")
        return 0

    for i in range(len(machines)):
        try:
            desc_text = machines[i].info.get('contentDescription', '')
            machine = parse_machine(desc_text)
        except Exception:
            logger.warning("Machine node %d could not be read", i)
            continue
        if machine:
            name, available, in_use = machine
            data_records.append({
                "timestamp": timestamp,
                "machine_type": name,
                "available": available,
                "in_use": in_use
            })

    if data_records:
        df = pd.DataFrame(data_records)
        with open(CSV_FILENAME, 'a+b', opener=output_opener) as output:
            empty = output.tell() == 0
            if not empty:
                output.seek(0)
                header = output.readline(256).rstrip(b'\r\n').removeprefix(b'\xef\xbb\xbf')
                if header != ','.join(df.columns).encode('utf-8'):
                    raise ValueError(f"Unexpected CSV header in {CSV_FILENAME}")
                output.seek(-1, os.SEEK_END)
                if output.read(1) != b'\n':
                    raise ValueError(f"Check the unfinished last line in {CSV_FILENAME} before appending")
            df.to_csv(output, header=empty, index=False)
        return len(data_records)
        
    return 0

def sleep_until(target_timestamp):
    """Wait for a monotonic deadline, independent of the wall clock used for the CSV."""
    now = time.monotonic()
    if target_timestamp > now:
        time.sleep(target_timestamp - now)

def main():
    if not isinstance(TOTAL_STEPS, int) or TOTAL_STEPS <= 0:
        raise ValueError("TOTAL_STEPS must be a positive integer")
    if any(not math.isfinite(t) or t <= 0 for t in (INTERVAL_SECONDS, REFRESH_INTERVAL_MINS)):
        raise ValueError("Capture and refresh intervals must be positive and finite")
    print("=" * 60)
    print("🚀 De Dobi Laundry Data Collection Task Started")
    print(f"📊 Target Output: {CSV_FILENAME}")
    print(f"⏱️ Sampling Rate: Every {INTERVAL_SECONDS} seconds")
    print(f"⏳ Total Steps  : {TOTAL_STEPS} (Refresh every {REFRESH_INTERVAL_MINS} mins)")
    print("=" * 60)
    
    d = init_device()
    
    # Force launch the app to initialize
    d.app_start(APP_PACKAGE)
    time.sleep(5)
    ready = refresh_and_enter_shop(d)

    refresh_period = REFRESH_INTERVAL_MINS * 60
    last_period = 0

    # 1. Set the schedule independently of changes to the system clock.
    base_time = time.monotonic()
    missed = 0
    logger.info("Data collection loop started. Total steps: %d, interval: %ds", TOTAL_STEPS, INTERVAL_SECONDS)

    with tqdm(total=TOTAL_STEPS, desc="Scraping Data", unit="step", dynamic_ncols=True) as pbar:
        for step in range(1, TOTAL_STEPS + 1):
            
            # 2. Calculate the absolute target time for this step's capture
            elapsed = (step - 1) * INTERVAL_SECONDS
            target_capture_time = base_time + elapsed
            
            # Refresh for the first capture on or after each boundary, even for uneven intervals.
            period = elapsed // refresh_period
            
            if period > last_period or (step > 1 and not ready):
                last_period = period
                # If refresh is needed, start the refresh action 16 seconds early
                # (16 seconds covers: back(3s) + find & click + load(4s) + swipe(2s) + buffer)
                refresh_start_time = target_capture_time - 16
                sleep_until(refresh_start_time)
                ready = refresh_and_enter_shop(d)
            
            # 3. Whether or not a refresh was performed, precisely align to the target time
            sleep_until(target_capture_time)
            
            # 4. Skip a failed refresh and retry navigation before the next sample.
            records_saved = capture_data(d) if ready else 0
            ready = records_saved > 0
            
            if records_saved > 0:
                pbar.set_postfix({"Status": "OK", "Machines": records_saved})
                logger.info("Step %d/%d: captured %d records", step, TOTAL_STEPS, records_saved)
            else:
                missed += 1
                pbar.set_postfix({"Status": "Failed", "Machines": 0})
                logger.warning("Step %d/%d: no records captured", step, TOTAL_STEPS)
            
            pbar.update(1)

    print("\n" + "=" * 60)
    if missed:
        print(f"⚠️ Missed {missed} of {TOTAL_STEPS} captures. Check {LOG_FILENAME} for details.")
        logger.warning("Missed %d of %d captures", missed, TOTAL_STEPS)
    else:
        print("🎉 Data collection task successfully completed!")
    if missed < TOTAL_STEPS:
        print(f"📁 Data saved to: {os.path.abspath(CSV_FILENAME)}")
        logger.info("Output: %s", os.path.abspath(CSV_FILENAME))
    print("=" * 60)
    return 1 if missed else 0

if __name__ == "__main__":
    try:
        # Legacy Windows code pages and the POSIX C locale may lack the status icons.
        if hasattr(sys.stdout, "reconfigure") and sys.stdout.errors in ("strict", "surrogateescape"):
            sys.stdout.reconfigure(errors="replace")
        with open(LOG_FILENAME, "a", encoding="utf-8", opener=output_opener) as log:
            logging.basicConfig(
                stream=log,
                level=logging.INFO,
                format="%(asctime)s [%(levelname)s] %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
            sys.exit(main())
    except KeyboardInterrupt:
        print("\n\n🛑 Collection interrupted. Check the last CSV row before resuming.")
        sys.exit(130)
