from subprocess import DEVNULL, STDOUT, Popen, TimeoutExpired
from time import monotonic, sleep


def mfs_shared_create(self):
    """One instance creates and deletes a file, another one looks it up"""
    testdir = self.mkworkdir('d')

    config = """\
$_hdimage = "dXXXXs/c:hdtype1 dXXXXs/d:hdtype1 +1"
$_floppy_a = ""
"""

    self.mkfile("testit.bat", """\
d:
c:\\lookup
rem end
""", newline="\r\n")

    self.mkfile("creator.bat", """\
d:
c:\\creator.com
""", newline="\r\n")

    # Create and delete race.dat until stop.dat shows up
    self.mkcom_with_nasm("creator", r"""
bits 16
cpu 386
org 100h

    mov     dx, ready
    call    create
    jc      fail
loop1:
    mov     dx, race
    call    create
    jc      fail
    mov     ah, 41h
    int     21h
    jc      fail
    mov     ax, 4300h
    mov     dx, stop
    int     21h
    jc      loop1
    mov     ax, 4c00h
    int     21h
fail:
    mov     ax, 4c01h
    int     21h

create:
    mov     ah, 3ch
    xor     cx, cx
    int     21h
    jc      ret1
    mov     bx, ax
    mov     ah, 3eh
    int     21h
ret1:
    ret

ready:  db "ready.dat", 0
race:   db "race.dat", 0
stop:   db "stop.dat", 0
""")

    # Look race.dat up for 10 seconds
    self.mkcom_with_nasm("lookup", r"""
bits 16
cpu 386
org 100h

    push    word 40h
    pop     fs
    mov     ebp, [fs:6ch]
loop1:
    mov     ax, 4300h
    mov     dx, race
    int     21h
    adc     word [missing], 0
    mov     eax, [fs:6ch]
    sub     eax, ebp
    cmp     eax, 182
    jb      loop1

    ; both outcomes have to be seen, or the instances did not overlap
    mov     dx, failmsg
    cmp     word [missing], 0
    je      print
    mov     dx, passmsg
print:
    mov     ah, 9
    int     21h
    mov     ax, 4c00h
    int     21h

race:    db "race.dat", 0
missing: dw 0
passmsg: db "PASS: lookups done", 13, 10, '$'
failmsg: db "FAIL: file was never missing", 13, 10, '$'
""")

    # The creator has its own config and logs, runDosemu() writes the usual ones
    self.mkfile("creator.conf", config, dname=self.imagedir)
    args = [str(self.dosemu),
            "--Fimagedir", str(self.imagedir),
            "-f", str(self.imagedir / "creator.conf"),
            "-n", "-q", "-td", "-ks",
            "-o", str(self.imagedir / "creator.log"),
            "-E", r"c:\creator.bat"]
    if self.use_cpu == 'emu':
        args += ["-z", "0"]
    with open(self.imagedir / "creator.out", "wb") as out:
        creator = Popen(args, stdin=DEVNULL, stdout=out, stderr=STDOUT)
    try:
        end = monotonic() + 30
        while not (testdir / "ready.dat").exists():
            self.assertIsNone(creator.poll(), "creator exited early")
            self.assertLess(monotonic(), end, "creator did not start")
            sleep(0.1)

        results = self.runDosemu("testit.bat", config=config, timeout=30)
        self.assertIsNone(creator.poll(), "creator died")
        (testdir / "stop.dat").touch()
        creator.wait(timeout=30)
    except TimeoutExpired:
        self.fail("creator did not stop")
    finally:
        if creator.poll() is None:
            creator.kill()
            creator.wait()

    self.assertNotIn("FAIL:", results)
    self.assertIn("PASS:", results)
