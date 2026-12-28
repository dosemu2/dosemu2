from subprocess import DEVNULL, STDOUT, Popen, TimeoutExpired
from time import monotonic, sleep


def _config(self, fstype, testdir):
    if fstype == "MFS":
        disk = "dXXXXs/d:hdtype1"
    else:       # FAT
        disk = self.mkimage("12", cwd=testdir)
    return f"""\
$_hdimage = "dXXXXs/c:hdtype1 {disk} +1"
$_floppy_a = ""
"""


def ds3_share_retry_delay(self, fstype, operation):
    """A busy file is retried as many times as INT 21h AX=440Bh says"""
    testdir = self.mkworkdir('d')
    self.mkfile("foo.dat", "some data", dname=testdir)

    self.mkfile("testit.bat", f"""\
{self.share_command(fstype)}
d:
c:\\shretry
rem end
""", newline="\r\n")

    # The first handle blocks the operation done by the second one
    setup, busy = {
        "OPEN": ("""
    mov     ax, 3d12h           ; read/write, deny all
    mov     dx, fname
    int     21h
    jc      setupfail
""", """
    mov     ax, 3d12h
    mov     dx, fname
    int     21h
"""),
        "READ": ("call open2", """
    mov     ah, 3fh
    mov     bx, [handle2]
    mov     cx, 1
    mov     dx, buf
    int     21h
"""),
        "WRITE": ("call open2", """
    mov     ah, 40h
    mov     bx, [handle2]
    mov     cx, 1
    mov     dx, buf
    int     21h
"""),
    }[operation]

    self.mkcom_with_nasm("shretry", rf"""
bits 16
cpu 586
org 100h

{setup}
    ; no delay
    xor     cx, cx
    mov     dx, 3
    call    measure
    mov     dx, nodelayfail
    cmp     ax, 128
    ja      print

    ; The length of the delay unit depends on DOS and on the CPU, so find
    ; the delay that makes one retry take a noticeable time
    mov     di, 1
find:
    mov     cx, di
    mov     dx, 1
    call    measure
    cmp     ax, 256             ; about 0.1s at 2.5GHz
    jae     found
    add     di, di
    jnc     find
    mov     dx, noretryfail
    jmp     print

    ; 4 retries take 4 times longer
found:
    mov     si, ax
    mov     cx, di
    mov     dx, 4
    call    measure
    mov     dx, countfail
    mov     bx, si
    add     bx, si
    add     bx, si
    cmp     ax, bx
    jb      print
    add     bx, si
    add     bx, si
    cmp     ax, bx
    ja      print

    mov     dx, passmsg
print:
    mov     ah, 9
    int     21h
    mov     ax, 4c00h
    int     21h

setupfail:
    mov     dx, setupmsg
    jmp     print

busyfail:
    mov     dx, busymsg
    jmp     print

; cx = delay, dx = retries, returns TSC >> 20 in ax
; BIOS ticks can't be used, some are lost while DOS spins.
; The host can preempt us, which only adds time: take the best of 5.
measure:
    mov     word [best], 0ffffh
    mov     word [count], 5
.next:
    push    cx
    push    dx
    call    measure_once
    pop     dx
    pop     cx
    cmp     ax, [best]
    jae     .skip
    mov     [best], ax
.skip:
    dec     word [count]
    jnz     .next
    mov     ax, [best]
    ret

measure_once:
    mov     ax, 440bh
    int     21h
    jc      setupfail
    rdtsc
    shrd    eax, edx, 20
    mov     ebp, eax
{busy}
    jnc     busyfail
    rdtsc
    shrd    eax, edx, 20
    sub     eax, ebp
    ret

; open the file twice and lock its start with the first handle
open2:
    mov     ax, 3d42h           ; read/write, deny none
    mov     dx, fname
    int     21h
    jc      setupfail
    mov     [handle1], ax
    mov     ax, 3d42h
    int     21h
    jc      setupfail
    mov     [handle2], ax
    mov     ax, 5c00h
    mov     bx, [handle1]
    xor     cx, cx
    xor     dx, dx
    xor     si, si
    mov     di, 4
    int     21h
    jc      setupfail
    ret

handle1: dw 0
handle2: dw 0
best:    dw 0
count:   dw 0
buf:     db 0
fname:   db "foo.dat", 0
setupmsg:    db "FAIL: setup", 13, 10, '$'
busymsg:     db "FAIL: busy file was accessed", 13, 10, '$'
nodelayfail: db "FAIL: waited with no delay set", 13, 10, '$'
noretryfail: db "FAIL: no wait before the failure", 13, 10, '$'
countfail:   db "FAIL: retry count is not respected", 13, 10, '$'
passmsg:     db "PASS: retried", 13, 10, '$'
""")

    results = self.runDosemu("testit.bat", timeout=30,
                             config=_config(self, fstype, testdir))
    self.assertNotIn("FAIL:", results)
    self.assertIn("PASS:", results)


def mfs_share_retry_released(self, operation):
    """The file is released by another instance while we retry"""
    testdir = self.mkworkdir('d')
    self.mkfile("foo.dat", "some data", dname=testdir)
    self.mkfile("ready.dat", "0", dname=testdir)
    self.mkfile("go.dat", "0", dname=testdir)
    config = _config(self, "MFS", testdir)

    self.mkfile("testit.bat", """\
d:
c:\\waiter
rem end
""", newline="\r\n")

    self.mkfile("holder.bat", """\
d:
c:\\holder.com
""", newline="\r\n")

    # Hold the file for a second after the other instance says "go"
    self.mkcom_with_nasm("holder", r"""
bits 16
cpu 386
org 100h

    push    word 40h
    pop     fs
    mov     ax, 3d12h           ; read/write, deny all
    mov     dx, foo
    int     21h
    jc      exit
    mov     si, ax

    mov     ax, 3d42h           ; read/write, deny none
    mov     dx, go
    int     21h
    jc      exit
    mov     di, ax

    mov     ax, 3d41h
    mov     dx, ready
    int     21h
    jc      exit
    mov     bx, ax
    mov     ah, 40h
    mov     cx, 1
    mov     dx, one
    int     21h
    mov     ah, 3eh
    int     21h

    mov     bx, di
poll:
    hlt
    mov     ax, 4200h
    xor     cx, cx
    xor     dx, dx
    int     21h
    mov     ah, 3fh
    mov     cx, 1
    mov     dx, buf
    int     21h
    cmp     byte [buf], '1'
    jne     poll

    mov     ebp, [fs:6ch]
hold:
    hlt
    mov     eax, [fs:6ch]
    sub     eax, ebp
    cmp     eax, 18
    jb      hold

    mov     ah, 3eh
    mov     bx, si
    int     21h
exit:
    mov     ax, 4c00h
    int     21h

foo:    db "foo.dat", 0
ready:  db "ready.dat", 0
go:     db "go.dat", 0
one:    db '1'
buf:    db 0
""")

    function = {"OPEN": "3d12h", "CREATE": "3c00h"}[operation]
    self.mkcom_with_nasm("waiter", rf"""
bits 16
cpu 386
org 100h

    push    word 40h
    pop     fs
    mov     ax, 440bh           ; up to 40 retries, 4 * 64K us each
    mov     cx, 4
    mov     dx, 40
    int     21h

    mov     ax, 3d41h
    mov     dx, go
    int     21h
    mov     bx, ax
    mov     dx, gofail
    jc      print
    mov     ah, 40h
    mov     cx, 1
    mov     dx, one
    int     21h
    mov     ah, 3eh
    int     21h

    mov     ebp, [fs:6ch]
    mov     ax, {function}
    xor     cx, cx
    mov     dx, foo
    int     21h
    mov     dx, denied
    jc      print
    mov     eax, [fs:6ch]
    sub     eax, ebp
    mov     dx, notbusy
    cmp     eax, 9
    jb      print
    mov     dx, passmsg
print:
    mov     ah, 9
    int     21h
    mov     ax, 4c00h
    int     21h

foo:     db "foo.dat", 0
go:      db "go.dat", 0
one:     db '1'
gofail:  db "FAIL: can't signal the holder", 13, 10, '$'
denied:  db "FAIL: access denied", 13, 10, '$'
notbusy: db "FAIL: file was not busy", 13, 10, '$'
passmsg: db "PASS: got the released file", 13, 10, '$'
""")

    # The holder has its own config and logs, runDosemu() writes the usual ones
    self.mkfile("holder.conf", config, dname=self.imagedir)
    args = [str(self.dosemu),
            "--Fimagedir", str(self.imagedir),
            "-f", str(self.imagedir / "holder.conf"),
            "-n", "-q", "-td", "-ks",
            "-o", str(self.imagedir / "holder.log"),
            "-E", r"c:\holder.bat"]
    if self.use_cpu == 'emu':
        args += ["-z", "0"]
    with open(self.imagedir / "holder.out", "wb") as out:
        holder = Popen(args, stdin=DEVNULL, stdout=out, stderr=STDOUT)
    try:
        end = monotonic() + 30
        while (testdir / "ready.dat").read_text() != "1":
            self.assertIsNone(holder.poll(), "holder exited early")
            self.assertLess(monotonic(), end, "holder did not start")
            sleep(0.1)

        results = self.runDosemu("testit.bat", config=config, timeout=30)
        holder.wait(timeout=30)
    except TimeoutExpired:
        self.fail("holder did not stop")
    finally:
        if holder.poll() is None:
            holder.kill()
            holder.wait()

    self.assertNotIn("FAIL:", results)
    self.assertIn("PASS:", results)
