"""A VBE mode that has no reserved field reports position 0 for it.

VBE leaves the position of the reserved field undefined when its size is
zero, and cards report both as zero.  vgaemu used to compute the position
from the sum of the colour mask sizes and report it whatever the size came
out as, so every 16 bpp mode said "0 bits at 16" and every 24 bpp mode "0
bits at 24".

Allegro compares both numbers against the ones it wants for the colour
depth it was asked for, and for 16 and 24 bpp it wants 0 and 0.  So it
dropped every truecolour mode dosemu2 offered and fell back to 8 bpp,
which is how an Allegro game came to show a 24 bpp image as colour noise
(issue #1516).

The probe asks for the mode information of one 16 bpp and one 24 bpp mode
and writes both reserved fields out.  It runs on
VideoProbeTestCase: SDL's dummy driver, and the probe booted as the command
interpreter instead of DOS.
"""

import re
import unittest

from common_framework import (VideoProbeTestCase, DOSEMU_CONF_DEFAULT,
                              VIDEO_RUN_TIMEOUT, mark)

REPORT = re.compile(r"m16=([0-9a-f]{8}) m24=([0-9a-f]{8})")

CONF = DOSEMU_CONF_DEFAULT + '$_cpu_vm = "emulated"\n'

MODE_16BPP = 0x111			# 640x480, 5:6:5
MODE_24BPP = 0x112			# 640x480, 8:8:8

PROBE = r"""
; Ask for the mode information of a 16 and a 24 bpp mode and write out the
; mode attributes together with the size and the position of the reserved
; field.
	org	0x100
	bits	16

start:
	push	cs
	pop	ds
	push	cs
	pop	es

	mov	cx, MODE16
	mov	bp, out16
	call	query
	mov	cx, MODE24
	mov	bp, out24
	call	query

	mov	ah, 0x3c
	xor	cx, cx
	mov	dx, fname
	int	0x21
	jc	done
	mov	bx, ax
	mov	dx, msg
	mov	cx, msglen
	mov	ah, 0x40
	int	0x21
	mov	ah, 0x3e
	int	0x21
done:
	mov	dx, msg_done
	mov	ah, 9
	int	0x21
; stay put: a command interpreter that exits is started again
.hang:
	hlt
	jmp	.hang

; cx = mode, bp = where the eight characters go
query:
	push	cx
	mov	di, block		; a mode we cannot query must not
	mov	cx, 0x80		; leave the previous one's data behind
	xor	ax, ax
	cld
	rep	stosw
	pop	cx

	mov	di, block
	mov	ax, 0x4f01
	int	0x10
	cmp	ax, 0x004f
	je	.ok
	mov	word [block], 0		; not supported: no attributes at all
.ok:
	mov	ax, [block]		; ModeAttributes
	mov	di, bp
	call	hex16
	mov	al, [block + 0x25]	; RsvdMaskSize
	lea	di, [bp + 4]
	call	hex8
	mov	al, [block + 0x26]	; RsvdFieldPos
	lea	di, [bp + 6]
	call	hex8
	ret

; ax = word, ds:di = the four characters to write it to
hex16:
	push	ax
	mov	al, ah
	call	hex8
	pop	ax
	add	di, 2
	call	hex8
	ret

; al = byte, ds:di = the two characters to write it to
hex8:
	mov	ah, al
	shr	al, 4
	call	hexdig
	mov	[di], al
	mov	al, ah
	and	al, 0x0f
	call	hexdig
	mov	[di + 1], al
	ret

hexdig:
	add	al, '0'
	cmp	al, '9'
	jbe	.done
	add	al, 'a' - '0' - 10
.done:
	ret

fname		db	'vbemode.txt', 0
msg		db	'm16='
out16		db	'????????'
		db	' m24='
out24		db	'????????'
		db	13, 10, '$'
msglen		equ	$ - msg
msg_done	db	'PROBE DONE', 13, 10, '$'
block		times	0x100 db 0
"""


class VbeModeInfoTestCase(VideoProbeTestCase, unittest.TestCase):
    """One run of the probe, read by both tests."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.prettyname = "VbeModeInfo"

    def probe(self):
        """Run the probe once and hand back both modes' numbers."""
        if self.__class__.report is not None:
            self.relog()
            return self.__class__.report

        result = self.workdir / "vbemode.txt"

        # under the dummy driver the probe's own "done" goes to a screen
        # nobody reads, so the report it leaves on C: is what says it is done
        def reported(out):
            return result.is_file() and \
                REPORT.search(result.read_text(errors="replace"))

        # the modes asked about, as the defines the probe is written against
        self.runProbe("%%define MODE16 %#x\n%%define MODE24 %#x\n"
                      % (MODE_16BPP, MODE_24BPP) + PROBE,
                      config=CONF, until=reported, timeout=VIDEO_RUN_TIMEOUT)

        if not result.is_file():
            self.fail("the probe wrote nothing")
        text = result.read_text(errors="replace")
        m = REPORT.search(text)
        if not m:
            self.fail("the probe wrote nothing we can read: %r" % text)

        def split(s):
            return int(s[0:4], 16), int(s[4:6], 16), int(s[6:8], 16)

        self.__class__.report = (split(m.group(1)), split(m.group(2)))
        return self.__class__.report

    def check(self, mode, attr, size, pos):
        if not attr & 1:
            self.skipTest("this build does not offer mode %#x" % mode)
        if size:
            self.skipTest("mode %#x has a reserved field of %d bits"
                          % (mode, size))
        if pos:
            self.fail("mode %#x reports a reserved field of 0 bits at "
                      "position %d, and a field of no bits has to sit at 0: "
                      "a program matching both numbers drops the mode"
                      % (mode, pos))

    @mark('video')
    def test_16bpp_mode_reserved_field(self):
        """a 5:6:5 mode reports no reserved field at position 0"""
        (attr, size, pos), _ = self.probe()
        self.check(MODE_16BPP, attr, size, pos)

    @mark('video')
    def test_24bpp_mode_reserved_field(self):
        """an 8:8:8 mode reports no reserved field at position 0"""
        _, (attr, size, pos) = self.probe()
        self.check(MODE_24BPP, attr, size, pos)
