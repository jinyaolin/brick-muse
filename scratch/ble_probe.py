"""From the Mac: find the Brick's Muse setup service over BLE, connect, and ask
for its device info. Checks our GATT server end to end without the phone.
Run from a real terminal (macOS blocks Bluetooth for the Claude app's own processes):
    uv run --with bleak python scratch/ble_probe.py
"""
import asyncio, json, sys
from bleak import BleakClient, BleakScanner

SERVICE = "7fdd3d1c-38ea-46cf-8b46-314ecf5f240c"
RX = "4d593029-28a2-4a6e-a1f0-3c2d5e8f9b01"
TX = "d75dc4ca-7b2b-4e9c-8f0a-1d2e3f4a5b6c"

async def main():
    print("scanning 15 s for the Muse setup service ...")
    dev = await BleakScanner.find_device_by_filter(
        lambda d, ad: SERVICE in [u.lower() for u in ad.service_uuids], timeout=15)
    if not dev:
        print("RESULT: not found"); return 1
    print("found:", dev.name, dev.address)
    chunks, done = [], asyncio.Event()
    def on_notify(_, data):
        data = bytes(data)
        if data[:1] == b"\xfe":
            chunks.append(data[3:])
            if data[1] + 1 == data[2]: done.set()
        else:
            chunks.append(data); done.set()
    async with BleakClient(dev) as c:
        for s in c.services:
            print("service", s.uuid, [(ch.uuid[:8], ch.properties) for ch in s.characteristics])
        print("mtu", c.mtu_size)
        await c.start_notify(TX, on_notify)
        await c.write_gatt_char(RX, json.dumps({"action": "get_device_info"}).encode(), response=True)
        await asyncio.wait_for(done.wait(), 10)
        print("RESULT:", b"".join(chunks).decode())
    return 0

sys.exit(asyncio.run(main()))
