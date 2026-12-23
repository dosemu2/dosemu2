"""Video mode changes and window resizes under the SDL plugin, headless.

This exists because of a crash that only the combination reaches: DOS
switches video mode, SDL_change_mode() frees the rendering surface, and the
render thread is left holding dirty rectangles that were cut from it.  A
terminal test cannot see it -- it needs the real plugin, a real window and
a real render thread -- so this one brings its own X server.

It runs on VideoProbeTestCase: no DOS distribution, the video mode switching
is done by a probe booted as the command interpreter, here under SDL's x11
driver on an Xvfb of the case's own rather than the dummy one.
"""

import re
import unittest

from os import environ
from subprocess import PIPE, DEVNULL, run
from time import monotonic

from common_framework import (VideoProbeTestCase, DOSEMU_CONF_DEFAULT,
                              mark)

CONF = DOSEMU_CONF_DEFAULT + '$_force_vga_fonts = (1)\n'

# The program dosemu2 runs instead of a command interpreter.  It cycles
# 320x200x256, 80x25 text and 640x480x16 for as long as it is left alone,
# drawing into each so that the render thread has rectangles in hand across
# every switch.  It must never exit, or DOS complains and shuts down.
MODE_CYCLER = r"""
bits 16
org 0x100

start:
        mov     ax, 0x0013              ; 320x200x256
        int     0x10
        push    0xa000
        pop     es
        xor     di, di
        mov     cx, 32000
        mov     ax, 0x2424
        rep     stosw
        call    tick

        mov     ax, 0x0003              ; 80x25 text
        int     0x10
        mov     si, msg
.putc:  lodsb
        test    al, al
        jz      .done
        mov     ah, 0x0e
        xor     bx, bx
        int     0x10
        jmp     .putc
.done:  call    tick

        mov     ax, 0x0012              ; 640x480x16
        int     0x10
        push    0xa000
        pop     es
        xor     di, di
        mov     cx, 8000
        mov     ax, 0xffff
        rep     stosw
        call    tick

        mov     ax, 0x0003
        int     0x10
        call    tick
        jmp     start

tick:                                   ; about half a second of BIOS ticks
        mov     ah, 0
        int     0x1a
        mov     bx, dx
        add     bx, 9
.spin:  mov     ah, 0
        int     0x1a
        cmp     dx, bx
        jb      .spin
        ret

msg:    db      'MODE 3 TEXT ', 0
"""

# How many mode changes to insist on before calling the run a pass.  The
# crash this guards against needed one of them with the delay in place.
WANT_MODE_CHANGES = 30
# The resize test runs the same cycler, so it wants mode changes too, but
# fewer of them -- what it is really after is resizes landing on a window
# that keeps changing underneath them.
WANT_RESIZE_CHANGES = 8
WANT_RESIZES = 12
RESIZE_SIZES = ((800, 600), (1024, 768), (640, 480), (900, 700))

RUN_TIMEOUT = 120
# how often the window is resized
RESIZE_INTERVAL = 0.5

CRASH_MARKERS = (
    "Sync signal",            # dosemu2's own report of a fatal signal
    "Segmentation fault",
    "AddressSanitizer",       # when built with --enable-asan
    "Assertion `",            # glibc assert()
)


class SDL3VideoTestCase(VideoProbeTestCase, unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.prettyname = "SDL3Video"

    @mark('video')
    def test_video_mode_changes(self):
        """switching video mode repeatedly does not take the render thread down"""
        r = self.runCycler(WANT_MODE_CHANGES)
        self.assertGreaterEqual(
            r["changes"], WANT_MODE_CHANGES,
            "only %d video mode changes happened, the test proved nothing"
            % r["changes"])

    @mark('video')
    def test_window_resize(self):
        """resizing the window while the mode changes does not crash either"""
        r = self.runCycler(WANT_RESIZE_CHANGES, resize=True)
        self.assertGreaterEqual(
            r["resizes"], WANT_RESIZES,
            "only %d window resizes happened, the test proved nothing"
            % r["resizes"])
        self.assertGreaterEqual(
            r["changes"], WANT_RESIZE_CHANGES,
            "only %d video mode changes happened during the resizes"
            % r["changes"])

    def runCycler(self, want_changes, resize=False):
        """Run the mode cycler to completion and insist it did not crash."""
        fbdir = self.imagedir / "fb"
        fbdir.mkdir()
        xvfb, display = self.startXvfb(fbdir, screen="1280x1024x24")
        env = {
            "DISPLAY": ":%d" % display,
            "SDL_VIDEODRIVER": "x11",
        }
        logfile = self.logfiles['log'][0]
        pattern = re.compile(r"^SDL: using mode ", re.M)
        r = {"changes": 0, "resizes": 0}
        st = {"win": None, "next": 0}

        def crashed(out):
            text = out.decode(errors="replace")
            return [m for m in CRASH_MARKERS if m in text]

        def enough(out):
            """Asked on every pass of the run: resize, count, and say when.

            A crash does not always take the process with it -- dosemu2
            catches the signal and reports it -- so that ends the run too
            rather than sitting it out until the timeout.
            """
            if crashed(out):
                return True
            if logfile.exists():
                r["changes"] = len(pattern.findall(
                    logfile.read_text(errors="replace")))
            if resize and monotonic() >= st["next"]:
                st["next"] = monotonic() + RESIZE_INTERVAL
                if st["win"] is None:
                    st["win"] = self.findWindow(env)
                elif self.xdotool(env, "windowsize", st["win"],
                                  *map(str, RESIZE_SIZES[
                                      r["resizes"] % len(RESIZE_SIZES)])) \
                        is not None:
                    r["resizes"] += 1
                else:
                    return True     # the window is gone, no point carrying on
            return r["changes"] >= want_changes and \
                (not resize or r["resizes"] >= WANT_RESIZES)

        try:
            raw = self.runProbe(MODE_CYCLER, config=CONF, until=enough,
                                timeout=RUN_TIMEOUT, env=env, args=("-D+v",))
        finally:
            self.stopProcess(xvfb)

        died = crashed(raw)
        if died:
            self.fail("dosemu2 died after %d video mode changes and %d "
                      "window resizes (%r)"
                      % (r["changes"], r["resizes"], died[0]))
        return r

    def xdotool(self, env, *args):
        """Run xdotool on the case's X server; its output, or None."""
        e = dict(environ)
        e.update(env)
        p = run(["xdotool"] + list(args), env=e, stdout=PIPE, stderr=DEVNULL)
        return p.stdout if p.returncode == 0 else None

    def findWindow(self, env):
        """The id of dosemu2's window, or None while it has none."""
        got = self.xdotool(env, "search", "--class", "dosemu")
        ids = got.split() if got else []
        return ids[-1].decode() if ids else None
