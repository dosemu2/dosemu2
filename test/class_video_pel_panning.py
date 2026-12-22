"""Horizontal pel panning moves the picture by single pixels.

Register 0x13 of the attribute controller is the fine half of the display
start: it drops up to seven pixels from the left of the first byte the CRTC
fetches, so the picture slides sideways a pixel at a time while the start
address moves it eight at a time.  Commander Keen and the rest of id's EGA
engines scroll that way -- they write the register on every frame -- and
vgaemu used to store the value and never look at it again, which is why
scrolling moved in jumps of eight pixels (issue #501).

The probe draws two one-pixel vertical lines 32 pixels apart on a screen
that is wider than the display, then flips the panning between 0 and 4 for
as long as it runs.  The test watches the framebuffer of an Xvfb that has
nothing else in it and looks at where the lines are: the distance between
the two lines gives the scale the window is drawn at, and the lines have to
take exactly two positions, four source pixels apart.
"""

import struct
import unittest

from time import monotonic

from common_framework import VideoProbeTestCase, DOSEMU_CONF_DEFAULT, mark

# what the probe alternates between, in source pixels
PAN = 4
# the two lines it draws, in source pixels
LINE_A = 16
LINE_B = 48

# how often the screen is looked at, and how many looks at each of the two
# positions are enough
SHOT_INTERVAL = 0.1
SHOTS_EACH = 3
# the longest the lines are watched for once they are up
WATCH = 10
# how long the probe is given to boot and draw its lines
STARTUP = 30

CONF = DOSEMU_CONF_DEFAULT + '$_cpu_vm = "emulated"\n'

PROBE = r"""
; Draw two one-pixel vertical lines %(a)d pixels apart on a screen that is
; wider than the display, then step the horizontal pel panning register.
	org	0x100
	bits	16

start:
	mov	ax, 0x000d		; EGA 320x200, 16 colours, planar
	int	0x10

	mov	dx, 0x3d4		; a logical line of 80 bytes = 640 px,
	mov	al, 0x13		; so there is something to pan in from
	out	dx, al			; the right
	inc	dx
	mov	al, 0x28
	out	dx, al

	mov	dx, 0x3c4		; write to all four planes at once
	mov	al, 0x02
	out	dx, al
	inc	dx
	mov	al, 0x0f
	out	dx, al

	mov	ax, 0xa000
	mov	es, ax
	xor	di, di
	mov	cx, 0x4000		; clear what we are going to show
	xor	ax, ax
	cld
	rep	stosw

	xor	di, di
	mov	cx, 200
.row:
	mov	byte [es:di + %(ba)d], 0x80
	mov	byte [es:di + %(bb)d], 0x80
	add	di, 80
	loop	.row

loop_pan:
	xor	al, al
	call	set_pan
	call	wait_a_while
	mov	al, %(pan)d
	call	set_pan
	call	wait_a_while
	jmp	loop_pan

; al = panning value
set_pan:
	push	ax
	mov	dx, 0x3da		; the flipflop starts at the index
	in	al, dx
	mov	dx, 0x3c0
	mov	al, 0x13 | 0x20		; index, and keep the video on
	out	dx, al
	pop	ax
	out	dx, al
	ret

wait_a_while:
	push	cx
	mov	cx, 9			; about half a second
.t:
	push	cx
	mov	ah, 0x86
	mov	cx, 0
	mov	dx, 55000
	int	0x15
	pop	cx
	loop	.t
	pop	cx
	ret
"""


def xwd_row(path, y):
    """One row of an Xvfb -fbdir dump, as a list of (r + g + b)."""
    data = path.read_bytes()
    if len(data) < 100:
        return None, 0, 0
    f = struct.unpack(">25I", data[:100])
    hdr, width, height, ncolors = f[0], f[4], f[5], f[19]
    bpp, bpl = f[11], f[12]
    if bpp not in (24, 32) or y >= height:
        return None, width, height
    off = hdr + ncolors * 12 + y * bpl
    step = bpp // 8
    line = data[off:off + width * step]
    if len(line) < width * step:
        return None, width, height
    return ([sum(line[x * step:x * step + 3]) for x in range(width)],
            width, height)


def bright_runs(row, threshold=300):
    """The first column of each run of bright pixels in the row."""
    runs = []
    prev = False
    for x, v in enumerate(row):
        cur = v > threshold
        if cur and not prev:
            runs.append(x)
        prev = cur
    return runs


class VgaPelPanningTestCase(VideoProbeTestCase, unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.prettyname = "PelPanning"

    def positions(self):
        """Where the two lines are in each snapshot, as (first, second)."""
        fbdir = self.imagedir / "fb"
        fbdir.mkdir()
        xvfb, display = self.startXvfb(fbdir)
        fb = fbdir / "Xvfb_screen0"
        seen = []

        def look():
            """Where the two lines are now, or None if they are not up."""
            for y in range(40, 560, 20):
                r, _w, _h = xwd_row(fb, y)
                if r is not None and len(bright_runs(r)) == 2:
                    return tuple(bright_runs(r))
            return None

        def watch(t):
            end = monotonic() + WATCH
            while monotonic() < end:
                got = look()
                if got is not None:
                    seen.append(got)
                firsts = [a for a, _b in seen]
                if len(set(firsts)) >= 2 and \
                        all(firsts.count(a) >= SHOTS_EACH for a in firsts):
                    return
                # keep the pty drained while waiting for the next look
                t.read(SHOT_INTERVAL)

        try:
            # nothing is printed or written to wait for: the probe only
            # draws, so the run is done booting once its lines are up
            self.runProbe(PROBE % {"a": LINE_B - LINE_A, "pan": PAN,
                                   "ba": LINE_A // 8, "bb": LINE_B // 8},
                          config=CONF, until=lambda out: look() is not None,
                          timeout=STARTUP, interact=watch,
                          env={"DISPLAY": ":%d" % display,
                               "SDL_VIDEODRIVER": "x11"})
        finally:
            self.stopProcess(xvfb)

        if not seen:
            self.fail("the two lines the probe draws were never on the "
                      "screen")
        return seen

    @mark('video')
    def test_the_picture_moves_by_single_pixels(self):
        """panning by 4 moves the picture by 4 source pixels, not by 8"""
        seen = self.positions()
        places = sorted(set(a for a, _b in seen))
        scale = set((b - a) for a, b in seen)
        if len(scale) != 1:
            self.fail("the two lines are %s apart in different snapshots and "
                      "should always be the same" % sorted(scale))
        scale = scale.pop() / (LINE_B - LINE_A)
        if len(places) == 1:
            self.fail("the picture never moved: the probe alternates the "
                      "panning between 0 and %d and the lines stayed at %d"
                      % (PAN, places[0]))
        if len(places) != 2:
            self.fail("the lines took %d positions (%s) and the probe only "
                      "asks for two" % (len(places), places))
        moved = (places[1] - places[0]) / scale
        if moved != PAN:
            self.fail("panning by %d moved the picture by %g source pixels; "
                      "the lines were at %s with the window drawn at %g "
                      "times the size" % (PAN, moved, places, scale))

