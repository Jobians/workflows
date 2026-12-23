#!/data/data/com.termux/files/usr/bin/python
import ctypes as C, os, pty, queue, select, socket, sys, termios, threading, tty

usb = C.CDLL("libusb-1.0.so")
P, I, U = C.c_void_p, C.c_int, C.c_uint

class Transfer(C.Structure):
    pass

CB = C.CFUNCTYPE(None, C.POINTER(Transfer))
Transfer._fields_ = [
    ("dev", P), ("flags", C.c_uint8),
    ("endpoint", C.c_ubyte), ("type", C.c_ubyte),
    ("timeout", U), ("status", I),
    ("length", I), ("actual", I),
    ("callback", CB), ("user_data", P),
    ("buffer", P), ("num_iso", I)]

usb.libusb_wrap_sys_device.argtypes = [P, C.c_ssize_t, C.POINTER(P)]
usb.libusb_claim_interface.argtypes = [P, I]
usb.libusb_control_transfer.argtypes = [P, C.c_uint8, C.c_uint8,
    C.c_uint16, C.c_uint16, P, C.c_uint16, U]
usb.libusb_bulk_transfer.argtypes = [P, C.c_ubyte, P, I, C.POINTER(I), U]
usb.libusb_alloc_transfer.argtypes = [I]
usb.libusb_alloc_transfer.restype = C.POINTER(Transfer)
usb.libusb_submit_transfer.argtypes = [C.POINTER(Transfer)]
usb.libusb_handle_events.argtypes = [P]

usb.libusb_set_option(None, 2)
ctx, dev = P(), P()
usb.libusb_init(C.byref(ctx))
if usb.libusb_wrap_sys_device(ctx, int(sys.argv[1]), C.byref(dev)):
    sys.exit("cannot open USB device")
usb.libusb_set_auto_detach_kernel_driver(dev, 1)
if usb.libusb_claim_interface(dev, 0):
    sys.exit("cannot claim interface")

def ctrl(req, value, index=0):
    r = usb.libusb_control_transfer(dev, 0x40, req, value, index,
                                    None, 0, 1000)
    if r < 0:
        print("USB control error", r, flush=True)

def set_baud(baud):
    div_of = lambda ps, fact: 1 << (12 - 3 * ps - fact)
    ps = next((p for p in (3, 2, 1, 0)
               if baud > 48000000 // (div_of(p, 1) * 512)), 0)
    fact, clk = 1, div_of(ps, 1)
    div = 48000000 // (clk * baud)
    if div < 9 or div > 255:
        div, clk, fact = div // 2, clk * 2, 0
    if (16 * 48000000 // (clk * div) - 16 * baud
            >= 16 * baud - 16 * 48000000 // (clk * (div + 1))):
        div += 1
    if fact == 1 and div % 2 == 0:
        div, fact = div // 2, 0
    ctrl(0x9A, 0x1312, (0x100 - div) << 8 | fact << 2 | ps | 0x80)
    ctrl(0x9A, 0x2518, 0x00C3)          # 8N1
    print("baud", baud, flush=True)

def set_lines(dtr, rts):
    ctrl(0xA4, ~(dtr * 0x20 | rts * 0x40) & 0xFFFF)

master, slave = pty.openpty()
tty.setraw(slave)
attr = termios.tcgetattr(slave)
attr[4] = attr[5] = termios.B115200
termios.tcsetattr(slave, termios.TCSANOW, attr)

ctrl(0xA1, 0)                           # init CH340
set_baud(115200)
set_lines(0, 0)

SPEEDS = {getattr(termios, f"B{b}"): b for b in
          (1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200,
           230400, 460800, 921600, 1500000, 2000000)
          if hasattr(termios, f"B{b}")}
current = 115200

def check_baud():
    global current
    b = SPEEDS.get(termios.tcgetattr(slave)[5])
    if b and b != current:
        current = b
        set_baud(b)

received = queue.SimpleQueue()

def read_done(p):
    t = p.contents
    if t.status == 0:
        received.put(C.string_at(t.buffer, t.actual))
        if usb.libusb_submit_transfer(p) == 0:
            return
    print("USB read error", t.status, flush=True)
    os._exit(1)

read_cb = CB(read_done)
buffers = []

for _ in range(64):                     # keep 64 reads queued
    p = usb.libusb_alloc_transfer(0)
    buf = C.create_string_buffer(32)
    buffers.append(buf)
    t = p.contents
    t.dev, t.endpoint, t.type = dev.value, 0x82, 2
    t.length, t.callback = 32, read_cb
    t.buffer = C.addressof(buf)
    if usb.libusb_submit_transfer(p):
        sys.exit("cannot queue USB read")

def usb_events():
    while True:
        usb.libusb_handle_events(ctx)

def pty_writer():
    while True:
        data = received.get()
        while data:
            data = data[os.write(master, data):]

def lines(srv):
    while True:
        c, _ = srv.accept()
        with c:
            set_lines(*map(int, c.recv(16).split()))
            c.sendall(b"k")

srv = socket.create_server(("127.0.0.1", 2218))
threading.Thread(target=usb_events, daemon=True).start()
threading.Thread(target=pty_writer, daemon=True).start()
threading.Thread(target=lines, args=(srv,), daemon=True).start()

here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "port"), "w") as f:
    f.write(os.ttyname(slave))
print("ready on", os.ttyname(slave), flush=True)

while True:
    ready = select.select([master], [], [], 0.01)[0]
    check_baud()
    if ready:
        data = os.read(master, 4096)
        n = I()
        while data:
            r = usb.libusb_bulk_transfer(dev, 0x02, data, len(data),
                                         C.byref(n), 1000)
            data = data[n.value:]
            if r:
                print("USB write error", r, flush=True)
                break