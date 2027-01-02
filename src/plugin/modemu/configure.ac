dnl Process this file with autoconf to produce a configure script.
AC_INIT
AC_CONFIG_FILES([Makefile.conf])
AC_PROG_CC

PKG_CHECK_MODULES([MODEMU2K], [modemu2k >= 0.2.5],
  [AC_MSG_NOTICE([using the installed modemu2k])],
  [AC_MSG_NOTICE([modemu2k >= 0.2.5 not installed, building the submodule])

  dnl configure.ac is a symlink in out-of-tree builds, the submodule is not there
  m2k_src=`readlink -f $srcdir/configure.ac | xargs dirname`/modemu2k
  if ! test -f $m2k_src/meson.build; then
    AC_MSG_ERROR([modemu2k submodule is missing, run "git submodule update --init"])
  fi
  AC_PATH_PROG([MESON], [meson])
  if test -z "$MESON"; then
    AC_MSG_ERROR([meson not found, needed to build modemu2k])
  fi
  if test "$cross_compiling" = "yes"; then
    AC_MSG_ERROR([cross-compiling the modemu2k submodule is not supported])
  fi

  rm -rf modemu2k-build
  if ! CC="$CC" $MESON setup --buildtype=debugoptimized \
      --default-library=static modemu2k-build $m2k_src; then
    AC_MSG_ERROR([modemu2k setup failed])
  fi
  MODEMU2K_BUILD=`pwd`/modemu2k-build
  MODEMU2K_CFLAGS="-I$m2k_src -I$MODEMU2K_BUILD"
  MODEMU2K_LIBS="$MODEMU2K_BUILD/src/libmodemu2k.a"
])
AC_SUBST(MODEMU2K_BUILD)
AC_OUTPUT
