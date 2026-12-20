"""Writes a capture file of made-up drones sending Remote ID in Wi-Fi beacons, to test Kismet's decoder without a drone or a transmitter.
usage: make_rid_pcap.py out.pcap start_epoch"""
import math, struct, sys
def head(t): return bytes([t << 4 | 2])
def basic(serial, kind=2): return head(0) + bytes([1 << 4 | kind]) + serial.encode().ljust(20, b"\0") + bytes(3)
def location(lat, lon, heading, speed, height, status=2):
    east, h = heading >= 180, int(heading) % 180
    return (head(1) + bytes([status << 4 | (2 if east else 0), h, int(speed / .25), 0]) + struct.pack("<ii", round(lat * 1e7), round(lon * 1e7))
            + struct.pack("<HHH", *(int((a + 1000) * 2) for a in (height + 50, height + 55, height))) + bytes([0x44, 0x33]) + struct.pack("<H", 100) + bytes(2))
def system(lat, lon, live=1): return head(4) + bytes([live]) + struct.pack("<ii", round(lat * 1e7), round(lon * 1e7)) + struct.pack("<HBHH", 1, 0, 0, 0) + b"\0" + struct.pack("<H", 2100) + struct.pack("<I", 1000) + b"\0"
def operator(i): return head(5) + b"\0" + i.encode().ljust(20, b"\0") + bytes(3)
def beacon(mac, msgs, n, channel=6):
    assert all(len(m) == 25 for m in msgs)
    pack = bytes([0xF2, 25, len(msgs)]) + b"".join(msgs)
    ie = b"\xfa\x0b\xbc\x0d" + bytes([n & 255]) + pack
    m = bytes.fromhex(mac.replace(":", ""))
    return (b"\x80\0\0\0" + b"\xff" * 6 + m + m + struct.pack("<H", (n & 4095) << 4) + struct.pack("<QHH", n * 100000, 100, 0x0421)
            + b"\0\x08RID-TEST" + b"\x01\x04\x82\x84\x8b\x96" + bytes([3, 1, channel]) + bytes([0xDD, len(ie)]) + ie)
DRONES = [("60:60:1F:AA:00:01", "TESTDRONE0000001", 40.4300, -105.6100, 40.4280, -105.6130, 1), ("90:3A:E6:BB:00:02", "TESTDRONE0000002", 40.4400, -105.6250, 40.4385, -105.6210, 0)]
def frames(start, steps=30):
    for i in range(steps):
        for k, (mac, serial, lat, lon, olat, olon, live) in enumerate(DRONES):
            a = i * 12 + k * 90
            msgs = [location(lat + .002 * math.sin(math.radians(a)), lon + .002 * math.cos(math.radians(a)), (360 - a) % 360, 8 + k, 40 + i), system(olat, olon, live), operator(f"OP-TEST-{k+1}")]
            if i >= 2: msgs.insert(0, basic(serial))  # the ID arrives after the first positions
            yield start + i + k * .1, beacon(mac, msgs, i)
if __name__ == "__main__":
    with open(sys.argv[1], "wb") as f:
        f.write(struct.pack("<IHHiIII", 0xa1b2c3d4, 2, 4, 0, 0, 65535, 105))
        for t, b in frames(float(sys.argv[2])):
            f.write(struct.pack("<IIII", int(t), int(t % 1 * 1e6), len(b), len(b)) + b)
