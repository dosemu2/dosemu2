from common_framework import DOSEMU_CONF_DEFAULT


def serial_simple_read_echo(self):
    config = DOSEMU_CONF_DEFAULT
    config += """\
$_com1 = "exec '/usr/bin/echo -n -e hello_world\\\\n\\\\x1a'"
"""
    self.mkfile("testit.bat", """\
type com1
rem end
""", newline="\r\n")

    results = self.runDosemu("testit.bat", config=config)

    self.assertIn('hello_world', results)


def serial_simple_write_file(self):
    ofile = self.workdir / 'a.txt'

    config = DOSEMU_CONF_DEFAULT
    config += f"""\
$_com1 = "wrfile {ofile}"
"""
    self.mkfile("testit.bat", """\
echo hello > com1
rem end
""", newline="\r\n")

    self.runDosemu("testit.bat", config=config)
    try:
        text = ofile.read_text()
        self.assertIn('hello', text)
    except FileNotFoundError:
        raise self.failureException(f"file {ofile} was not created") from None


def serial_fossil_block_write(self):
    """ A FOSSIL block write must report how many bytes were really sent """

    # COM1 and COM2 are joined by a null-modem cable. COM2's receive queue
    # is much smaller than the block, so it can't be sent in one call.
    self.mkcom_with_nasm("fosblk", r"""
bits 16
cpu 386
org 100h

SIZE    equ 1000

        push    cs
        pop     es
        cld
        mov     di, outbuf          ; fill with a counting pattern
        xor     ax, ax
        mov     cx, SIZE
fill:   stosb
        inc     ax
        loop    fill

        xor     dx, dx              ; init FOSSIL on COM1 and COM2
init:   mov     ah, 4
        xor     bx, bx
        push    dx
        int     14h
        pop     dx
        mov     bx, dx
        mov     dx, m_init
        cmp     ax, 1954h
        jne     print
        mov     dx, bx
        inc     dx
        cmp     dx, 2
        jb      init

        push    es
        push    40h
        pop     es
        mov     bp, [es:6ch]        ; start time in timer ticks
        pop     es

send:   mov     cx, SIZE            ; send until the port takes no more
        sub     cx, [sent]
        jz      recv
        mov     di, outbuf
        add     di, [sent]
        xor     dx, dx
        mov     ah, 19h
        int     14h
        add     [sent], ax
        test    ax, ax
        jnz     send
recv:   mov     cx, SIZE            ; receive what has arrived
        sub     cx, [rcvd]
        jz      check
        mov     di, inbuf
        add     di, [rcvd]
        mov     dx, 1
        mov     ah, 18h
        int     14h
        add     [rcvd], ax
        sti
        push    es
        push    40h
        pop     es
        mov     ax, [es:6ch]
        pop     es
        sub     ax, bp
        cmp     ax, 182             ; give up after 10 seconds
        jb      send
        mov     dx, m_lost
        jmp     print

check:  mov     si, outbuf
        mov     di, inbuf
        mov     cx, SIZE
        repe    cmpsb
        mov     dx, m_diff
        jne     print
        mov     dx, m_ok
print:  mov     ah, 9
        int     21h
        mov     ax, 4c00h
        int     21h

sent    dw 0
rcvd    dw 0
m_init  db 'FOSSIL_NO_INIT', 13, 10, '$'
m_lost  db 'FOSSIL_DATA_LOST', 13, 10, '$'
m_diff  db 'FOSSIL_DATA_DIFFERS', 13, 10, '$'
m_ok    db 'FOSSIL_DATA_OK', 13, 10, '$'

section .bss
outbuf  resb SIZE
inbuf   resb SIZE
""")

    config = DOSEMU_CONF_DEFAULT
    config += """\
$_com1 = "nullmodem 2"
$_com2 = "nullmodem 1"
"""
    self.mkfile("testit.bat", """\
fossil
c:\\fosblk
rem end
""", newline="\r\n")

    results = self.runDosemu("testit.bat", config=config)

    self.assertIn('FOSSIL_DATA_OK', results)


def lpt_simple_write_pipe(self):
    ofile = self.workdir / 'a.txt'

    config = DOSEMU_CONF_DEFAULT
    config += f"""\
$_lpt1 = "cat - > {ofile}"
"""
    self.mkfile("testit.bat", """\
echo hello > lpt1
rem end
""", newline="\r\n")

    self.runDosemu("testit.bat", config=config)
    try:
        text = ofile.read_text()
        self.assertIn('hello', text)
    except FileNotFoundError:
        raise self.failureException(f"file {ofile} was not created") from None
