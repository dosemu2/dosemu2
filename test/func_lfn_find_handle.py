def lfn_find_handle(self):
    ename = "lfnfhndl"
    testdir = self.mkworkdir('d')
    (testdir / "file1.txt").write_text("Some data")
    (testdir / "file2.txt").write_text("Some data")

    config = """\
$_hdimage = "dXXXXs/c:hdtype1 dXXXXs/d:hdtype1 +1"
$_floppy_a = ""
"""

    self.mkfile("testit.bat", """\
d:
c:\\%s
rem end
""" % ename, newline="\r\n")

    self.mkcom_with_nasm(ename, r"""
bits 16
cpu 386

org 100h

section .text

    push    cs
    pop     ds
    push    cs
    pop     es

; LFN Find First, handle returned in AX
    mov     ax, 714eh
    mov     cx, 0
    mov     si, 1
    mov     dx, fspec
    mov     di, fdata
    stc
    int     21h
    jc      prfffail
    mov     [handle], ax
    mov     di, hexval
    call    tohex
    mov     dx, ffmsg
    call    prstr

; LFN Find Next
    mov     ax, 714fh
    mov     bx, [handle]
    mov     si, 1
    mov     di, fdata
    stc
    int     21h
    jc      prfnfail
    mov     dx, fnmsg
    call    prstr

; LFN Find Close
    mov     ax, 71a1h
    mov     bx, [handle]
    stc
    int     21h
    jc      prfcfail
    mov     dx, fcmsg
    call    prstr

; LFN Find Next on the closed handle must fail
    mov     ax, 714fh
    mov     bx, [handle]
    mov     si, 1
    mov     di, fdata
    stc
    int     21h
    jnc     prfnclosed
    mov     dx, fnclosedmsg
    jmp     exit

prfffail:
    mov     dx, fffailmsg
    jmp     exit
prfnfail:
    mov     dx, fnfailmsg
    jmp     exit
prfcfail:
    mov     dx, fcfailmsg
    jmp     exit
prfnclosed:
    mov     dx, fnclosedbad
    jmp     exit

exit:
    call    prstr
    mov     ax, 4c00h
    int     21h

prstr:
    mov     ah, 9
    int     21h
    ret

; AX -> 4 hex digits at ES:DI
tohex:
    mov     cx, 4
.l:
    rol     ax, 4
    mov     bl, al
    and     bl, 0fh
    add     bl, '0'
    cmp     bl, '9'
    jbe     .s
    add     bl, 'A' - '9' - 1
.s:
    mov     [di], bl
    inc     di
    loop    .l
    ret

section .data

fspec:
    db  "*.txt", 0
ffmsg:
    db  "FindFirst handle "
hexval:
    db  "????", 13, 10, '$'
fnmsg:
    db  "FindNext OK", 13, 10, '$'
fcmsg:
    db  "FindClose OK", 13, 10, '$'
fnclosedmsg:
    db  "FindNext on closed handle failed", 13, 10, '$'
fffailmsg:
    db  "FindFirst failed", 13, 10, '$'
fnfailmsg:
    db  "FindNext failed", 13, 10, '$'
fcfailmsg:
    db  "FindClose failed", 13, 10, '$'
fnclosedbad:
    db  "FindNext on closed handle succeeded", 13, 10, '$'

section .bss

handle:
    resw 1
fdata:
    resb 320
""")

    results = self.runDosemu("testit.bat", config=config)

    # (1 << 15) | (drive << 8) | index, D: is drive 3, first index is 1
    self.assertIn("FindFirst handle 8301", results)
    self.assertIn("FindNext OK", results)
    self.assertIn("FindClose OK", results)
    self.assertIn("FindNext on closed handle failed", results)
