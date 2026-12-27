from common_framework import DOSEMU_CONF_DEFAULT


def memory_dpmi_code_ss(self, cpuemu):
    """A code segment is not writable, so loading one into ss is a #GP.
    A dos extender can rely on that: FlashTek's fills its default interrupt
    handlers with "push cs; pop ss" and serves them from the #GP."""

    try:
        cpuemu = {'jit':0, 'interpreter':1}[cpuemu]
    except KeyError:
        raise ValueError(f"invalid cpuemu value '{cpuemu}'") from None

    self.mkbat_testit("codess")

    self.mkexe_with_djgpp("codess", r"""
#include <stdio.h>
#include <setjmp.h>
#include <signal.h>

static jmp_buf jb;

static void handler(int sig)
{
  longjmp(jb, 1);
}

int main(void)
{
  signal(SIGSEGV, handler);
  if (setjmp(jb) == 0) {
    /* cs and ds have the same base here, so if the load is let through
     * the stack still works and ss can be put back */
    __asm__ volatile(
      "pushl %cs\n\t"
      "popl %ss\n\t"
      "pushl %ds\n\t"
      "popl %ss\n\t");
    printf("FAIL: loaded a code segment into ss\n");
  } else {
    printf("Test OK\n");
  }
  fflush(stdout);
  return 0;
}
""")

    config = DOSEMU_CONF_DEFAULT
    config += f"""\
$_cpu_vm_dpmi = "emulated"
$_cpuemu = ({cpuemu})
"""
    results = self.runDosemu("testit.bat", config=config, timeout=20)

    self.assertNotIn("FAIL:", results)
    self.assertIn("Test OK", results)
