from common_framework import DOSEMU_CONF_DEFAULT


def mscdex_seek(self):
    # A seek request is a 24 byte block ending in the 4 byte start sector.
    # The bytes after it belong to the caller, and are all ones here.
    sector = 1234
    img = self.imagedir / "seek.img"
    img.touch()
    config = DOSEMU_CONF_DEFAULT + """\
$_cdrom = "%s"
$_debug = "-D+C"
""" % img

    self.mkbat_testit("cdseek")
    self.mkcom_with_nasm("cdseek", """
bits 16
org 100h                    ; .com file, so ES is our own segment

; call dosemu2's CD-ROM helper directly, as the DOS driver does
    mov     di, req         ; ES:DI = request block
    mov     ax, 0340h       ; AH=03h seek, AL=40h CD-ROM helper
    int     0e6h            ; dosemu2 helper interrupt
    ret

req:
    times 20 db 0           ; header fields, which seek ignores
    dd      %d              ; offset 20: start sector, last 4 bytes of request
    dd      -1              ; guard: reading more than 4 bytes picks this up
""" % sector)

    self.runDosemu("testit.bat", config=config)

    self.assertIn("CDROM: seek to offset %d\n" % (sector * 2048),
                  self.boot_log())
