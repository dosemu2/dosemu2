
CONF_MFS_D = """\
$_hdimage = "dXXXXs/c:hdtype1 dXXXXs/d:hdtype1 +1"
$_floppy_a = ""
"""

CONF_FAT_D = """\
$_hdimage = "dXXXXs/c:hdtype1 %s +1"
$_floppy_a = ""
"""

SRC_ASM_HANDLER = """\
.code32

.text
.global _int24_handler
_int24_handler:
    movw $1, _int24_received
    movw %ax, _int24_received_AX
    movw %di, _int24_received_DI
    movw %bp, _int24_received_BP
    movw %si, _int24_received_SI

/* Values for critical error handler action code:
      00h ignore error and continue processing request;
      01h retry operation
      02h terminate program as though INT 21/AH=4Ch called (INT 20h for DOS 1.x)
      03h fail system call in progress (DOS 3+) */
    movb $3, %al
    iret

.data
.global _int24_received
_int24_received:
    .word 0
.global _int24_received_AX
_int24_received_AX:
    .word 0
.global _int24_received_DI
_int24_received_DI:
    .word 0
.global _int24_received_BP
_int24_received_BP:
    .word 0
.global _int24_received_SI
_int24_received_SI:
    .word 0
"""

SRC_C_COMMON = r"""\
#define FNAME "FOO.DAT"

extern void *int24_handler;
extern volatile uint16_t int24_received;
extern volatile uint16_t int24_received_AX;
extern volatile uint16_t int24_received_DI;
extern volatile uint16_t int24_received_BP;
extern volatile uint16_t int24_received_SI;

static __dpmi_paddr old_vec;

int install_int24(void)
{
  __dpmi_paddr new_vec;

  __dpmi_get_protected_mode_interrupt_vector(0x24, &old_vec);

  new_vec.selector = _go32_my_cs();
  new_vec.offset32 = (uintptr_t)&int24_handler;
  if (__dpmi_set_protected_mode_interrupt_vector(0x24, &new_vec) == -1)
    return -1;

  return 0;
}

void restore_int24(void)
{
  __dpmi_set_protected_mode_interrupt_vector(0x24, &old_vec);
}

unsigned short sharemode(const char *s) {
  if (strcmp(s, "SH_COMPAT") == 0)
    return SH_COMPAT;

  if (strcmp(s, "SH_DENYRW") == 0)
    return SH_DENYRW;

  if (strcmp(s, "SH_DENYWR") == 0)
    return SH_DENYWR;

  if (strcmp(s, "SH_DENYRD") == 0)
    return SH_DENYRD;

  if (strcmp(s, "SH_DENYNO") == 0)
    return SH_DENYNO;

  return 0xff;
}

unsigned short openmode(const char *s) {
  if (strcmp(s, "RW") == 0)
    return O_RDWR;
  if (s[0] == 'R')
    return O_RDONLY;
  if (s[0] == 'W')
    return O_WRONLY;
  return 0xff;
}
"""

SRC_C_SHARE = r"""\
#include <dos.h>
#include <dir.h>
#include <fcntl.h>
#include <io.h>
#include <process.h>
#include <share.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <dpmi.h>
#include <go32.h>

{SRC_C_COMMON}

int main(int argc, char *argv[]) {
  int handle;
  int ret;
  int primary = -1;
  unsigned short prismode, priomode, secsmode, secomode;

#ifdef OPENFILE
    printf("INFO: OPENFILE defined\n");
#elif SETFATTR
    printf("INFO: SETFATTR defined\n");
#else
#error Neither OPENFILE nor SETFATTR defined at compilation
#endif

  if (argc < 6) {
    printf("FAIL: Missing arguments (primary|secondary) prismode priomode secsmode secomode\n");
    return -2;
  }
  if (strcmp(argv[1], "primary") == 0)
    primary = 1;
  if (strcmp(argv[1], "secondary") == 0)
    primary = 0;
  if (primary < 0) {
    printf("FAIL: Invalid argument (primary|secondary)\n");
    return -2;
  }

  prismode = sharemode(argv[2]);
  if (prismode == 0xff) {
    printf("FAIL: Invalid argument prismode '%s'\n", argv[2]);
    return -2;
  }
  priomode = openmode(argv[3]);
  if (priomode == 0xff) {
    printf("FAIL: Invalid argument priomode '%s'\n", argv[3]);
    return -2;
  }
  secsmode = sharemode(argv[4]);
  if (secsmode == 0xff) {
    printf("FAIL: Invalid argument secsmode '%s'\n", argv[4]);
    return -2;
  }
  secomode = openmode(argv[5]);
  if (secomode == 0xff) {
    printf("FAIL: Invalid argument secomode '%s'\n", argv[5]);
    return -2;
  }

  if (primary) {
    unsigned short mode = prismode | priomode;
    ret = _dos_open(FNAME, mode, &handle);
    if (ret != 0) {
      printf("FAIL:('%s', '%s', '%s', '%s', '%s')[primary denied]\n",
          argv[2], argv[3], argv[4], argv[5]);
      return -1;
    }
    printf("INFO: primary: file was opened with mode 0x%04x\n", mode);

    // Now start second copy
    spawnlp(P_WAIT, argv[0], argv[0], "secondary", argv[2], argv[3], argv[4], argv[5], NULL);

  } else { // secondary
    unsigned short mode = secsmode | secomode;
    int rc;

    if ((rc = install_int24()) != 0) {
      printf("FAIL: Failed to install int24 handler (%d)\n", rc);
      return 1;
    }

#ifdef OPENFILE
    ret = _dos_open(FNAME, mode, &handle);
#else
    ret = _dos_setfileattr(FNAME, _A_ARCH);
#endif
    if (ret == 0) {
      printf("FAIL: secondary operation was ALLOWED\n");
      _dos_close(handle);
      ret = -1;
    } else {
      int mydoserrno = _doserrno;
      struct DOSERROR error_info;

      // Calls INT 21h, AX=5900h
      dosexterr(&error_info);

      if (int24_received) {
        printf("INFO: secondary: operation got INT24\n");
        printf("INFO: Int24 AX: 0x%04x\n", int24_received_AX);
        printf("INFO: Int24 DI: 0x%04x\n", int24_received_DI);
        printf("INFO: Int24 BP: 0x%04x\n", int24_received_BP);
        printf("INFO: Int24 SI: 0x%04x\n", int24_received_SI);
      } else {
        printf("INFO: secondary: operation got DENY\n");
      }
      printf("INFO: Operation returns: '0x%02x'\n", ret);
      printf("INFO: DJGPP _doserrno:   '0x%02x'\n", mydoserrno);
      printf("INFO: Extended Error:    '0x%02x'\n", error_info.exterror);
      printf("INFO: Error Class:       '0x%02x'\n", error_info.class);
      printf("INFO: Suggested Action:  '0x%02x'\n", error_info.action);
      printf("INFO: Error Locus:       '0x%02x'\n", error_info.locus);

      ret = 0;
    }
    restore_int24();
  }

  return ret;
}
""".replace("{SRC_C_COMMON}", SRC_C_COMMON)


def run_share_test(self, fstype, secop="open", int24=False):

    testdir = self.mkworkdir('d')

    share = self.share_command(fstype)

    if secop == "open":
        name = "sharopen"
        op = "-DOPENFILE"
    else:
        if int24 == False:
            raise ValueError("Invalid combination secop == 'setfattr' and int24 == False")
        name = "sharsetf"
        op = "-DSETFATTR"

    if int24:
        args = "primary SH_DENYRW RW SH_COMPAT RW"
    else:
        args = "primary SH_DENYRW RW SH_DENYRW RW"

    self.mkfile("testit.bat", f"""\
set LFN=n
{share}
d:
c:\\{name} {args}
rem end
""", newline="\r\n")

    # assemble handler
    handler_S = self.workdir / 'handler.S'
    handler_S.write_text(SRC_ASM_HANDLER)

    # compile sources
    self.mkexe_with_djgpp(name, SRC_C_SHARE, extraargs=[op, f'{handler_S}',])

    self.mkfile("FOO.DAT", "some data", dname=testdir)

    if fstype == "MFS":
        config = CONF_MFS_D
    else:       # FAT
        config = CONF_FAT_D % self.mkimage("12", cwd=testdir)

    results = self.runDosemu("testit.bat", config=config)

    self.assertIn("INFO: primary: file was opened", results)

    if secop == "open":
        if int24:
            self.assertIn("INFO: secondary: operation got INT24", results)
            self.assertIn("INFO: Operation returns: '0x05'", results)
            self.assertIn("INFO: DJGPP _doserrno:   '0x05'", results)
            self.assertIn("INFO: Extended Error:    '0x53'", results)
            self.assertIn("INFO: Error Class:       '0x0d'", results)
            self.assertIn("INFO: Suggested Action:  '0x04'", results)
            self.assertIn("INFO: Error Locus:       '0x01'", results)
            # MS-DOS 6.22 (FAT)
            # INFO: Int24 AX: 0x1c03
            # INFO: Int24 DI: 0x000c
            # INFO: Int24 BP: 0x0197
            # INFO: Int24 SI: 0x006b
            self.assertRegex(results, r"INFO: Int24 AX: 0x[0-9a-f]{2}03")  # Drive

        else:
            self.assertIn("INFO: secondary: operation got DENY", results)
            self.assertIn("INFO: Operation returns: '0x05'", results)
            self.assertIn("INFO: DJGPP _doserrno:   '0x05'", results)
            self.assertIn("INFO: Extended Error:    '0x20'", results)
            self.assertIn("INFO: Error Class:       '0x0a'", results)
            self.assertIn("INFO: Suggested Action:  '0x02'", results)
            self.assertIn("INFO: Error Locus:       '0x02'", results)

    elif secop == "setfattr":
        self.assertIn("INFO: secondary: operation got INT24", results)
        self.assertIn("INFO: Operation returns: '0x05'", results)
        self.assertIn("INFO: DJGPP _doserrno:   '0x05'", results)
        self.assertIn("INFO: Extended Error:    '0x53'", results)
        self.assertIn("INFO: Error Class:       '0x0d'", results)
        self.assertIn("INFO: Suggested Action:  '0x04'", results)
        self.assertIn("INFO: Error Locus:       '0x01'", results)
        # MS-DOS 6.22 (FAT)
        # INFO: Int24 AX: 0x1c03
        # INFO: Int24 DI: 0x000c
        # INFO: Int24 BP: 0x0197
        # INFO: Int24 SI: 0x006b
        self.assertRegex(results, r"INFO: Int24 AX: 0x[0-9a-f]{2}03")  # Drive

    else:
        raise ValueError(f"Bad 'secop' parameter '{secop}'")

    self.assertNotIn("FAIL:", results)


def ds3_share_open_open_error(self, fstype):
    run_share_test(self, fstype, secop="open", int24=False)


def ds3_share_open_open_int24(self, fstype):
    run_share_test(self, fstype, secop="open", int24=True)


def ds3_share_open_setfattrs_int24(self, fstype):
    run_share_test(self, fstype, secop="setfattr", int24=True)


SRC_C_LOCK = r"""\
#include <dos.h>
#include <dir.h>
#include <fcntl.h>
#include <io.h>
#include <process.h>
#include <share.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <dpmi.h>
#include <go32.h>

#define LOCK_OFS 0
#define LOCK_LEN 4

{SRC_C_COMMON}

// INT 21h, AX=5C00h (lock) or AX=5C01h (unlock), returns 0 or the DOS error
int dos_lock(int handle, int unlock, unsigned long ofs, unsigned long len)
{
  __dpmi_regs r;

  memset(&r, 0, sizeof(r));
  r.h.ah = 0x5c;
  r.h.al = unlock ? 1 : 0;
  r.x.bx = handle;
  r.x.cx = ofs >> 16;
  r.x.dx = ofs & 0xffff;
  r.x.si = len >> 16;
  r.x.di = len & 0xffff;
  __dpmi_int(0x21, &r);
  if (r.x.flags & 1)
    return r.x.ax;
  return 0;
}

int main(int argc, char *argv[]) {
  int handle;
  int ret;
  int primary = -1;
  unsigned short prismode, priomode;
  const char *op;

  if (argc < 5) {
    printf("FAIL: Missing arguments (primary|secondary) sharemode openmode (read|write|lock|unlock)\n");
    return -2;
  }
  if (strcmp(argv[1], "primary") == 0)
    primary = 1;
  if (strcmp(argv[1], "secondary") == 0)
    primary = 0;
  if (primary < 0) {
    printf("FAIL: Invalid argument (primary|secondary)\n");
    return -2;
  }

  prismode = sharemode(argv[2]);
  if (prismode == 0xff) {
    printf("FAIL: Invalid argument sharemode '%s'\n", argv[2]);
    return -2;
  }
  priomode = openmode(argv[3]);
  if (priomode == 0xff) {
    printf("FAIL: Invalid argument openmode '%s'\n", argv[3]);
    return -2;
  }
  op = argv[4];
  if (strcmp(op, "read") && strcmp(op, "write") &&
      strcmp(op, "lock") && strcmp(op, "unlock")) {
    printf("FAIL: Invalid argument operation '%s'\n", op);
    return -2;
  }

  // both processes open the file with the same, non conflicting, mode
  unsigned short mode = prismode | priomode;

  if (primary) {
    ret = _dos_open(FNAME, mode, &handle);
    if (ret != 0) {
      printf("FAIL:('%s', '%s')[primary denied]\n", argv[2], argv[3]);
      return -1;
    }
    printf("INFO: primary: file was opened with mode 0x%04x\n", mode);

    ret = dos_lock(handle, 0, LOCK_OFS, LOCK_LEN);
    if (ret != 0) {
      printf("FAIL: primary lock failed (0x%02x)\n", ret);
      _dos_close(handle);
      return -1;
    }
    printf("INFO: primary: region is locked\n");

    // Now start second copy, it works on the region we have locked
    spawnlp(P_WAIT, argv[0], argv[0], "secondary", argv[2], argv[3], argv[4], NULL);

    dos_lock(handle, 1, LOCK_OFS, LOCK_LEN);
    _dos_close(handle);

  } else { // secondary
    int rc;
    int mydoserrno = 0;
    struct DOSERROR error_info;
    char buf[LOCK_LEN] = "xxxx";
    unsigned actual;

    if ((rc = install_int24()) != 0) {
      printf("FAIL: Failed to install int24 handler (%d)\n", rc);
      return 1;
    }

    ret = _dos_open(FNAME, mode, &handle);
    if (ret != 0) {
      printf("FAIL: secondary open was denied (0x%02x)\n", ret);
      restore_int24();
      return -1;
    }

    // The operation touches the region the primary has locked
    if (strcmp(op, "read") == 0) {
      ret = _dos_read(handle, buf, LOCK_LEN, &actual);
      mydoserrno = _doserrno;
    } else if (strcmp(op, "write") == 0) {
      ret = _dos_write(handle, buf, LOCK_LEN, &actual);
      mydoserrno = _doserrno;
    } else if (strcmp(op, "lock") == 0) {
      ret = dos_lock(handle, 0, LOCK_OFS, LOCK_LEN);
      mydoserrno = ret;
    } else {
      ret = dos_lock(handle, 1, LOCK_OFS, LOCK_LEN);
      mydoserrno = ret;
    }

    if (ret == 0) {
      printf("FAIL: secondary %s was ALLOWED\n", op);
      ret = -1;
    } else {
      // Calls INT 21h, AX=5900h
      dosexterr(&error_info);

      printf("INFO: operation: %s\n", op);
      if (int24_received) {
        printf("INFO: secondary: operation got INT24\n");
        printf("INFO: Int24 AX: 0x%04x\n", int24_received_AX);
        printf("INFO: Int24 DI: 0x%04x\n", int24_received_DI);
        printf("INFO: Int24 BP: 0x%04x\n", int24_received_BP);
        printf("INFO: Int24 SI: 0x%04x\n", int24_received_SI);
      } else {
        printf("INFO: secondary: operation did not raise INT24\n");
      }
      printf("INFO: Operation returns: '0x%02x'\n", ret);
      printf("INFO: DJGPP _doserrno:   '0x%02x'\n", mydoserrno);
      printf("INFO: Extended Error:    '0x%02x'\n", error_info.exterror);
      printf("INFO: Error Class:       '0x%02x'\n", error_info.class);
      printf("INFO: Suggested Action:  '0x%02x'\n", error_info.action);
      printf("INFO: Error Locus:       '0x%02x'\n", error_info.locus);

      ret = 0;
    }
    _dos_close(handle);
    restore_int24();
  }

  return ret;
}
""".replace("{SRC_C_COMMON}", SRC_C_COMMON)


def ds3_share_lock_fail(self, fstype, op):

    testdir = self.mkworkdir('d')

    share = self.share_command(fstype)
    name = 'sharlock'
    # both processes use a mode that does not conflict, only the lock does
    args = f"primary SH_DENYNO RW {op}"

    self.mkfile("testit.bat", f"""\
set LFN=n
{share}
d:
c:\\{name} {args}
rem end
""", newline="\r\n")

    # assemble handler
    handler_S = self.workdir / 'handler.S'
    handler_S.write_text(SRC_ASM_HANDLER)

    # compile sources
    self.mkexe_with_djgpp(name, SRC_C_LOCK, extraargs=[f'{handler_S}',])

    self.mkfile("FOO.DAT", "some data", dname=testdir)

    if fstype == "MFS":
        config = CONF_MFS_D
    else:       # FAT
        config = CONF_FAT_D % self.mkimage("12", cwd=testdir)

    results = self.runDosemu("testit.bat", config=config)

    self.assertIn("INFO: primary: file was opened", results)
    self.assertIn("INFO: primary: region is locked", results)
    self.assertIn(f"INFO: operation: {op}", results)

    # Both processes use SH_DENYNO, so a lock violation is reported to the
    # caller (MS-DOS 6.22 FAT) and no critical error is generated
    self.assertIn("INFO: secondary: operation did not raise INT24", results)
    # Lock violation
    self.assertIn("INFO: Extended Error:    '0x21'", results)
    self.assertIn("INFO: Error Class:       '0x0a'", results)
    self.assertIn("INFO: Suggested Action:  '0x02'", results)
    if op in ("read", "write"):
        # lock violation is not a valid error for read/write
        self.assertIn("INFO: Operation returns: '0x05'", results)
        self.assertIn("INFO: Error Locus:       '0x01'", results)
    else:
        # lock/unlock return the lock violation directly
        self.assertIn("INFO: Operation returns: '0x21'", results)
        self.assertIn("INFO: Error Locus:       '0x02'", results)
    self.assertNotIn("FAIL:", results)
