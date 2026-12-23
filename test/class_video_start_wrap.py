"""A picture that starts near the end of the video memory wraps around.

The planar EGA and VGA modes see 64K of each plane.  When the start address
is so high that the picture does not fit below that, the rest of it comes
from the beginning of the plane.  Commander Keen 4 lets its pages wander
through the memory that way, and with the start address at 0xfc00 all but
the top of the screen was black on every other frame, because the rest was
taken from beyond the planes.

The probe draws two vertical lines through the whole plane and shows it
from 0xfc00 on, so that only the first 16 rows are above the wrap.  The
lines have to go all the way down.
"""

import unittest

from class_video_pel_panning import bright_runs, xwd_row
from common_framework import VideoProbeTestCase, DOSEMU_CONF_DEFAULT, mark

# how long the probe is given to boot and draw its lines
STARTUP = 30
# and how long the picture is left to settle after that
SETTLE = 1

CONF = DOSEMU_CONF_DEFAULT + '$_cpu_vm = "emulated"\n'

PROBE = r"""
	org	0x100
	bits	16

start:
	mov	ax, 0x000d		; EGA 320x200, 16 colours, planar
	int	0x10

	mov	dx, 0x3d4		; a logical line of 64 bytes
	mov	ax, 0x2013
	out	dx, ax

	mov	dx, 0x3c4		; write to all four planes at once
	mov	ax, 0x0f02
	out	dx, ax

	mov	ax, 0xa000
	mov	es, ax
	xor	di, di
	mov	cx, 0x8000		; clear the whole plane
	xor	ax, ax
	cld
	rep	stosw

	mov	cx, 0x10000 / 64
.row:
	mov	byte [es:di + 2], 0x80
	mov	byte [es:di + 6], 0x80
	add	di, 64
	loop	.row

	mov	dx, 0x3d4		; 16 rows before the end of the plane
	mov	ax, 0xfc0c
	out	dx, ax
	mov	ax, 0x000d
	out	dx, ax

	jmp	$
"""


class VgaStartWrapTestCase(VideoProbeTestCase, unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.prettyname = "StartWrap"

    @mark('video')
    def test_picture_wraps_at_the_end_of_the_plane(self):
        """what does not fit at the end comes from the beginning"""
        fbdir = self.imagedir / "fb"
        fbdir.mkdir()
        xvfb, display = self.startXvfb(fbdir)
        fb = fbdir / "Xvfb_screen0"
        rows = {}

        def look():
            """The rows of the screen that have the two lines on them."""
            found = {}
            for y in range(0, 600, 4):
                r, _w, _h = xwd_row(fb, y)
                runs = bright_runs(r) if r is not None else []
                if len(runs) == 2:
                    found[y] = tuple(runs)
            return found

        def watch(t):
            t.read(SETTLE)
            rows.update(look())

        try:
            self.runProbe(PROBE, config=CONF,
                          until=lambda out: bool(look()),
                          timeout=STARTUP, interact=watch,
                          env={"DISPLAY": ":%d" % display,
                               "SDL_VIDEODRIVER": "x11"})
        finally:
            self.stopProcess(xvfb)

        self.assertTrue(rows, "the two lines were never on the screen")
        # the window sticks out of the screen at the bottom
        self.assertEqual(sorted(rows), list(range(min(rows), 600, 4)),
                         "the lines do not go all the way down")
        self.assertEqual(len(set(rows.values())), 1,
                         "the lines are not straight")
