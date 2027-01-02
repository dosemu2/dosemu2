#
# (C) Copyright 1992, ..., 2014 the "DOSEMU-Development-Team".
#
# for details see file COPYING.DOSEMU in the DOSEMU distribution
#

top_builddir=../../..
include ../plugins.mak

M2K_SRC = $(srcdir)/modemu2k
ALL_CFLAGS += $(DL_CFLAGS) $(MODEMU2K_CFLAGS)
ifneq ($(MODEMU2K_BUILD),)
M2K_LIB = $(MODEMU2K_LIBS)
endif
ALL_CPPFLAGS += -iquote $(REALTOPDIR)/src/base/serial
CFILES = vmodem.c

ifeq ($(USE_DL_PLUGINS),1)
all: $(BINPATH)/bin/libplugin_modemu.so
else
all: lib $(M2K_LIB)
endif

install: all

clean::
	rm -f *.o *.d modemu2k-build/src/*.a

realclean::
	rm -rf modemu2k-build

include $(REALTOPDIR)/src/Makefile.common.post

ifneq ($(MODEMU2K_BUILD),)
$(M2K_LIB): $(wildcard $(M2K_SRC)/src/*.[chl]) $(M2K_SRC)/modemu2k.h \
  $(M2K_SRC)/meson.build $(M2K_SRC)/src/meson.build Makefile.conf
	$(MESON) compile -C $(MODEMU2K_BUILD) modemu2k:static_library
	touch $@
endif

ifeq ($(USE_DL_PLUGINS),1)
$(BINPATH)/bin/libplugin_modemu.so: $(OBJS) $(M2K_LIB) | $(BINPATH)/bin
	$(CC) $(LDFLAGS) $(PLUGIN_LDFLAGS) -o $@ $(OBJS) $(MODEMU2K_LIBS)
endif
