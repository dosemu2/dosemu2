"""A new display start address counts from the next vertical retrace.

The CRTC looks at the start address once a frame, when the retrace begins,
while the horizontal pel panning works at once.  A program that scrolls
smoothly therefore writes the start address, waits for the retrace and then
writes the panning that belongs to it.  When the start address was used as
soon as it was written, every frame that was drawn during that wait had the
new start and the old panning, and the picture jumped back and forth by up
to seven pixels: Bio Menace, issue #2957.

The probe keeps two pages with the same two vertical lines on them, but the
second page is meant to be displayed one byte and PAN pixels further to the
right, and has its lines drawn that much further to the right too.  It
flips between the pages the way the games do.  Whichever page is shown, the
lines belong in the same place, so they must never be seen to move.
"""

import unittest

from time import monotonic

from class_video_pel_panning import bright_runs, xwd_row
from common_framework import VideoProbeTestCase, DOSEMU_CONF_DEFAULT, KNOWNFAIL, mark

# the panning of the second page, in source pixels
PAN = 4

# how long the lines are watched for once they are up, and how often
WATCH = 5
SHOT_INTERVAL = 0.01
# how long the probe is given to boot and draw its lines
STARTUP = 30

CONF = DOSEMU_CONF_DEFAULT + '$_cpu_vm = "emulated"\n'

PROBE = r"""
	org	0x100
	bits	16

PAGE2	equ	0x4000

start:
	mov	ax, 0x000d		; EGA 320x200, 16 colours, planar
	int	0x10

	mov	dx, 0x3d4		; a logical line of 80 bytes = 640 px
	mov	ax, 0x2813
	out	dx, ax

	mov	dx, 0x3c4		; write to all four planes at once
	mov	ax, 0x0f02
	out	dx, ax

	mov	ax, 0xa000
	mov	es, ax
	xor	di, di
	mov	cx, 0x4000		; clear both pages
	xor	ax, ax
	cld
	rep	stosw

	xor	di, di
	mov	cx, 200
.row:					; the lines are at 16 and at 48 ...
	mov	byte [es:di + 2], 0x80
	mov	byte [es:di + 6], 0x80
					; ... and here 8 + PAN further
	mov	byte [es:di + PAGE2 + 3], 0x80 >> %(pan)d
	mov	byte [es:di + PAGE2 + 7], 0x80 >> %(pan)d
	add	di, 80
	loop	.row

flip:
	mov	bx, PAGE2 + 1
	mov	cl, %(pan)d
	call	show
	xor	bx, bx
	mov	cl, 0
	call	show
	jmp	flip

; bx = start address, cl = the panning that goes with it
show:
	mov	dx, 0x3da		; while the picture is being displayed
.disp:
	in	al, dx
	test	al, 8
	jnz	.disp

	mov	dx, 0x3d4
	mov	al, 0x0c
	mov	ah, bh
	out	dx, ax
	mov	al, 0x0d
	mov	ah, bl
	out	dx, ax

	mov	dx, 0x3da
.retr:
	in	al, dx			; this also resets the flipflop
	test	al, 8
	jz	.retr

	mov	dx, 0x3c0
	mov	al, 0x13 | 0x20		; index, and keep the video on
	out	dx, al
	mov	al, cl
	out	dx, al
	ret
"""


class VgaStartLatchTestCase(VideoProbeTestCase, unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.prettyname = "StartLatch"
        # fails now and then on a busy machine, see PR #3240
        cls.actions = {
            "test_start_address_waits_for_the_retrace": KNOWNFAIL,
        }

    @mark('video')
    def test_start_address_waits_for_the_retrace(self):
        """the start address and the panning written after it go together"""
        fbdir = self.imagedir / "fb"
        fbdir.mkdir()
        xvfb, display = self.startXvfb(fbdir)
        fb = fbdir / "Xvfb_screen0"
        seen = []

        def look():
            """Where the two lines are now, or None if they are not up."""
            r, _w, _h = xwd_row(fb, 300)
            runs = bright_runs(r) if r is not None else []
            return tuple(runs) if len(runs) == 2 else None

        def watch(t):
            end = monotonic() + WATCH
            while monotonic() < end:
                got = look()
                if got is not None:
                    seen.append(got)
                # keep the pty drained while waiting for the next look
                t.read(SHOT_INTERVAL)

        try:
            self.runProbe(PROBE % {"pan": PAN}, config=CONF,
                          until=lambda out: look() is not None,
                          timeout=STARTUP, interact=watch,
                          env={"DISPLAY": ":%d" % display,
                               "SDL_VIDEODRIVER": "x11"})
        finally:
            self.stopProcess(xvfb)

        self.assertTrue(seen, "the two lines were never on the screen")
        places = {p: seen.count(p) for p in set(seen)}
        self.assertEqual(len(places), 1,
                         "the lines should never move and were seen at %s"
                         % places)
