"""Download the Realtek dongle firmware into vendor/rtk_firmware, checking each file.

From the official linux-firmware collection; redistributable, see the licence file.
Only files that Bumble can load: for other chips the app says "not supported".
"""
import hashlib
import sys
import urllib.request
from pathlib import Path

BASE = "https://gitlab.com/kernel-firmware/linux-firmware/-/raw/20261124"
FILES = {
    "rtl8723b_fw.bin":
        "c9c8a9f6ebd90b7449a7e4d38ee39952dc7cc47d6c1d054e42cfbb5e4d818853",
    "rtl8761a_fw.bin":
        "581e5e81f5b51a29f475f8a276be95ad3210b3e3065987541c508e7f7a83a462",
    "rtl8761bu_config.bin":
        "6c28a3f07c6a30ed208c4b64862a23f02b7d93543ea980edd24df16bab45095f",
    "rtl8761bu_fw.bin":
        "1d7a9597349ad89344fa16c1913d3e39e9a12e966e417ca16871bc79bbe59edb",
    "rtl8761cu_config.bin":
        "3142c2732470e4edcdb68edf58cc505b581e38d56b3ec09c64eddcb1d5099507",
    "rtl8761cu_fw.bin":
        "525bfa5ab9a3ed74b788f9ac494467c522a436c1bc5290ebcb05c7f920533c09",
    "rtl8821a_fw.bin":
        "3ed5077f8f02ff2b06be257691dc72061efac976cd2dc174057833624c820b9d",
    "rtl8821c_config.bin":
        "292717b0610ce920f66b734c299d349ea59a4c4400044078d8fc65625f17e382",
    "rtl8821c_fw.bin":
        "dfe7ef772d078ec09490c02190a32fcd40b3eaf3b040049d8930eb80e6d5743c",
    "rtl8822b_config.bin":
        "ea082136d5285655372e3805cd50d961bd7d42085c6fc1058a115a7e844df9c1",
    "rtl8822b_fw.bin":
        "eecef2c3b2ff03c3a41292a93a25eca6f4ec38eb4a7491a3651b530be89a04fc",
    "rtl8852cu_fw.bin":
        "9b8b27741a914c1cecc1ab9837194236890522101a57ba1898eb55f8d538dae0",
}


def main() -> int:
    out = Path(__file__).resolve().parent.parent / "vendor" / "rtk_firmware"
    out.mkdir(parents=True, exist_ok=True)
    for name, sha in FILES.items():
        path = out / name
        if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == sha:
            continue
        data = urllib.request.urlopen(f"{BASE}/rtl_bt/{name}", timeout=60).read()
        if hashlib.sha256(data).hexdigest() != sha:
            print(f"Checksum mismatch: {name}")
            return 1
        path.write_bytes(data)
    licence = "LICENCE.rtlwifi_firmware.txt"
    (out / licence).write_bytes(
        urllib.request.urlopen(f"{BASE}/LICENSES/{licence}", timeout=60).read())
    print(f"{len(FILES)} firmware files ready in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
