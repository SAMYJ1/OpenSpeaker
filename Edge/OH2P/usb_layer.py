"""Exact offline transformation for a single reviewed OH2P 1.62.2 USB script.
No storage, boot-slot, privilege, ADB or command-channel controls.
"""

import hashlib

SCRIPT = "bin/setusbconfig"
HELPER = "opt/openspeaker/bin/usb-boot"
ORIGINAL = "0cc0ec678ba19fde8391aa5e99047d5ac7877ce7b0cc9470360d93951fb5ae23"
SERVICE = "6369b8ce8a704242aa7914d9d14856a7846cad4e01ebae705d2191d9cf636e6c"
BEFORE = b"""        osb_added=0
        if [ -f /opt/openspeaker/trial/permit.json ] && [ -x /opt/openspeaker/bin/usb-boot ]; then
            if /opt/openspeaker/bin/usb-boot --prepare </dev/null >/dev/null 2>&1; then
                osb_added=1
            fi
        fi
"""
RETRY = b"""        osb_status=$?
        if [ "$osb_status" -ne 0 ] && [ "$osb_added" = 1 ] &&
                /opt/openspeaker/bin/usb-boot --rollback </dev/null >/dev/null 2>&1; then
"""
AFTER = b"""        fi
        unset osb_added osb_status
"""
NOTICE = b"""    if [ -x /opt/openspeaker/bin/usb-boot ]; then
        /opt/openspeaker/bin/usb-boot --service </dev/null >/dev/null 2>&1 || :
    fi
"""


def guarded_bind(stock_block):
    # The retry is permitted only after a failed original controller bind
    # and a verified removal of our own optional, still-unbound function.
    return BEFORE + stock_block + RETRY + stock_block + AFTER


def usb_script(data):
    if hashlib.sha256(data).hexdigest() != ORIGINAL:
        raise ValueError("Unrecognized USB startup script")
    lines = data.splitlines(keepends=True)
    if lines[152].strip() != b"boot_uac2(){" or lines[159].strip() != b"sleep 1":
        raise ValueError("USB boot entry not identified")
    block = b"".join(lines[160:165])
    if block.count(b"/UDC") != 2 or not block.strip().endswith(b"fi"):
        raise ValueError("Unexpected controller selection")
    return b"".join(lines[:160]) + guarded_bind(block) + b"".join(lines[165:])


def service_script(data):
    point = b"    procd_open_instance\n"
    if hashlib.sha256(data).hexdigest() != SERVICE or data.count(point) != 1:
        raise ValueError("Unrecognized status service")
    return data.replace(point, NOTICE + point)


# Pin both length and content, including all original instructions.
GUARDED_USB = (6235, "346a1608d7c1b47f1a49dfc46e2a8ab219e05dc5e42eeaa640bcaf25ddd571ae")


def checked_layout(stock, master, stamp, original_service, helper_sha):
    from Edge.Compact.check_lab import compare
    from Edge.Compact.measure import require

    # A pinned hash from the independent release manifest is mandatory.
    require(helper_sha and len(helper_sha) == 64)
    require(stock[SCRIPT][6] == ORIGINAL and master[SCRIPT][5:7] == GUARDED_USB)
    require(master[SCRIPT][:5] == stock[SCRIPT][:5] and master[SCRIPT][7:] == stock[SCRIPT][7:])
    require(master[HELPER][:5] == ("R", stamp, "755", 0, 0) and master[HELPER][6] == helper_sha)
    require(0 < master[HELPER][5] <= 128 * 1024 and master[HELPER][7:] == (0,))
    require(HELPER not in stock)
    expected = dict(stock)
    expected[SCRIPT] = master[SCRIPT]
    rest = dict(master)
    del rest[HELPER]
    status = compare(expected, rest, stamp, service_script(original_service))
    require(status["type"] == "status")
    return {**status, "changed": 1, "changed_paths": [SCRIPT], "added": status["added"] + 1}
