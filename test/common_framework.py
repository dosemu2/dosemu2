import fcntl
import inspect
import pexpect
import pty
import signal
import struct
import termios
import string
import random
import re
import traceback
import unittest

from datetime import datetime, timezone
from functools import wraps
from hashlib import sha1
from os import (environ, rename, close, execve, kill, read, write,
                waitpid, _exit)
from os.path import exists, join
from pathlib import Path
from platform import system, machine, release
from ptyprocess import PtyProcessError
from select import select
from shutil import copy, rmtree, which
from subprocess import (Popen, call, check_call, check_output,
                        DEVNULL, STDOUT, TimeoutExpired, CalledProcessError)
from sys import argv, exit, stdout, stderr, version_info
from tarfile import open as topen
from time import monotonic, sleep
from unittest.util import strclass

__common_framework = True

BINSDIR = "test-binaries"
IMAGEDIR = "test-imagedir"
PASS = 0
SKIP = 1
KNOWNFAIL = 2
UNSUPPORTED = 3

IPROMPT = "Interactive Prompt!"

# hardcoded in mount helper
VFAT_FIMAGE = "/img/dosemu.img"
VFAT_HELPER = "/bin/dosemu_fat_mount.sh"
VFAT_MNTPNT = "/mnt/dosemu"

TAP_HELPER = "/bin/dosemu_tap_interface.sh"

# Get any test binaries we need
TEST_BINARY_HOST = "http://www.spheresystems.co.uk/test-binaries"
TEST_BINARIES = (
    'DR-DOS-7.01.tar',
    'FR-DOS-1.20.tar',
    'FR-DOS-1.30.tar',
    'MS-DOS-6.22.tar',
    'MS-DOS-7.00.tar',
    'MS-DOS-7.10.tar',
    'VARIOUS.tar',
    'TEST_CRYNWR.tar',
    'TEST_DISPKT.tar',
    'TEST_DOSLFN.tar',
    'TEST_DP83905.tar',
    'TEST_EMM286.tar',
    'TEST_JAPHETH.tar',
    'TEST_MSCLIENT.tar',
    'TEST_MTCP.tar',
    'TEST_PKTNDIS.tar',
    'TEST_R200.tar',
)

# Freedos 1.4 packages
TEST_FREEDOS_HOST = "https://www.ibiblio.org/pub/micro/pc-stuff/freedos/files/repositories/1.4"
TEST_FREEDOS_HOST = "http://www.spheresystems.co.uk/test-binaries/freedos/1.4"
TEST_FREEDOS_PKGS = (
    'base/mem.zip',
    'base/shsucdx.zip',
    'devel/dj_make.zip',
    'devel/nasm.zip',
    'devel/watcomc.zip',
    'devel/upx.zip',
)

DOSEMU_CONF_DEFAULT = """\
$_hdimage = "dXXXXs/c:hdtype1 +1"
$_floppy_a = ""
"""

RED = "\x1b[31m"
GREEN = "\x1b[32m"
YELLOW = "\x1b[33m"
LIGHT_BLUE = "\x1b[94m"
ORANGE = "\x1b[38;5;214m"  # requires 24 bit terminal support
RESET = "\x1b[0m"


def setup_vfat_mounted_image(self):
    if not exists(VFAT_HELPER):
        self.skipTest("mount helper not installed")

    call(["sudo", VFAT_HELPER, "umount"], stderr=DEVNULL)

    call(["sudo", VFAT_HELPER, "setup"], stderr=STDOUT)

    with open(VFAT_FIMAGE, "wb") as f:
        f.write(b'\x00' * 1474560)

    check_call(["mkfs", "-t", "vfat", VFAT_FIMAGE], stdout=DEVNULL, stderr=DEVNULL)

    try:
        check_call(["sudo", VFAT_HELPER, "mount"], stderr=STDOUT)
    except (CalledProcessError, TimeoutExpired):
        self.skipTest("mount helper ineffective")


def teardown_vfat_mounted_image(self):
    if not exists(VFAT_HELPER):
        self.skipTest("mount helper not installed")

    check_call(["sudo", VFAT_HELPER, "umount"], stderr=STDOUT)


def setup_tap_interface(self):
    if not exists(TAP_HELPER):
        self.skipTest("tap interface helper not installed")

    check_call(["sudo", TAP_HELPER, "setup"], stderr=STDOUT)


def teardown_tap_interface(self):
    if not exists(TAP_HELPER):
        self.skipTest("tap interface helper not installed")

    sleep(5)    # wait for any process to die before attempting teardown
    check_call(["sudo", TAP_HELPER, "teardown"], stderr=STDOUT)


def get_test_binaries():
    tbindir = Path('.').resolve() / BINSDIR

    if tbindir.is_symlink():
        tbindir = tbindir.resolve()
    if not tbindir.exists():
        tbindir.mkdir()

    for tfile in TEST_BINARIES:
        check_call([
            "wget",
            "--no-verbose",
            "-O", f"{tfile}",
            f"{TEST_BINARY_HOST}/{tfile}",
        ], stderr=STDOUT, cwd=tbindir)

    for zfile in TEST_FREEDOS_PKGS:
        zout = zfile.rpartition('/')[-1]
        check_call([
            "wget",
            "--no-verbose",
            "--inet4-only",
            "-O", f"{zout}",
            f"{TEST_FREEDOS_HOST}/{zfile}",
        ], stderr=STDOUT, cwd=tbindir)


def mark(attr_names):
    """
    Usage:
      @mark('attr')            -> sets attr = True
      @mark(['a', 'b'])       -> sets a = True and b = True
    """
    if isinstance(attr_names, str):
        names = (attr_names,)
    else:
        names = tuple(attr_names)

    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            return func(*args, **kwargs)
        for n in names:
            setattr(wrapper, n, True)
        return wrapper
    return decorator


def acceptFailure(func):
    """
    Docorator used to mark a test that may fail without stopping the test run
    """

    @wraps(func)
    def wrapper(self, *args, **kwargs):
        try:
            return func(self, *args, **kwargs)

        except self.failureException:
            if environ.get("NO_ACCEPTFAILURES", '0') == '1':
                raise
            self.skipTest("ACCEPTEDFAIL\n")
    return wrapper


class PtyConversation(object):
    """The master side of a pty, for runDosemuRaw()'s `interact`.

    Everything read here also reaches what runDosemuRaw() hands back, so a
    test can type, wait for the answer, and still be given the whole
    stream afterwards.  `ready` is False when the run never printed the
    marker that was waited for.  `captured` is the stream as it stands
    while the program is still running, for a test that wants the page
    without dosemu2's teardown on the end of it.
    """

    def __init__(self, fd, sink, ready=True, so_far=None):
        self.fd = fd
        self.ready = ready
        self._sink = sink
        self._so_far = so_far if so_far is not None else (lambda: b"")

    @property
    def captured(self):
        """Everything the run has written so far.

        Taken while the program is still up, so what dosemu2 writes on
        the way out is not part of it; a test that reads the screen by
        row wants the page as the program left it.
        """
        return self._so_far()

    def write(self, data):
        write(self.fd, data)

    def read(self, quiet=0.05):
        """Whatever has arrived, up to `quiet` seconds of silence."""
        got = b""
        while True:
            if not select([self.fd], [], [], quiet)[0]:
                return got
            try:
                d = read(self.fd, 65536)
            except OSError:
                return got
            if not d:
                return got
            got += d
            self._sink(d)

    def expect(self, marker, timeout=5):
        """Read until `marker` turns up; what was read, or None."""
        deadline = monotonic() + timeout
        got = b""
        while True:
            got += self.read(0.1)
            if marker in got:
                return got
            if monotonic() >= deadline:
                return None


class BaseTestCase(object):

    attrs = set()
    use_cpu = None
    use_testcasename = None

    @staticmethod
    def mkstring(length):
        return ''.join(random.choice(string.hexdigits) for x in range(length))

    @staticmethod
    def utcnow():
        return datetime.now(timezone.utc)

    @classmethod
    def setUpClass(cls):
        cls.topdir = Path('.').resolve()

        # Get the directory of the current script
        cls.scrdir = Path(__file__).resolve().parent

        idir = cls.topdir / IMAGEDIR
        if idir.is_symlink():
            target = idir.resolve()
            if target.name != idir.name:
                raise ValueError("Imagedir link target name '%s' != '%s'" % (target.name, idir.name))
            cls.imagedir = target
        else:
            cls.imagedir = idir
        if not cls.imagedir.exists():
            cls.imagedir.mkdir()
        if not cls.imagedir.is_dir():
            raise ValueError("Imagedir must be non-existent, a directory or a link to a directory '%s'" % str(cls.imagedir))

        cls.cmddir = Path(environ.get("TEST_CMDDIR", cls.topdir / "src" / "bindist"))
        cls.dosemu = Path(environ.get("TEST_DOSEMU", cls.topdir / "bin" / "dosemu"))
        cls.dosdebug = Path(environ.get("TEST_DOSDEBUG", cls.dosemu.parent / "dosdebug"))

        # Check if the user wants to override the usual command.com and if so make sure it exists
        cls.commandcom = environ.get("COPY_COMMAND_COM")
        if cls.commandcom:
            f = Path(cls.commandcom)
            if not f.is_file():
                raise ValueError(f"COPY_COMMAND_COM set but is not a file '{cls.commandcom}'")

        cls.version = "BaseTestCase default"
        cls.prettyname = "NoPrettyNameSet"
        cls.tarfile = None
        cls.files = [(None, None)]
        cls.actions = {}
        cls.systype = None
        cls.bootblocks = [(None, None)]
        cls.images = [(None, None)]
        cls.autoexec = None
        cls.confsys = None

        cls.logfiles = {}
        cls.msg = None
        cls.have_kvm = False
        cls.have_vm86 = False

    @classmethod
    def setUpClassPost(cls):
        if cls.tarfile is None:
            cls.tarfile = cls.prettyname + ".tar"

        if cls.tarfile != "":
            if cls.tarfile not in TEST_BINARIES:
                exit("\nUpdate tuple TEST_BINARIES for '%s'\n" % cls.prettyname)
            if not exists(join(BINSDIR, cls.tarfile)):
                exit("\nMissing test binary file, please run again with argument --get-test-binaries\n")

        if system() == 'Linux':
            if machine() == 'i686':
                cls.have_vm86 = True

            if cls.use_cpu == 'emu':
                print(" \nUsing Emulation", file=stderr, flush=True)
                return

            if cls.use_cpu == 'vm86':
                if not cls.have_vm86:
                    print(" \nUsing VM86", file=stderr, flush=True)
                    raise unittest.SkipTest("VM86 not available: 32bit x86 only")
                print(" \nUsing VM86 32bit x86", file=stderr, flush=True)
                return

            reason = ""
            try:
                with open("/dev/kvm", "r+b"):
                    major, minor = release().split('.')[0:2]
                    if not (major == '6' and minor in ['11', '12', '13']):
                        if environ.get("NO_KVM", '0') == '1':
                            reason = "NO_KVM=1"
                        else:
                            cls.have_kvm = True
                    else:
                        reason = "Blacklisted kernel [6.11 - 6.13]"

            except FileNotFoundError:
                reason = "Device file /dev/kvm does not exist"
            except PermissionError:
                reason = "Permissions wrong on /dev/kvm"

            if cls.use_cpu == 'kvm':
                if not cls.have_kvm:
                    print(" \nUsing KVM", file=stderr, flush=True)
                    raise unittest.SkipTest("KVM not available: %s" % reason)
                print(" \nUsing KVM", file=stderr, flush=True)
                return

            # No use_cpu specified, use whatever
            if cls.have_kvm:
                print(" \nUsable KVM found", file=stderr, flush=True)
            else:
                print(" \nUsable KVM not found, falling back to emulation: %s" % reason , file=stderr, flush=True)

    @classmethod
    def tearDownClass(cls):
        pass

    @classmethod
    def getTests(cls):
        funcs = inspect.getmembers(cls, predicate=inspect.isfunction)
        return [t for t in funcs if t[0].startswith('test')]

    @classmethod
    def getTestsDefinedIn(cls):
        parent = []
        us = []

        funcs = cls.getTests()
        for f in funcs:
            if f[0] in cls.__dict__:
                us += [f,]
            else:
                parent += [f,]

        return (parent, us)

    @classmethod
    def getTestnames(cls):
        funcs = cls.getTests()
        return [cls.__name__ + '.' + t[0] for t in funcs]

    @classmethod
    def getTestnames_with_attr(cls, attr):
        funcs = cls.getTests()
        return [cls.__name__ + '.' + t[0] for t in funcs if hasattr(t[1], attr)]

    def setUp(self):
        # Process and skip actions
        if not environ.get("NO_ACTIONS", '0') == '1':
            for key, value in self.actions.items():
                if re.match(key, self._testMethodName):
                    if value == SKIP:
                        self.skipTest("")
                    elif value == KNOWNFAIL and not environ.get("NO_KNOWNFAILURES", '0') == '1':
                        self.skipTest("known failure")
                    elif value == UNSUPPORTED:
                        self.skipTest("unsupported")

        for p in self.imagedir.iterdir():
            if p.is_dir():
                rmtree(str(p), ignore_errors=True)
            else:
                p.unlink()

        self.workdir = self.imagedir / "dXXXXs" / "c"
        self.workdir.mkdir(parents=True)

        # Extract the boot files
        if self.tarfile != "":
            self.unTarOrSkip(self.tarfile, self.files)

        # If we have a COMMAND_COM override, copy it into place
        if self.commandcom:
            copy(self.commandcom, self.workdir / "command.com")

        # Link back to std dosemu commands and scripts
        p = self.workdir / "dosemu"
        if environ.get("TEST_CMDDIR"):
            p.symlink_to(self.cmddir / "dosemu")
        else:
            p.symlink_to(self.topdir / "commands" / "dosemu")

        # Create startup files
        self.setUpDosAutoexec()
        self.setUpDosConfig()
        self.setUpDosVersion()

        # Tag the end of autoexec.bat for runDosemu()
        if self.autoexec is not None:
            self.mkfile(self.autoexec, "\r\n@echo " + IPROMPT + "\r\n", mode="a")

    def setUpDosAutoexec(self):
        # Use the standard shipped autoexec
        if self.autoexec is not None:
            copy(self.cmddir / self.autoexec, self.workdir)

    def setUpDosConfig(self):
        # Use the standard shipped config
        if self.confsys is not None:
            copy(self.cmddir / self.confsys, self.workdir)

    def setUpDosVersion(self):
        # FreeCom / Comcom32 compatible
        self.mkfile("version.bat", "ver /r\r\nrem end\r\n")

    def tearDown(self):
        pass

    def shortDescription(self):
        doc = super(BaseTestCase, self).shortDescription()
        name = environ.get("USE_TESTCASENAME")
        if not name and self.use_testcasename:
            name = self.use_testcasename
        if not name:
            name = self.prettyname
        return f"Test {name:<11} {doc}"

    def setMessage(self, msg):
        self.msg = msg

    def id(self):
        import __main__ as main
        pname = Path(main.__file__).stem
        myid = super(BaseTestCase, self).id().split('.')[-2:]
        return '%s.%s.%s' % (pname, *myid)

    def boot_log(self):
        return self.logfiles['log'][0].read_text()

# helpers

    def mkcom_with_ia16(self, fname, content, dname=None, extraargs=None):
        if dname is None:
            p = self.workdir
        else:
            p = Path(dname).resolve()
        basename = str(p / fname)

        with open(basename + ".c", "w") as f:
            f.write(content)
        args = ["ia16-elf-gcc", "-mcmodel=tiny",
                "-o", basename + ".com", basename + ".c", "-li86"]
        if extraargs:
            args += extraargs
        check_call(args)

    def mkexe_with_djgpp(self, fname, content, dname=None, extraargs=None):
        if dname is None:
            p = self.workdir
        else:
            p = Path(dname).resolve()
        basename = str(p / fname)

        with open(basename + ".c", "w") as f:
            f.write(content)
        args = ["i586-pc-msdosdjgpp-gcc",
                "-o", basename + ".exe", basename + ".c"]
        if extraargs:
            args += extraargs
        check_call(args)

    def mkcom_with_nasm(self, fname, content, dname=None):
        if dname is None:
            p = self.workdir
        else:
            p = Path(dname).resolve()
        basename = p / fname

        sfile = basename.with_suffix('.asm')
        sfile.write_text(content)
        ofile = basename.with_suffix('.com')
        check_call(["nasm", "-f", "bin", "-o", str(ofile), str(sfile)])

    def mkexe_with_watcom(self, fname, content, dname=None, extraargs=None):
        if dname is None:
            p = self.workdir
        else:
            p = Path(dname).resolve()
        basename = p / fname

        sfile = basename.with_suffix('.c')
        sfile.write_text(content)

        if not which('wcl'):
            raise unittest.SkipTest("watcom not on PATH")

        watcom = environ.get("WATCOM", '0')
        if watcom == '0':
            raise ValueError('WATCOM variable not set')
        environ['INCLUDE'] = f'{watcom}/h'

        args = ["wcl", "-zq", "-bt=dos", "-fpi87", f"-fe={basename}.exe", f"-fm={basename}.map", sfile]
        if extraargs:
            args += extraargs
        check_call(args)

    def mkbat_testit(self, name):
        self.mkfile("testit.bat", f"c:\\{name}\nrem end\n", newline="\r\n")

    def mkfile(self, fname, content, dname=None, mode="w", newline=None):
        if dname is None:
            p = self.workdir / fname
        else:
            p = Path(dname).resolve() / fname

        with p.open(mode=mode, newline=newline) as f:
            f.write(content)

    def mkworkdir(self, name, dname=None):
        if dname is None:
            testdir = self.workdir.with_name(name)
        else:
            testdir = Path(dname).resolve() / name
        if testdir.is_dir():
            rmtree(testdir)
        elif testdir.exists():
            testdir.unlink()
        testdir.mkdir()
        return testdir

    def unTarOrSkip(self, tname, files):
        tfile = self.topdir / BINSDIR / tname

        try:
            with topen(tfile) as tar:
                for f in files:
                    try:
                        if version_info >= (3, 12):
                            tar.extract(f[0], path=self.workdir, filter='data')
                        else:
                            tar.extract(f[0], path=self.workdir)
                        with open(self.workdir / f[0], "rb") as g:
                            s1 = sha1(g.read()).hexdigest()
                            self.assertEqual(
                                f[1],
                                s1, "Sha1sum mismatch file (%s), %s != %s" %
                                (f[0], f[1], s1)
                            )
                    except KeyError:
                        self.skipTest("File (%s) not found in archive" % f[0])
        except IOError:
            self.skipTest("Archive not found or unreadable(%s)" % tfile)

    def unTarBootBlockOrSkip(self, name, mv=False):
        bootblock = [x for x in self.bootblocks if re.match(name, x[0])]
        if not len(bootblock) == 1:
            self.skipTest("Boot block signature not available")

        self.unTarOrSkip(self.tarfile, bootblock)

        if mv:
            rename(self.workdir / bootblock[0][0], self.workdir / "boot.blk")

    def unTarImageOrSkip(self, name):
        image = [x for x in self.images if name == x[0]]
        if not len(image) == 1:
            self.skipTest("Image signature not available")

        self.unTarOrSkip(self.tarfile, image)
        rename(self.workdir / name, self.imagedir / name)

    def mkimage(self, fat, files=None, bootblk=False, cwd=None):
        if fat == "12":
            tnum = "306"
            hnum = "4"
            regx = "3.."
        elif fat == "16":
            tnum = "615"
            hnum = "4"
            regx = "6.."
        else:       # 16B
            tnum = "900"
            hnum = "15"
            regx = "[89].."

        if bootblk:
            blkname = "boot-%s-%s-17.blk" % (regx, hnum)
            self.unTarBootBlockOrSkip(blkname, True)
            blkarg = ["-b", "boot.blk"]
        else:
            blkarg = []

        if cwd is None:
            cwd = self.workdir

        if files is None:
            xfiles = [x.name for x in cwd.iterdir()]
        else:
            xfiles = [x[0] for x in files]

        name = "fat%s.img" % fat

        # mkfatimage [-b bsectfile] [{-t tracks | -k Kbytes}]
        #            [-l volume-label] [-f outfile] [-p ] [file...]
        result = Popen(
            [str(self.dosemu.parent / "mkfatimage16"),
                "-t", tnum,
                "-h", hnum,
                "-f", str(self.imagedir / name),
                "-p"
            ] + blkarg + xfiles,
            cwd=cwd
        )
        result.wait()

        return name

    def mkimage_vbr(self, fat, label=None, lfn=False, cwd=None):
        if fat == "12":
            bcount = 306 * 4 * 17   # type 1
        elif fat == "16":
            bcount = 615 * 4 * 17   # type 2
        elif fat == "16b":
            bcount = 900 * 15 * 17  # type 9
        elif fat == "32":
            bcount = 1048576        # 1 GiB
        else:
            raise ValueError("Invalid arg '%s'" % fat)

        img = self.imagedir / f"fat{fat}.img"

        # mkfs.fat [OPTIONS] DEVICE [BLOCK-COUNT]
        check_call(
            ["mkfs",
                "-t", ("fat", "vfat")[lfn],
                "-C",
                "-F", fat[0:2],
                f"{img}",
                str(bcount)],
            stdout=DEVNULL, stderr=DEVNULL)

        # mlabel both writes to the BPB and creates a volume 'file' in the root
        if label:
            check_call(["mlabel", "-i", f"{img}", "-n", f"::{label}"])

        if cwd is None:
            cwd = self.workdir

        # mcopy -i ../fat32.img -s -v * ::/
        srcs = [str(f) for f in cwd.glob('*')]
        if srcs:   # copy files
            args = ["mcopy", "-i", f"{img}", "-s"] + srcs + ["::/",]
            check_call(args, cwd=cwd, stdout=DEVNULL, stderr=DEVNULL)

        return img

    def patch(self, fname, changes, cwd=None):
        if cwd is None:
            cwd = self.workdir

        with open(cwd / fname, "r+b") as f:
            for c in changes:
                if len(c[1]) != len(c[2]):
                    raise ValueError("Old and new lengths differ")

                f.seek(c[0])
                old = f.read(len(c[1]))
                if old != c[1]:
                    raise ValueError("Old sequence not found")

                f.seek(c[0])
                f.write(c[2])

    def share_command(self, fstype):
        if fstype.startswith("MFS"):
            return "rem SHARE not required for MFS"

        if "FDPP kernel" in self.version:
            return "rem Internal SHARE"
        elif "MS-DOS 7.1" in self.version:
            self.fail("MS-DOS 7.1 doesn't support SHARE in real mode")
        else:
            return r"c:\share"

    def runDosemu(self, cmd, opts=None, outfile=None, config=DOSEMU_CONF_DEFAULT, timeout=None, env=None,
                    eofisok=False, interactions=[], xargs=None):
        default_timeout = int(environ.get("DEFAULT_TIMEOUT", '15'))
        if timeout is None:
            timeout = default_timeout
        else:
            timeout += default_timeout

        # Note: if debugging is turned on then times increase 10x
        dbin = str(self.dosemu)
        args = ["-f", str(self.imagedir / "dosemu.conf"),
                "-n",
                "-q",
                "-o", str(self.topdir / self.logfiles['log'][0]),
                "-td",
                #    "-Da",
                "--Fimagedir", str(self.imagedir)]
        if environ.get("NO_KVM", '0') == '1' or self.use_cpu == 'emu':
            args.extend(["-z", "0"])

        if opts is not None:
            args.extend(["-I", opts])

        if xargs is not None:
            args.extend(xargs)

        self.mkfile("dosemu.conf", config, dname=self.imagedir)

        if environ.get("NO_TESTRUN", '0') == '1':
            print(f'\n\nNO_TESTRUN=1, command line to run test is\n{dbin} {" ".join(args)}\n')
            _exit(0)  # Don't let unittest handle it, just exit

        localenv = environ.copy()
        if env:
            localenv.update(env)
        child = pexpect.spawn(dbin, args, env=localenv)

        # Tweak the pty to eliminate double CRs
        fd = child.fileno()
        attrs = termios.tcgetattr(fd)
        attrs[1] &= ~termios.ONLCR
        # attrs[1] |= termios.OCRNL     # turns any CRs left into NL - horrible
        termios.tcsetattr(fd, termios.TCSANOW, attrs)

        ret = ''
        with open(self.logfiles['xpt'][0], "wb") as fout:
            child.logfile = fout
            child.setecho(False)

            # Bare pexpect exceptions don't have any context only a massive string
            # with conflicting info, so let's augment the exception if we catch it.
            def myexpect(child, pattern, timeout):
                try:
                    return child.expect(pattern, timeout=timeout)
                except pexpect.TIMEOUT as e:
                    e.my = {"pattern": pattern, "timeout": timeout}
                    raise
                except pexpect.EOF as e:
                    # Use child.before to see if any output was captured
                    e.my = {"pattern": pattern}
                    raise

            try:
                prompt = r'(system -e|unix -e|' + IPROMPT + ')'
                myexpect(child, [prompt + '[\r\n]*'], timeout=(default_timeout + 25))
                myexpect(child, ['>[\r\n]*', pexpect.TIMEOUT], timeout=1)
                child.send(cmd + '\n')
                for resp in interactions:
                    myexpect(child, resp[0])
                    child.send(resp[1])
                    if outfile is None:
                        ret += child.before.decode('cp437', 'replace')
                trms = ['rem end',]
                if eofisok:
                    trms += [pexpect.EOF,]
                myexpect(child, trms, timeout=timeout)
            except pexpect.TIMEOUT as e:
                ret = f"Timeout: {e.my['timeout']} seconds waiting for {e.my['pattern']}\n"
                if '(gdb) Attaching to program' in self.boot_log():
                    sleep(60)
                    self.shouldStop = True
            except pexpect.EOF as e:
                ret = f"EndOfFile: waiting for {e.my['pattern']}\n"
            finally:
                if outfile is None:
                    ret += child.before.decode('cp437', 'replace')
                else:
                    ret += outfile.read_text()

        try:
            child.close(force=True)
        except PtyProcessError:
            pass

        self.assertNotIn('Timeout:', ret)
        return ret

    def runDosemuRaw(self, xargs, config=DOSEMU_CONF_DEFAULT, rows=25, cols=80,
                     until=None, settle=1, timeout=None, env=None,
                     interact=None):
        """Run dosemu2 under a pty and hand back every byte it wrote.

        For tests that are about what reaches the terminal rather than
        about what DOS did.  Unlike runDosemu() nothing is added to the
        command line: `xargs` is passed verbatim, so the test chooses -t
        or -td itself, and the pty is left with the settings dosemu2
        found, because ONLCR and friends are part of what is measured.

        The window size is set before the first output: the terminal
        backend renders differently, and says so, with fewer than 25
        lines.

        `until` is what says the run is done: a marker to wait for in
        the output, usually printed by the DOS program, or a callable
        handed what has arrived so far, for a program whose only sign of
        life is a file it writes.  The run is then given `settle`
        seconds and ended with SIGTERM, so that whatever the backend
        writes on the way out is captured too.  It returning False means
        the marker never came, which a test that types at the program
        wants to know before it starts typing.

        `interact` is called with a PtyConversation once the marker has
        been seen, for a test that has to type at the running DOS
        program.  A test must read while it types: the pty is a pipe, and
        dosemu2 stops on a full one.
        """
        default_timeout = int(environ.get("DEFAULT_TIMEOUT", '15'))
        if timeout is None:
            timeout = default_timeout

        self.mkfile("dosemu.conf", config, dname=self.imagedir)
        logfile = self.topdir / self.logfiles['log'][0]
        args = [str(self.dosemu)] + list(xargs) + [
                "--Fimagedir", str(self.imagedir),
                "-f", str(self.imagedir / "dosemu.conf"),
                "-n",
                "-q",
                "-o", str(logfile)]
        if environ.get("NO_KVM", '0') == '1' or self.use_cpu == 'emu':
            args.extend(["-z", "0"])

        if environ.get("NO_TESTRUN", '0') == '1':
            print(f'\n\nNO_TESTRUN=1, command line to run test is\n{" ".join(args)}\n')
            _exit(0)  # Don't let unittest handle it, just exit

        pid, fd = pty.fork()
        if pid == 0:
            e = dict(environ)
            if env:
                e.update(env)
            try:
                execve(args[0], args, e)
            finally:
                _exit(127)

        # before the first output: the backend looks at the size
        fcntl.ioctl(fd, termios.TIOCSWINSZ,
                    struct.pack("HHHH", rows, cols, 0, 0))

        out = b""
        deadline = monotonic() + timeout

        done = until if callable(until) else lambda o: until in o

        def drain(until_time):
            nonlocal out
            while monotonic() < until_time:
                r, _, _ = select([fd], [], [], 0.3)
                if r:
                    try:
                        d = read(fd, 65536)
                    except OSError:
                        return False
                    if not d:
                        return False
                    out += d
                # a predicate is asked again even when nothing arrived: a
                # program that only writes a file writes nothing here.  A
                # marker is only looked for when bytes came, as before, so
                # that the drain after SIGTERM still waits for them
                if until is not None and (r or callable(until)) and done(out):
                    return True
            return until is None

        try:
            ready = drain(deadline)
            sleep(settle)
            if interact is not None:
                def sink(d):
                    nonlocal out
                    out += d
                interact(PtyConversation(fd, sink, ready, lambda: out))
            kill(pid, signal.SIGTERM)
            drain(monotonic() + 10)
        finally:
            try:
                kill(pid, signal.SIGKILL)
                waitpid(pid, 0)
            except OSError:
                pass
            close(fd)

        self.logfiles['xpt'][1] = "output.log"
        self.logfiles['xpt'][0].write_bytes(out)
        return out

    def runDosemuCmdline(self, xargs, cwd=None, config=DOSEMU_CONF_DEFAULT, timeout=None, env=None):
        default_timeout = int(environ.get("DEFAULT_TIMEOUT", '15'))
        if timeout is None:
            timeout = default_timeout
        else:
            timeout += default_timeout

        args = [str(self.dosemu),
                "--Fimagedir", str(self.imagedir),
                "-f", str(self.imagedir / "dosemu.conf"),
                "-n",
                "-q",
                "-o", str(self.topdir / self.logfiles['log'][0]),
                "-td",
                "-ks"]
        if environ.get("NO_KVM", '0') == '1' or self.use_cpu == 'emu':
            args.extend(["-z", "0"])
        args.extend(xargs)

        self.mkfile("dosemu.conf", config, dname=self.imagedir)

        if environ.get("NO_TESTRUN", '0') == '1':
            print(f'\n\nNO_TESTRUN=1, command line to run test is\n{" ".join(args)}\n')
            _exit(0)  # Don't let unittest handle it, just exit

        self.logfiles['xpt'][1] = "output.log"
        ret = 'No output'
        try:
            localenv = environ.copy()
            if env:
                localenv.update(env)
            ret = check_output(args, env=localenv, cwd=cwd, timeout=timeout, stderr=STDOUT).decode(
                'ASCII', errors='backslashreplace')
        except CalledProcessError as e:
            ret = 'NonZeroReturn:%d\n' % e.returncode
            if e.output is not None:
                ret += e.output.decode('ASCII', errors='backslashreplace')
        except TimeoutExpired as e:
            ret = 'Timeout:%d seconds\n' % timeout
            if e.output is not None:
                ret += e.output.decode('ASCII', errors='backslashreplace')
            # Now wait for any further logging from dosemu as hopefully it's
            # dying.
            sleep(5)
        finally:
            self.logfiles['xpt'][0].write_text(ret)

        self.assertNotIn('Timeout:', ret)
        return ret

##### Some additional asserts that can be useful

    class _RegexSearchContext(object):
        def __init__(self, test_case, pattern, string, msg=None):
            self.test_case = test_case
            self.pattern = pattern
            self.string = string
            self.msg = msg

        def __enter__(self):
            match = re.search(self.pattern, self.string)
            if match is None:
                err_msg = "Regex search failed to find a match.\nPattern: %s\nString:  %s" % (self.pattern, self.string)
                if self.msg:
                    err_msg = "%s\n%s" % (self.msg, err_msg)
                raise self.test_case.failureException(err_msg)
            return match

        def __exit__(self, exc_type, exc_val, exc_tb):
            return False

    def assertRegexSearch(self, pattern, string, msg=None):
        """
        Use as:

        with self.assertRegexSearch(pattern, results) as m:
            self.assertEqual(m.group(1), "1234")
        """
        return self._RegexSearchContext(self, pattern, string, msg)


    def assertFilesEqual(self, reffile, dosfile):
        """Compare DOS output to reference file"""

        # See if the reference file exists and generate test ERROR if not
        reffile.read_text()

        if not dosfile.exists():
            self.fail("DOS output does not exist")

        # Note difflib can't cope with the size/number of diffs, use an external tool
        try:
            diff = check_output(['diff', '-urN', '--strip-trailing-cr', reffile, dosfile])
        except CalledProcessError as e:
            diff = e.stdout.decode("cp437")

            self.logfiles['dif'] = [self.topdir / f'{self.id()}.dif', "output.dif"]
            self.logfiles['dif'][0].write_text(diff)

            lines = diff.splitlines()
            if len(lines) > 20:
                lines = lines[:20]
                lines.extend(['', 'Display truncated for brevity, check differences file'])

            msg = "DOS output did not match reference file\n%s\n" % '\n'.join(lines)
            raise self.failureException(msg) from None

    regexDosSfnDir = (
        # 2019-06-27 11:29 <DIR>         DOSEMU
        # DOSEMU               <DIR>  06-27-19  5:33p
        # TESTB        <DIR>     8-17-20  2:03p
        # TESTB          <DIR>        04-05-26  18:59
        r"\d{4}-\d{2}-\d{2}\s\d{2}:\d{2}\s<DIR>\s+%s"
        r"|"
        r"%s\s+<DIR>\s+\d{1,2}-\d{1,2}-\d{2}\s+\d+:\d+[AaPp]"
        r"|"
        r"%s\s+<DIR>\s+\d{2}-\d{2}-\d{2}\s+\d{1,2}:\d{2}")

    def assertIsDosSfnDir(self, name, results, msg=None):
        self.assertRegex(results.upper(), self.regexDosSfnDir % ((name.upper(),) * 3), msg)

    def assertIsNotDosSfnDir(self, name, results, msg=None):
        self.assertNotRegex(results.upper(), self.regexDosSfnDir % ((name.upper(),) * 3), msg)

    regexDosSfnFile = (
        # 2026-04-05 23:44             7 TESTB.BAL
        # TESTB    BAL             7  04-05-26 11:44p
        # TESTB    BAL        7  4-05-26 11:44p
        # TESTB    BAL             7  04-05-26  23:44
        r"\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}\s+\d+\s+%s.%s"
        r"|"
        r"%s\s+%s\s+\d+\s+\d{1,2}-\d{1,2}-\d{2}\s+\d+:\d+[AaPp]"
        r"|"
        r"%s\s+%s\s+\d+\s+\d{2}-\d{2}-\d{2}\s+\d{1,2}:\d{2}")

    def assertIsDosSfnFile(self, _name, results, msg=None):
        name = _name.upper().split('.')
        self.assertRegex(results.upper(), self.regexDosSfnFile % tuple(name * 3), msg)

    def assertIsNotDosSfnFile(self, _name, results, msg=None):
        name = _name.upper().split('.')
        self.assertNotRegex(results.upper(), self.regexDosSfnFile % tuple(name * 3), msg)

    def test_0_basic_boot(self):
        """Basic boot test"""
        # Since test names are processed alphabetically this test should
        # get to run first, and if we fail then even if failfast is disabled
        # we will still terminate the test run.
        self.shouldStop = True

        results = self.runDosemu("version.bat")

        self.assertNotIn('NonZeroReturn', results)
        self.assertIn(self.version, results)


# How long a video probe is given, and the `name=hex` pairs it reports.
VIDEO_RUN_TIMEOUT = 60
VIDEO_FIELDS = re.compile(r"(\w+)=([0-9a-f]+)")


class VideoProbeTestCase(BaseTestCase):
    """What a test of the screen itself needs, which DOS cannot give it.

    What dosemu2 puts on a screen cannot be asked of a DOS program running
    on top of a DOS distribution: a graphics mode, the video aperture and
    the VGA BIOS all want the test to be the only thing talking to the
    screen.  A case here therefore assembles a program of its own and has
    dosemu2 boot it as the command interpreter, so there is no DOS to
    unpack and nothing else running.  The backend is SDL, asked for its
    dummy driver: a real aperture and real mode changes, with no display
    anywhere near the machine the test runs on.

    This is not a test case itself.  It carries the scaffolding every such
    case repeats -- no distribution, no boot test, one cached run per case
    whose logs each test of that case is handed back -- so that a case is
    its own probe and its own assertions and nothing else.
    """

    attrs = {'video'}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # There is no DOS distribution to unpack: the probe is the whole
        # DOS side of the test
        cls.tarfile = ""
        cls.report = None
        cls.raw = None
        cls.bootlog = ""

    # ... and so nothing here can boot one
    test_0_basic_boot = None

    def relog(self):
        """Give a test that took the cached run the logs of that run.

        The framework shows each test its own dosemu and output logs when
        it fails, and names them after the test that is running, so a test
        that did not run dosemu2 itself has to be handed them.
        """
        self.logfiles['xpt'][1] = "output.log"
        self.logfiles['xpt'][0].write_bytes(self.__class__.raw or b"")
        self.logfiles['log'][0].write_text(self.__class__.bootlog)

    def runProbe(self, source, config=DOSEMU_CONF_DEFAULT, until=None,
                 timeout=VIDEO_RUN_TIMEOUT, env=None, interact=None,
                 args=()):
        """Assemble `source`, boot it as command.com and hand back the pty.

        `until` says when the run is done; it is usually a predicate that
        looks at the file the probe writes, because a probe that paints on
        a screen nobody reads has nothing else to say.  A probe that stays
        put once it is finished, rather than exiting, keeps dosemu2 from
        starting it a second time over the screen the test is about.

        `interact` is handed on to runDosemuRaw(), for a case that has to
        look at the screen while the probe is still up.  `args` go on
        the command line after -S, for a case that wants more of the log.
        """
        self.mkcom_with_nasm("command", source)

        home = self.imagedir / "home"
        if not home.is_dir():
            home.mkdir()

        e = {
            "HOME": str(home),
            # dosemu2 takes its command interpreter from here
            "DOSEMU2_COMCOM_DIR": str(self.workdir),
            # a backend with a video aperture, and the one driver of it
            # that needs no display
            "SDL_VIDEODRIVER": "dummy",
            "DISPLAY": "",
        }
        if env:
            e.update(env)

        raw = self.runDosemuRaw(("-S",) + tuple(args), config=config,
                                until=until, timeout=timeout, env=e,
                                interact=interact)
        self.__class__.raw = raw
        self.__class__.bootlog = self.boot_log()
        self.relog()

        if "initializing SDL plugin" not in self.__class__.bootlog:
            self.skipTest("this build has no SDL plugin")
        return raw

    @staticmethod
    def stopProcess(proc):
        """SIGTERM, and SIGKILL if that was not enough."""
        if proc is None or proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
            proc.wait()

    def startXvfb(self, fbdir, screen="800x600x24"):
        """An X server of its own, for a case that reads the real window.

        The dummy driver draws nowhere, so a case that has to see the
        picture runs SDL on an Xvfb that keeps its screen in `fbdir` as an
        xwd dump.  Hands back the server and its display number, to be put
        in the run's DISPLAY with SDL_VIDEODRIVER=x11 and stopped with
        stopProcess().  `screen` is the X screen, WxHxDEPTH.
        """
        for display in range(70, 100):
            xvfb = Popen(["Xvfb", ":%d" % display, "-screen", "0",
                          screen, "-fbdir", str(fbdir)],
                         stdout=DEVNULL, stderr=DEVNULL, stdin=DEVNULL)
            deadline = monotonic() + 10
            while monotonic() < deadline:
                if xvfb.poll() is not None:
                    break
                if (fbdir / "Xvfb_screen0").exists():
                    return xvfb, display
                sleep(0.2)
            self.stopProcess(xvfb)
        self.skipTest("Xvfb did not start")

    def fields(self, path):
        """The probe's report: one dict of `name=hex` pairs per line."""
        lines = []
        for line in path.read_text(errors="replace").splitlines():
            got = dict(VIDEO_FIELDS.findall(line))
            if got:
                lines.append(got)
        return lines


class MyTestResult(unittest.TextTestResult):

    with_color_terminal = False
    no_unlink_logs = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if (self.stream.isatty() or environ.get("CI")) and not environ.get("NO_COLOR", "0") == "1":
            self.with_color_terminal = True
        if environ.get("NO_RMLOGS", "0") == "1":
            self.no_unlink_logs = True

    def getDescription(self, test):
        if 'SubTest' in strclass(test.__class__):
            return str(test)
        return '%-80s' % test.shortDescription()

    def startTest(self, test):
        super().startTest(test)
        self.starttime = test.utcnow()

        name = test.id()
        test.logfiles = {
            'log': [test.topdir / str(name + ".log"), "dosemu.log"],
            'xpt': [test.topdir / str(name + ".xpt"), "expect.log"],
        }
        test.firstsub = True
        test.msg = None

    def _is_relevant_tb_level(self, tb):
        return ('__unittest' in tb.tb_frame.f_globals
            or '__common_framework' in tb.tb_frame.f_globals)

    def _count_relevant_tb_levels(self, tb):
        length = 0
        while tb and not self._is_relevant_tb_level(tb):
            length += 1
            tb = tb.tb_next
        return length

    def gather_info_for_failure(self, err, test):
        """Gather traceback, stdout, stderr, dosemu and expect logs"""

        TITLE_NAME_FMT = '{:^16}'
        TITLE_BANNER_FMT = '{:-^70}\n'
        STDOUT_LINE = '\nStdout:\n%s'
        STDERR_LINE = '\nStderr:\n%s'

        # Traceback
        exctype, value, tb = err
        while tb and self._is_relevant_tb_level(tb):
            # Skip test runner traceback levels
            tb = tb.tb_next
        if exctype is test.failureException:
            # Skip assert*() traceback levels
            length = self._count_relevant_tb_levels(tb)
        else:
            length = None
        tb_e = traceback.TracebackException(
            exctype, value, tb, limit=length, capture_locals=self.tb_locals)
        msgLines = list(tb_e.format())

        # Decode(maybe wrap) and add colour if the line is long
        maxLineLen = 0
        for l in msgLines:
            if len(l) > maxLineLen:
                maxLineLen = len(l)
        if maxLineLen > 120:
            n = list()
            for l in msgLines:
                if self.with_color_terminal:
                    l = re.sub(r'(?m)^FAIL:', f"{RED}FAIL{RESET}:", l)
                    l = re.sub(r'(?m)^PASS:', f"{GREEN}PASS{RESET}:", l)
                    l = re.sub(r'(?m)^OKAY:', f"{YELLOW}OKAY{RESET}:", l)
                    l = re.sub(r'(?m)^INFO:', f"{LIGHT_BLUE}INFO{RESET}:", l)
                n += [ l, ]
            msgLines = n

        # Stdout, Stderr
        if self.buffer:
            output = stdout.getvalue()
            error = stderr.getvalue()
            if output:
                name = TITLE_NAME_FMT.format('stdout')
                msgLines.append(TITLE_BANNER_FMT.format(name))
                if not output.endswith('\n'):
                    output += '\n'
                msgLines.append(STDOUT_LINE % output)
            if error:
                name = TITLE_NAME_FMT.format('stderr')
                msgLines.append(TITLE_BANNER_FMT.format(name))
                if not error.endswith('\n'):
                    error += '\n'
                msgLines.append(STDERR_LINE % error)

        # Our logs
        for _, l in test.logfiles.items():
            if not l[0].is_file():
                l[0].write_text("Failed before any output was received\n")

            if not environ.get("CI"):
                msgLines.append(f"Further info in file '{l[0].name}'\n")
                continue

            if l[0].stat().st_size > 16*1024:
                msgLines.append(f"'{l[0].name}' file too large for CI, see job artifacts\n")
                continue

            msgLines.append(f"::group::{l[0].name}\n")

            name = TITLE_NAME_FMT.format(l[1])
            msgLines.append(TITLE_BANNER_FMT.format(name))
            try:
                cnt = l[0].read_text()
                if not cnt.endswith('\n'):
                    cnt += '\n'
                msgLines.append(cnt)
            except FileNotFoundError:
                msgLines.append("File not present\n")

            msgLines.append("::endgroup::\n")

        return ''.join(msgLines)

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        if not self.no_unlink_logs:
            for _, l in test.logfiles.items():
                l[0].unlink(missing_ok=True)

    def addFailure(self, test, err):
        if self.showAll:
            reason = " (known failure)" if any(value == KNOWNFAIL and re.match(key, test._testMethodName)
                    for key, value in test.actions.items()) else ""
            ftext = f"{RED}FAIL{RESET}" if self.with_color_terminal else "FAIL"
            self.stream.writeln(f"{ftext}{reason}")
        elif self.dots:
            self.stream.write('F')
            self.stream.flush()
        self.failures.append((test, self.gather_info_for_failure(err, test)))
        self._mirrorOutput = True
        if getattr(test, 'shouldStop', None) is not None:
            self.shouldStop = test.shouldStop
        if getattr(self, 'failfast', False):
            self.stop()

    def addSkip(self, test, reason):
        # Class setup skips wrap the suite state in a '_ErrorHolder' object
        if type(test).__name__ == '_ErrorHolder':
            # This triggers unittest's internal _write_status generator
            # to cleanly output 'None ... ' exactly once.
            self._newline = True
            #if hasattr(self.stream, 'startTestRun'):       # doesn't seem to be necessary, leave here in case it is.
            #    self.stream.startTestRun = False

        # Remove the logfiles which will trip the overall failure logic
        if not self.no_unlink_logs:
            for l in getattr(test, 'logfiles', {}).values():
                l[0].unlink(missing_ok=True)

        if reason.startswith("ACCEPTEDFAIL\n"):
            if self.showAll:
                ftext = f"{ORANGE}FAIL{RESET}" if self.with_color_terminal else "FAIL"
                self.stream.writeln(f"{ftext} (acceptable)")
            elif self.dots:
                self.stream.write('M')
                self.stream.flush()
            test.logfiles = {}
        else:
            super().addSkip(test, reason)

    def addSuccess(self, test):
        super(unittest.TextTestResult, self).addSuccess(test)
        if self.showAll:
            if self.starttime is not None:
                duration = test.utcnow() - self.starttime
                msg = (" " + test.msg) if test.msg else ""
                if any(value == KNOWNFAIL and re.match(key, test._testMethodName)
                        for key, value in test.actions.items()):
                    ptext = f"{ORANGE}PASS{RESET}" if self.with_color_terminal else "PASS"
                    self.stream.writeln(f"{ptext} (unexpected){msg}")
                else:
                    self.stream.writeln("ok ({:>6.2f}s){}".format(duration.total_seconds(), msg))

            else:
                self.stream.writeln("ok")
        elif self.dots:
            self.stream.write('.')
            self.stream.flush()

        if not self.no_unlink_logs:
            for _, l in test.logfiles.items():
                l[0].unlink(missing_ok=True)

    def addSubTest(self, test, subtest, err):
        super(MyTestResult, self).addSubTest(test, subtest, err)
        if err is not None:
            if test.firstsub:
                test.firstsub = False
                self.stream.writeln("FAIL (one or more subtests)")
            self.stream.writeln("    %-76s ... FAIL" % subtest._subDescription())

    def addError(self, test, err):
        super().addError(test, err)
        for _, l in test.logfiles.items():
            if not l[0].is_file():
                l[0].write_text("Errored before any output was received\n")


class MyTestRunner(unittest.TextTestRunner):
    resultclass = MyTestResult

    def run(self, test):
        self.stream.flush()
        result = super().run(test)
        self.stream.flush()
        return result


def main(argv=None):
    if version_info < (3, 2):
        exit("Python 3.2 or later is required.")
    failfast = not (environ.get("NO_FAILFAST"))
    unittest.main(testRunner=MyTestRunner, argv=argv, verbosity=2, failfast=failfast)


def main_setup(cases):
    if len(argv) > 1:
        if argv[1] == "--help":
            print(f"Usage: {argv[0]} [--help | --get-test-binaries | " +
                   "--list-attrs | --list-cases | --list-tests] | " +
                   "[--require-attr=STRING [TestCase1 .. TestCaseN]] | " +
                   "[TestCase[.testname] ...]")
            print("Significant environment variables:\n" +
                  "  DEFAULT_TIMEOUT=15     Integer value of the default test timeout, but may still be overidden on specific tests\n" +
                  "  NO_ACTIONS=1           Allow all tests marked as skip, known failure or unsupported to be run\n" +
                  "  NO_KNOWNFAILURES=1     Allow tests marked as known failure to be run, without enabling the other actions\n" +
                  "  NO_COLOR=1             Override the terminal detection and disable colour printing of PASS|FAIL etc\n" +
                  "  NO_FAILFAST=1          Don't quit on the first test failure, run all specified or discovered\n" +
                  "  NO_KVM=1               Disables KVM, equivalent to autodetection not finding /dev/kvm\n" +
                  "  NO_ACCEPTFAILURES=1    Disables the acceptFailure mechanism so promoting test failures to FAIL\n" +
                  "  NO_TESTRUN=1           Exit the test runner after setting up the test environment and print the command line to be used\n" +
                  "  NO_RMLOGS=1            Don't delete the logfiles on successful runs, only really useful for local testing\n" +
                  "  SKIP_EXPENSIVE=1       Tests that have been marked as expensive are not run\n" +
                  "  SKIP_NATIVE_DPMI=1     Tests that use native DPMI are not run\n" +
                  '  USE_TESTCASENAME="ABC" Instead of class "prettyname" prefix each test with "ABC"\n')
            exit(0)

        if argv[1] == "--get-test-binaries":
            get_test_binaries()
            exit(0)

        if argv[1] == "--list-attrs":
            for c in cases:
                print(c.__name__)
                print("    %s" % str(c.attrs))
            exit(0)

        if argv[1] == "--list-cases":
            for c in cases:
                print(c.__name__)
            exit(0)

        if argv[1] == "--list-tests":
            common = set()
            children = {}
            for c in cases:
                parent, child = c.getTestsDefinedIn()
                common.update(parent)
                children[c.__name__] = child

            print("Common:")
            for tname in sorted([t[0] for t in common]):
                print("    %s" % tname)

            for cname, tests in children.items():
                print("%s:" % cname)
                for tname in sorted([t[0] for t in tests]):
                    print("    %s" % tname)
            exit(0)

        x = re.match(r"^--require-attr=(\S+).*$", argv[1])
        if x:
            attr = x.groups()[0]
            tests = []
            # Check if we have valid cases following on the command line
            xcases = [c for c in cases if c.__name__ in argv[2:]]
            if len(xcases):
                cases = xcases
            for c in cases:
                tests += [n for n in c.getTestnames_with_attr(attr)]
            if not len(tests):
                exit("No tests found with attr, was it correct? See --help")
            return [argv[0],] + tests

        # Need to expand multiple TestCases on command line
        cnames = [ c.__name__ for c in cases]
        cvalid = []
        tvalid = []
        for a in argv[1:]:
            if a in cnames:  # Test case
                cvalid += [a,]

            elif '.' in a:  # Potentially it's a fully qualified test name
                cname, tname = a.split('.')
                for c in cases:
                    if c.__name__ == cname and hasattr(c, tname):
                        tvalid += [a,]

            else:  # Maybe we are a test name, and qualify if so
                for c in cases:
                    if hasattr(c, a):
                        tvalid += [c.__name__ + '.' + a,]

        if len(cvalid) == 0 and len(tvalid) == 0:
            exit("No valid testcases or testnames on command line")

        if len(cvalid) and len(tvalid):
            exit("Invalid to have both testcases and testnames on command line")

        return [argv[0],] + sorted(cvalid + tvalid)

    else:  # No args, so expand all tests from all cases
        tests = []
        for c in cases:
            tests += [c.__name__ + '.' + t[0] for t in c.getTests()]

        return [argv[0],] + tests

