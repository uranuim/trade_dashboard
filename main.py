import subprocess
import json
import time
import sys
import os
import signal
import logging

log_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "main_log.log")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(log_file, encoding="utf-8"),
        logging.StreamHandler()
    ]
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

with open(os.path.join(BASE_DIR, "slaves_config.json"), "r") as f:
    slave_accounts = json.load(f)

# start master
logging.info("🚀 Starting master.py ...")
master_proc = subprocess.Popen([sys.executable, os.path.join(BASE_DIR, "master.py")])

# start slaves
slave_procs = []
for slave in slave_accounts:
    logging.info("🚀 Starting slave %s ...", slave['account'])
    proc = subprocess.Popen([sys.executable, os.path.join(BASE_DIR, "slave.py"), json.dumps(slave)])
    slave_procs.append((slave, proc))
    time.sleep(0.5)

logging.info("✅ All processes started. Press CTRL+C to stop.")

try:
    while True:
        time.sleep(1)
        for slave, proc in list(slave_procs):
            ret = proc.poll()
            if ret is not None:
                logging.warning("⚠️ Slave %s exited with code %s. Restarting...", slave['account'], ret)
                newp = subprocess.Popen([sys.executable, os.path.join(BASE_DIR, "slave.py"), json.dumps(slave)])
                slave_procs = [(s, p) if s["account"] != slave["account"] else (s, newp) for (s, p) in slave_procs]
except KeyboardInterrupt:
    logging.info("🛑 Stopping all processes...")
    try:
        master_proc.terminate()
        for _, p in slave_procs:
            p.terminate()
    except Exception:
        pass
    logging.info("✅ All stopped.")
