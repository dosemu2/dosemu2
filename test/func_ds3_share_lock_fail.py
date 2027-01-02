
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

#ifndef INT24_RETRIES
#define INT24_RETRIES 0
#endif

.text
.global _int24_handler
_int24_handler:
    incw _int24_received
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
    cmpw $INT24_RETRIES, _int24_received
    ja 1f
    movb $1, %al
1:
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

// Calls INT 21h, AX=5900h, so must be done before any output as that sets the
// error locus on MS-DOS
void print_result(int ret, int mydoserrno)
{
  struct DOSERROR error_info;

  dosexterr(&error_info);

  if (int24_received) {
    printf("INFO: secondary: operation got INT24\n");
    printf("INFO: Int24 count: %d\n", int24_received);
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
}

// FCB and DTA are in the transfer buffer
#define FCB_OFS 0x000
#define DTA_OFS 0x100

// INT 21h, function fn with DS:DX -> FCB or DTA, returns AL
int dos_fcb(int fn, unsigned ofs)
{
  __dpmi_regs r;

  memset(&r, 0, sizeof(r));
  r.h.ah = fn;
  r.x.ds = __tb >> 4;
  r.x.dx = (__tb & 0xf) + ofs;
  __dpmi_int(0x21, &r);
  return r.h.al;
}

int dos_fcb_open(void)
{
  char fcb[37] = "\0" "FOO     DAT";

  dosmemput(fcb, sizeof(fcb), __tb + FCB_OFS);
  return dos_fcb(0x0f, FCB_OFS);
}

// Sequential read (0x14) or write (0x15) of the first record
int dos_fcb_rw(int fn, unsigned short len)
{
  dos_fcb(0x1a, DTA_OFS);
  dosmemput(&len, sizeof(len), __tb + FCB_OFS + 14);
  return dos_fcb(fn, FCB_OFS);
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
#include <sys/movedata.h>

{SRC_C_COMMON}

#ifdef ALLOCFREE
int alloc_free(void)
{
  __dpmi_regs r;

  memset(&r, 0, sizeof(r));
  r.h.ah = 0x48;
  r.x.bx = 1;
  __dpmi_int(0x21, &r);
  if (r.x.flags & 1)
    return -1;

  r.x.es = r.x.ax;
  r.h.ah = 0x49;
  __dpmi_int(0x21, &r);
  if (r.x.flags & 1)
    return -1;
  return 0;
}
#endif

int main(int argc, char *argv[]) {
  int handle;
  int ret;
  int primary = -1;
  unsigned short prismode, priomode, secsmode, secomode;

#ifdef OPENFILE
    printf("INFO: OPENFILE defined\n");
#elif SETFATTR
    printf("INFO: SETFATTR defined\n");
#elif FCBOPEN
    printf("INFO: FCBOPEN defined\n");
#else
#error None of OPENFILE, SETFATTR, FCBOPEN defined at compilation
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
      printf("FAIL:('%s', '%s', '%s', '%s')[primary denied]\n",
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
#elif SETFATTR
    ret = _dos_setfileattr(FNAME, _A_ARCH);
#else
    ret = dos_fcb_open();
#endif
    if (ret == 0) {
      printf("FAIL: secondary operation was ALLOWED\n");
      _dos_close(handle);
      ret = -1;
    } else {
      int mydoserrno = _doserrno;

#ifdef ALLOCFREE
      // The error path of a library call may do this, see DJGPP's _dos_read()
      if (alloc_free() != 0) {
        printf("FAIL: memory alloc / free failed\n");
        restore_int24();
        return -1;
      }
#endif
      print_result(ret, mydoserrno);

      ret = 0;
    }
    restore_int24();
  }

  return ret;
}
""".replace("{SRC_C_COMMON}", SRC_C_COMMON)


def check_int24(self, results, ah, retries):
    """The operation raised INT 24h on drive D: and the handler chose Fail,
    after asking for the given number of retries"""

    self.assertIn("INFO: secondary: operation got INT24", results)
    self.assertIn(f"INFO: Int24 count: {retries + 1}", results)
    # AH is what the handler is allowed to do and the kind of the operation,
    # AL is the drive, DI is the error code (general failure)
    self.assertIn(f"INFO: Int24 AX: 0x{ah:02x}03", results)
    self.assertRegex(results, r"INFO: Int24 DI: 0x[0-9a-f]{2}0c")
    self.assertIn("INFO: Extended Error:    '0x53'", results)
    self.assertIn("INFO: Error Class:       '0x0d'", results)
    self.assertIn("INFO: Suggested Action:  '0x04'", results)
    self.assertIn("INFO: Error Locus:       '0x01'", results)


def run_share_test(self, fstype, secop="open", int24=False, retries=0, allocfree=False):

    testdir = self.mkworkdir('d')

    share = self.share_command(fstype)

    if secop == "open":
        name = "sharopen"
        op = "-DOPENFILE"
    elif secop == "fcbopen":
        if int24 == False:
            raise ValueError("Invalid combination secop == 'fcbopen' and int24 == False")
        name = "sharfcbo"
        op = "-DFCBOPEN"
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
    extraargs = [op, f"-DINT24_RETRIES={retries}", f'{handler_S}',]
    if allocfree:
        extraargs.insert(0, "-DALLOCFREE")
    self.mkexe_with_djgpp(name, SRC_C_SHARE, extraargs=extraargs)

    self.mkfile("FOO.DAT", "some data", dname=testdir)

    if fstype == "MFS":
        config = CONF_MFS_D
    else:       # FAT
        config = CONF_FAT_D % self.mkimage("12", cwd=testdir)

    results = self.runDosemu("testit.bat", config=config)

    self.assertIn("INFO: primary: file was opened", results)

    if int24:
        # MS-DOS 6.22 (FAT)
        # INFO: Int24 AX: 0x1c03
        # INFO: Int24 DI: 0x000c
        # INFO: Int24 BP: 0x0197
        # INFO: Int24 SI: 0x006b
        check_int24(self, results, 0x1c, retries)
        if secop == "fcbopen":
            self.assertIn("INFO: Operation returns: '0xff'", results)
        else:
            self.assertIn("INFO: Operation returns: '0x05'", results)
            self.assertIn("INFO: DJGPP _doserrno:   '0x05'", results)
    else:
        self.assertIn("INFO: secondary: operation did not raise INT24", results)
        self.assertIn("INFO: Operation returns: '0x05'", results)
        self.assertIn("INFO: DJGPP _doserrno:   '0x05'", results)
        self.assertIn("INFO: Extended Error:    '0x20'", results)
        self.assertIn("INFO: Error Class:       '0x0a'", results)
        self.assertIn("INFO: Suggested Action:  '0x02'", results)
        if not allocfree:  # MS-DOS sets the locus on successful calls too
            self.assertIn("INFO: Error Locus:       '0x02'", results)

    self.assertNotIn("FAIL:", results)


def ds3_share_open_open_error(self, fstype):
    run_share_test(self, fstype, secop="open", int24=False)


def ds3_share_open_open_error_kept(self, fstype):
    run_share_test(self, fstype, secop="open", int24=False, allocfree=True)


def ds3_share_open_open_int24(self, fstype, retries=0):
    run_share_test(self, fstype, secop="open", int24=True, retries=retries)


def ds3_share_open_setfattrs_int24(self, fstype, retries=0):
    run_share_test(self, fstype, secop="setfattr", int24=True, retries=retries)


def ds3_share_open_fcb_open_int24(self, fstype, retries=0):
    run_share_test(self, fstype, secop="fcbopen", int24=True, retries=retries)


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
#include <sys/movedata.h>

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
    printf("FAIL: Missing arguments (primary|secondary) sharemode openmode (read|write|lock|unlock|fcbread|fcbwrite)\n");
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
      strcmp(op, "fcbread") && strcmp(op, "fcbwrite") &&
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
    int is_fcb = (strncmp(op, "fcb", 3) == 0);
    char buf[LOCK_LEN] = "xxxx";
    unsigned actual;

    if ((rc = install_int24()) != 0) {
      printf("FAIL: Failed to install int24 handler (%d)\n", rc);
      return 1;
    }

    if (is_fcb)
      ret = dos_fcb_open();
    else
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
    } else if (strcmp(op, "fcbread") == 0) {
      ret = dos_fcb_rw(0x14, LOCK_LEN);
    } else if (strcmp(op, "fcbwrite") == 0) {
      ret = dos_fcb_rw(0x15, LOCK_LEN);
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
      print_result(ret, mydoserrno);
      printf("INFO: operation: %s\n", op);

      ret = 0;
    }
    if (is_fcb)
      dos_fcb(0x10, FCB_OFS);
    else
      _dos_close(handle);
    restore_int24();
  }

  return ret;
}
""".replace("{SRC_C_COMMON}", SRC_C_COMMON)


def ds3_share_lock_fail(self, fstype, op, smode="SH_DENYNO", retries=0):

    testdir = self.mkworkdir('d')

    share = self.share_command(fstype)
    name = 'sharlock'
    # both processes use a mode that does not conflict, only the lock does
    args = f"primary {smode} RW {op}"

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
    self.mkexe_with_djgpp(name, SRC_C_LOCK, extraargs=[f"-DINT24_RETRIES={retries}", f'{handler_S}',])

    self.mkfile("FOO.DAT", "some data", dname=testdir)

    if fstype == "MFS":
        config = CONF_MFS_D
    else:       # FAT
        config = CONF_FAT_D % self.mkimage("12", cwd=testdir)

    results = self.runDosemu("testit.bat", config=config)

    self.assertIn("INFO: primary: file was opened", results)
    self.assertIn("INFO: primary: region is locked", results)
    self.assertIn(f"INFO: operation: {op}", results)

    self.assertNotIn("FAIL:", results)

    if smode == "SH_COMPAT" and op not in ("lock", "unlock"):
        # In compatibility mode, which includes FCBs, reads and writes of a
        # locked region raise a critical error (MS-DOS 6.22 FAT)
        check_int24(self, results, 0x1f if "write" in op else 0x1e, retries)
        ret = "0x01" if op.startswith("fcb") else "0x05"
        self.assertIn(f"INFO: Operation returns: '{ret}'", results)
        return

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
