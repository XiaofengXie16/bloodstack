"""Check that a running engine keeps its network address, which macOS gives for only one hour.

Usage: python3 runtime/engine/test_address.py. Takes about two minutes. It sets the VM's clock back, as if the Mac
had slept, and stops the DHCP client. The engine corrects both. Creates and removes only bs-address-*.
"""
import os
from pathlib import Path
import re
import subprocess
import sys
import time

home = Path(os.getenv("BS_HOME", Path.home() / ".bloodstack"))
image = os.getenv("TEST_IMAGE", "alpine:3.22")
failed = []


def docker(*command, ok=True):
    result = subprocess.run(["docker", "--host", f"unix://{home}/docker.sock", *command], text=True, capture_output=True)
    if ok and result.returncode:
        raise SystemExit(f"FAIL docker {command[0]}: {result.stderr[-500:]}")
    return result.stdout.strip()


def guest(command):
    return docker("exec", "bs-address-guest", "nsenter", "-t", "1", "-m", "-n", "--", "sh", "-c", command, ok=False)


def check(name, good, detail=""):
    print("PASS" if good else "FAIL", name, detail, flush=True)
    if not good:
        failed.append(name)


def address():
    found = re.search(r"inet ([\d.]+)/", guest("ip -4 addr show eth0"))
    return found and found[1]


def lease():
    """When macOS may give the address to another VM, as a Unix time."""
    for entry in Path("/var/db/dhcpd_leases").read_text().split("}"):
        if f"ip_address={address()}\n" in entry:
            return int(re.search(r"lease=0x(\w+)", entry)[1], 16)
    return 0


def client():
    return guest("pidof udhcpc")


def within(seconds, good):
    start = time.monotonic()
    while time.monotonic() - start < seconds:
        if good():
            return True
        time.sleep(1)
    return False


def online():
    return bool(docker("exec", "bs-address-container", "nslookup", "example.com", ok=False)) and \
        docker("exec", "bs-address-container", "sh", "-c", "nc -z -w 3 1.1.1.1 443 && echo yes", ok=False) == "yes"


def sleep(seconds):
    guest(f"date -s @$(($(date +%s) - {seconds}))")


try:
    docker("rm", "-f", "bs-address-guest", "bs-address-container", ok=False)
    docker("run", "-d", "--name", "bs-address-guest", "--privileged", "--network", "host", "--pid", "host", image, "sleep", "1000")
    docker("run", "-d", "--name", "bs-address-container", image, "sleep", "1000")
    first, end, process, resolver = address(), lease(), client(), guest("cat /etc/resolv.conf")
    check("containers are online", online())

    # The Mac sends the time every 30 seconds.
    sleep(600)
    check("a short sleep renews the lease", within(45, lambda: lease() > end), f"{lease() - end} s later")
    check("and keeps the address and the client", address() == first and client() == process, first)

    # macOS does not answer a renewal if another VM has the address, so only a new request helps.
    sleep(7200)
    check("a long sleep asks for an address again", within(45, lambda: client() not in ("", process) and address()), address())
    check("containers are online after it", within(10, online))

    guest("kill -9 $(pidof udhcpc)")
    check("a client that died is started again", within(45, lambda: client() and address()))
    check("containers are online with it", within(10, online))
    check("the VM still asks the agent for names", guest("cat /etc/resolv.conf") == resolver)
finally:
    docker("rm", "-f", "bs-address-guest", "bs-address-container", ok=False)
print("FAILED: " + ", ".join(failed) if failed else "PASS all address checks")
sys.exit(bool(failed))
