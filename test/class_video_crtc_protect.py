"""CR11 bit 7 protects the CRTC timing registers, and software counts on it.

The VGA BIOS leaves the write protect bit of CR11 set, so CR0-CR7 are read
only until a program clears it.  The one exception is bit 4 of CR07, the
ninth bit of the line compare value: that bit stays writable, which is the
whole point of the arrangement.  A program that wants a split screen writes
CR07 to reach that bit and expects the vertical timing bits sitting in the
same register to be left alone.

vgaemu used to clear the protection on every mode set while loading a
register table that has it on, so such a write went through whole.  The
Catacomb Abyss (issue #910) writes CR07 = 0x01 to put its status bar on a
split screen, and that turned the display from 400 scan lines into 144: the
top of the view was stretched over the window and everything below it,
status bar included, was gone.

The probe needs a graphics backend to have CRTC ports at all, but not a
display, which is what VideoProbeTestCase gives it: SDL's dummy driver, and
the probe booted as the command interpreter instead of DOS.
"""

import re
import unittest

from common_framework import (VideoProbeTestCase, DOSEMU_CONF_DEFAULT,
                              VIDEO_RUN_TIMEOUT, mark)

REPORT = re.compile(r"orig=([0-9a-f]{2}) prot=([0-9a-f]{2}) free=([0-9a-f]{2})")

CONF = DOSEMU_CONF_DEFAULT + '$_cpu_vm = "emulated"\n'

PROBE = r"""
; Read CR07 as the BIOS leaves it, write it once with the protection on and
; once with the protection lifted, and write the three values to a file.
	org	0x100
	bits	16

CRTC	equ	0x3d4			; colour modes only

start:
	push	cs
	pop	ds

	mov	ax, 0x000d		; EGA 320x200, what the game uses
	int	0x10

	mov	al, 0x07
	call	crtc_read
	mov	[val_orig], al

; The line compare bit in CR07 is writable whatever the protection says,
; the timing bits in the same register are not.
	mov	al, 0x07
	mov	ah, 0x01
	call	crtc_write
	mov	al, 0x07
	call	crtc_read
	mov	[val_prot], al

; With the protection lifted the same write has to take effect whole.
	mov	al, 0x11
	call	crtc_read
	and	al, 0x7f
	mov	ah, al
	mov	al, 0x11
	call	crtc_write
	mov	al, 0x07
	mov	ah, 0x01
	call	crtc_write
	mov	al, 0x07
	call	crtc_read
	mov	[val_free], al

	mov	ax, 0x0003
	int	0x10

	mov	al, [val_orig]
	mov	di, out_orig
	call	hex8
	mov	al, [val_prot]
	mov	di, out_prot
	call	hex8
	mov	al, [val_free]
	mov	di, out_free
	call	hex8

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

; al = index, returns the value in al
crtc_read:
	mov	dx, CRTC
	out	dx, al
	inc	dx
	in	al, dx
	ret

; al = index, ah = value
crtc_write:
	mov	dx, CRTC
	out	dx, al
	inc	dx
	mov	al, ah
	out	dx, al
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

val_orig	db	0
val_prot	db	0
val_free	db	0

fname		db	'crtcprot.txt', 0
msg		db	'orig='
out_orig	db	'??'
		db	' prot='
out_prot	db	'??'
		db	' free='
out_free	db	'??'
		db	13, 10, '$'
msglen		equ	$ - msg
msg_done	db	'PROBE DONE', 13, 10, '$'
"""


class VgaCrtcProtectTestCase(VideoProbeTestCase, unittest.TestCase):
    """One run of the probe, read by both tests."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.prettyname = "CrtcProtect"

    def probe(self):
        """Run the probe once and hand back (orig, protected, unprotected)."""
        if self.__class__.report is not None:
            self.relog()
            return self.__class__.report

        result = self.workdir / "crtcprot.txt"

        # under the dummy driver the probe's own "done" goes to a screen
        # nobody reads, so the report it leaves on C: is what says it is done
        def reported(out):
            return result.is_file() and \
                REPORT.search(result.read_text(errors="replace"))

        self.runProbe(PROBE, config=CONF, until=reported,
                      timeout=VIDEO_RUN_TIMEOUT)

        if not result.is_file():
            self.fail("the probe wrote nothing")
        m = REPORT.search(result.read_text(errors="replace"))
        if not m:
            self.fail("the probe wrote nothing we can read: %r"
                      % result.read_text(errors="replace"))

        self.__class__.report = (int(m.group(1), 16), int(m.group(2), 16),
                                 int(m.group(3), 16))
        return self.__class__.report

    @mark('video')
    def test_mode_set_leaves_the_timing_registers_protected(self):
        """writing CR07 changes the line compare bit and nothing else"""
        orig, prot, _ = self.probe()
        if prot != (orig & 0xef):
            self.fail("CR07 was 0x%02x after the mode set and 0x%02x after "
                      "writing 0x01 to it; the protection in CR11 should "
                      "have kept everything but bit 4, leaving 0x%02x"
                      % (orig, prot, orig & 0xef))

    @mark('video')
    def test_the_protection_can_be_lifted(self):
        """clearing CR11 bit 7 makes CR07 writable again"""
        _, _, free = self.probe()
        if free != 0x01:
            self.fail("CR07 is 0x%02x after writing 0x01 to it with the "
                      "protection in CR11 cleared, and it should be 0x01: "
                      "the protection cannot be turned off" % free)
