from common_framework import DOSEMU_CONF_DEFAULT


def mscdex_nul_redirect_iso(self):
    # Redirecting to "nul:" from a CD drive served by SHSUCDX used to fail
    # with "Redirection to nul: failed".
    #
    # The disc contents are not used.
    self.install_shsucdx()

    cdroot = self.mkworkdir("nulcd")
    self.mkfile("README.TXT", "test\r\n", dname=cdroot)
    iso = self.imagedir / self.mkimage_iso("nulcd", cdroot)

    config = DOSEMU_CONF_DEFAULT + '$_cdrom = "%s"\n' % iso

    self.mkfile("testit.bat", """\
c:\\shsucdx /d:mscd0001 /l:g
g:
md c:\\nulmd >nul:
copy c:\\testit.bat c:\\nulcopy.bat >nul:
c:
rem end
""", newline="\r\n")

    results = self.runDosemu("testit.bat", config=config)

    self.assertNotIn("Redirection to nul: failed", results)

    # the case of the names depends on the DOS
    names = {p.name.lower() for p in self.workdir.iterdir()}
    self.assertIn("nulmd", names, "md with >nul: did not run\n%s" % results)
    self.assertIn("nulcopy.bat", names,
                  "copy with >nul: did not run\n%s" % results)


def mscdex_iso_files(self):
    # Files on an ISO file given as $_cdrom are readable through SHSUCDX.
    self.install_shsucdx()

    cdroot = self.mkworkdir("filescd")
    self.mkfile("HELLO.TXT", "hello from the iso test\r\n", dname=cdroot)
    # ten sectors, so that more than one is read at a time
    want = bytes((i * 7 + (i >> 8) * 13 + 1) & 0xff for i in range(20000))
    self.mkfile("BIG.DAT", want, dname=cdroot, mode="wb")
    iso = self.imagedir / self.mkimage_iso("filescd", cdroot)

    config = DOSEMU_CONF_DEFAULT + '$_cdrom = "%s"\n' % iso

    self.mkfile("testit.bat", """\
c:\\shsucdx /d:mscd0001 /l:g
g:
dir
type hello.txt
copy big.dat c:\\bigcopy.dat
c:
rem end
""", newline="\r\n")

    results = self.runDosemu("testit.bat", config=config)

    self.assertIn("HELLO", results, "file not listed\n%s" % results)
    self.assertIn("hello from the iso test", results,
                  "file not read\n%s" % results)
    got = (self.workdir / "bigcopy.dat").read_bytes()
    self.assertEqual(got, want, "BIG.DAT differs\n%s" % results)
